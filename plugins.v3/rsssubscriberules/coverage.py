"""合并媒体库、下载器快照和插件已成功提交的媒体。"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath
import re

from app.schemas.types import MediaType
from app.sdk.config import settings
from app.sdk.media import MediaInfo, MetaInfo
from app.sdk.queries import MAX_QUERY_PAGE_SIZE, list_download_history
from app.sdk.services import MediaServerHelper

from .downloader import SnapshotUnavailable, read_tasks


@dataclass
class Coverage:
    movie: bool = False
    seasons: set[int] = field(default_factory=set)
    episodes: dict[int, set[int]] = field(default_factory=dict)
    titles: set[str] = field(default_factory=set)
    unknown: bool = False

    def add(self, season: int, episodes: set[int]) -> None:
        if episodes:
            self.episodes.setdefault(season, set()).update(episodes)
        else:
            self.seasons.add(season)


def media_key(media: MediaInfo) -> tuple:
    return media.type, media.media_source, str(media.media_id), media.episode_group or ""


def quality(title: str | None) -> str | None:
    marks = set()
    for mark in re.findall(r"(?<![a-z0-9])(?:2160p|4k|uhd|1080p|1080i|720p|480p)(?![a-z0-9])",
                           (title or "").casefold()):
        marks.add("4k" if mark in {"2160p", "4k", "uhd"} else mark)
    return next(iter(marks)) if len(marks) == 1 else None


def compatible_quality(wanted: str | None, existing: str | None) -> bool:
    return not wanted or not existing or wanted == existing


def _version_quality(version) -> str | None:
    marks = set()
    for stream in version.streams:
        if stream.type != "video":
            continue
        if (stream.width or 0) >= 3500 or (stream.height or 0) >= 2100:
            marks.add("4k")
        elif (stream.width or 0) >= 1850 or (stream.height or 0) >= 1050:
            marks.add("1080p")
        elif (stream.width or 0) >= 1250 or (stream.height or 0) >= 700:
            marks.add("720p")
    return next(iter(marks)) if len(marks) == 1 else quality(version.name) if not marks else None


def season_episodes(meta, media: MediaInfo) -> dict[int, set[int]]:
    """有明确集号的单季按条目集号，整季按宿主提供的该季集数。"""
    if media.type != MediaType.TV:
        return {}
    seasons = meta.season_list
    if len(seasons) == 1 and meta.episode_list:
        return {seasons[0]: set(meta.episode_list)}
    return {season: set((media.seasons or {}).get(season) or []) for season in seasons}


def _ranges(value: str | None, prefix: str) -> set[int]:
    numbers = set()
    for start, end in re.findall(rf"{prefix}(\d+)(?:-{prefix}?(\d+))?", value or "", re.IGNORECASE):
        numbers.update(range(int(start), int(end or start) + 1))
    return numbers


def _task_key(downloader: str | None, torrent_hash: str) -> tuple:
    return downloader, torrent_hash.lower()


def _normalized_name(value: str | None) -> str:
    return "".join(character for character in (value or "").casefold() if character.isalnum())


class DownloadCoverage:
    def __init__(self, chain, recognize_media, downloader: str | None, by_quality: bool = False,
                 submitted_history: dict | None = None):
        self.chain = chain
        self.recognize_media = recognize_media
        self.downloader = downloader
        self.by_quality = by_quality
        self._snapshot_error = None
        history = submitted_history or {}
        self.downloaded_titles = set(history.get("downloaded_titles", []))
        self.submitted: dict[tuple, Coverage] = {
            (MediaType(item["media_type"]), item["media_source"], item["media_id"],
             item["episode_group"], item["quality"]): Coverage(
                movie=item["movie"], seasons=set(item["seasons"]),
                episodes={int(season): set(episodes) for season, episodes in item["episodes"].items()},
                titles=set(item["titles"]), unknown=item["unknown"],
            ) for item in history.get("coverage", [])
        }
        self._tasks = None
        self._history: dict[tuple, tuple[Coverage, set[tuple]]] = {}
        self._parsed_tasks = None
        self._recognized = {}
        self._task_episodes = {}
        self._server_versions = {}

    def history_snapshot(self) -> dict:
        return {
            "downloaded_titles": sorted(self.downloaded_titles),
            "coverage": [
                {
                    "media_type": media_type.value, "media_source": media_source,
                    "media_id": media_id, "episode_group": episode_group, "quality": tier,
                    "movie": coverage.movie, "seasons": sorted(coverage.seasons),
                    "episodes": {str(season): sorted(episodes) for season, episodes in coverage.episodes.items()},
                    "titles": sorted(coverage.titles), "unknown": coverage.unknown,
                }
                for (media_type, media_source, media_id, episode_group, tier), coverage in self.submitted.items()
            ],
        }

    def has_downloaded_title(self, title: str) -> bool:
        return title.strip().casefold() in self.downloaded_titles

    def _movie_on_other_tier(self, library, tier: str) -> bool:
        key = library.server, str(library.itemid)
        if not library.itemid:
            return False
        if key not in self._server_versions:
            versions = []
            try:
                service = MediaServerHelper().get_service(library.server)
                item = service.instance.get_item_detail(key[1]) if service else None
                versions = [_version_quality(version) for version in item.media_sources] if item else []
            except Exception:
                pass
            self._server_versions[key] = versions
        versions = self._server_versions[key]
        return bool(versions) and not any(compatible_quality(tier, version) for version in versions)

    def _load_tasks(self) -> None:
        if self._tasks is not None:
            return
        if self._snapshot_error:
            raise SnapshotUnavailable(self._snapshot_error)
        try:
            tasks = read_tasks(self.downloader)
        except SnapshotUnavailable as error:
            self._snapshot_error = str(error)
            raise
        self._tasks = {
            _task_key(task.downloader, task.hash): task
            for task in tasks
            if task.hash and (not self.downloader or task.downloader == self.downloader)
            and "已整理" not in {tag.strip() for tag in (task.tags or "").split(",")}
        }

    def _download_history(self, media: MediaInfo, tier: str | None) -> tuple[Coverage, set[tuple]]:
        identity = (*media_key(media), tier)
        if identity in self._history:
            return self._history[identity]
        pending = Coverage()
        matched = set()
        if self._tasks:
            page = 1
            while True:
                results = list_download_history(
                    filters={
                        "media_types": (media.type,),
                        "media_source": media.media_source,
                        "media_id": str(media.media_id),
                    },
                    page={"page": page, "count": MAX_QUERY_PAGE_SIZE,
                          "sort": {"field": "id", "direction": "asc"}},
                )
                for record in results.items:
                    key = _task_key(record.downloader, record.download_hash or "")
                    if key not in self._tasks:
                        continue
                    matched.add(key)
                    if (record.episode_group or "") != (media.episode_group or ""):
                        continue
                    task = self._tasks[key]
                    known_tier = quality(record.torrent_name) or quality(task.title)
                    if not compatible_quality(tier, known_tier):
                        continue
                    if media.type == MediaType.MOVIE:
                        pending.movie = True
                        continue
                    if record.torrent_name:
                        pending.titles.add(record.torrent_name.casefold())
                    seasons = _ranges(record.seasons, "S")
                    episodes = _ranges(record.episodes, "E")
                    if len(seasons) == 1 and episodes:
                        pending.add(next(iter(seasons)), episodes)
                        continue
                    if task.title:
                        for season, selected in self._manual_episodes(task, MetaInfo(title=task.title)).items():
                            pending.add(season, selected)
                    if any(not pending.episodes.get(season) for season in seasons):
                        pending.seasons.update(season for season in seasons if not pending.episodes.get(season))
                    if not seasons and not pending.episodes:
                        pending.unknown = True
                if not results.has_next:
                    break
                page += 1
        self._history[identity] = pending, matched
        return pending, matched

    def _manual_matches(self, meta, media: MediaInfo, matched: set[tuple]):
        # 先按标题缩小范围，再让宿主识别媒体，避免仅凭同名或同集号判重。
        if self._parsed_tasks is None:
            self._parsed_tasks = {}
            for key, task in self._tasks.items():
                if task.title:
                    self._parsed_tasks[key] = MetaInfo(title=task.title)
        names = {_normalized_name(name) for name in (meta.name, media.title, media.original_title, media.en_title)} - {""}
        for key, task_meta in self._parsed_tasks.items():
            if key in matched or _normalized_name(task_meta.name) not in names:
                continue
            if key not in self._recognized:
                self._recognized[key] = self.recognize_media(meta=task_meta)
            recognized = self._recognized[key]
            if recognized and media_key(recognized) == media_key(media):
                yield self._tasks[key], task_meta

    def _manual_episodes(self, task, meta) -> dict[int, set[int]]:
        partially_selected = task.selected_size is not None and task.size and task.selected_size < task.size
        if len(meta.episode_list) == 1 and len(meta.season_list) == 1 and not partially_selected:
            return {meta.season_list[0]: set(meta.episode_list)}
        key = _task_key(task.downloader, task.hash)
        if key not in self._task_episodes:
            coverage = {}
            files = self.chain.torrent_files(task.hash, task.downloader) or []
            extensions = {extension.lower() for extension in settings.RMT_MEDIAEXT}
            for file in files:
                path = PurePosixPath(file.name.replace("\\", "/"))
                if path.suffix.lower() not in extensions or file.priority is None or file.priority <= 0:
                    continue
                file_meta = MetaInfo(title=path.name)
                if not file_meta.episode_list:
                    continue
                season = file_meta.begin_season
                if season is None and len(meta.season_list) == 1:
                    season = meta.season_list[0]
                if season is not None:
                    coverage.setdefault(season, set()).update(file_meta.episode_list)
            self._task_episodes[key] = coverage
        return self._task_episodes[key]

    def _library(self, media, library, tier) -> Coverage:
        saved = Coverage(movie=bool(library) and media.type == MediaType.MOVIE)
        if not library:
            return saved
        saved.episodes = {season: set(episodes or []) for season, episodes in (library.seasons or {}).items()}
        if not tier:
            return saved
        if library.server:
            if saved.movie and self._movie_on_other_tier(library, tier):
                saved.movie = False
            return saved

        # 宿主的入库结果不带分辨率。只有文件名明确显示另一档时才放行。
        files = self.chain.media_files(mediainfo=media) or []
        if not files:
            return saved
        if saved.movie:
            saved.movie = any(compatible_quality(tier, quality(file.name)) for file in files)
            return saved
        observed = Coverage()
        other = Coverage()
        for file in files:
            if not file.name:
                continue
            meta = MetaInfo(title=file.name)
            if not meta.episode_list:
                continue
            group = observed if compatible_quality(tier, quality(file.name)) else other
            group.add(meta.begin_season if meta.begin_season is not None else 1, set(meta.episode_list))
        for season, episodes in saved.episodes.items():
            episodes.difference_update(other.episodes.get(season, set()) - observed.episodes.get(season, set()))
        return saved

    def missing(self, title: str, meta, media: MediaInfo, library) -> tuple[str, set[int] | None]:
        """返回查重结论与可选的单季缺集。"""
        tier = quality(title) if self.by_quality else None
        saved = self._library(media, library, tier)
        if saved.movie:
            return "duplicate", None
        self._load_tasks()
        pending, matched = self._download_history(media, tier)
        submitted = [
            coverage for key, coverage in self.submitted.items()
            if key[:-1] == media_key(media) and compatible_quality(tier, key[-1])
        ]
        if media.type == MediaType.MOVIE and (pending.movie or any(item.movie for item in submitted)):
            return "duplicate", None

        manual = Coverage()
        for task, task_meta in self._manual_matches(meta, media, matched):
            if not compatible_quality(tier, quality(task.title)):
                continue
            if media.type == MediaType.MOVIE:
                return "duplicate", None
            episodes = self._manual_episodes(task, task_meta)
            for season, numbers in episodes.items():
                manual.add(season, numbers)
            if not episodes:
                if task_meta.begin_season is not None or task_meta.episode_list:
                    manual.seasons.update(task_meta.season_list)
                else:
                    manual.unknown = True

        sources = [saved, pending, manual, *submitted]
        requested = season_episodes(meta, media)
        if any(title.casefold() in source.titles for source in sources) and not requested:
            return "duplicate", None
        missing = {}
        overlaps = False
        uncertain = False
        for season, episodes in requested.items():
            covered = set().union(*(source.episodes.get(season, set()) for source in sources))
            remaining = episodes - covered
            if not episodes or remaining:
                missing[season] = remaining
                uncertain |= any(source.unknown or season in source.seasons for source in sources)
            overlaps |= bool(episodes & covered) if episodes else bool(covered)
        if requested and not missing:
            return "duplicate", None
        if uncertain or (not requested and any(source.unknown or source.episodes or source.seasons for source in sources)):
            return "unknown", None
        if not overlaps:
            return "submit", None
        if len(requested) == 1:
            episodes = next(iter(missing.values()))
            if episodes:
                return "submit", episodes
        return "unknown", None

    def remember(self, title: str, meta, media: MediaInfo, selected: set[int] | None) -> None:
        tier = quality(title)
        coverage = self.submitted.setdefault((*media_key(media), tier), Coverage())
        coverage.titles.add(title.casefold())
        if media.type == MediaType.MOVIE:
            coverage.movie = True
            self.downloaded_titles.add(title.strip().casefold())
        elif media.type == MediaType.TV:
            seasons = season_episodes(meta, media)
            requested = next(iter(seasons.values())) if len(seasons) == 1 else set()
            if selected is None or (requested and requested <= selected):
                # 完整提交过的发行标题可以直接判重；部分选集的合集仍需按已选集号核对。
                self.downloaded_titles.add(title.strip().casefold())
            for season in seasons:
                actual = selected if selected is not None and len(seasons) == 1 else set()
                if not actual and len(seasons) == 1:
                    actual = set(meta.episode_list)
                coverage.add(season, actual)
            if not seasons:
                coverage.unknown = True

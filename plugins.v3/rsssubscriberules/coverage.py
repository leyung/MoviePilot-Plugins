"""合并媒体库、下载器快照和本轮已成功提交的媒体。"""

from dataclasses import dataclass, field
from pathlib import PurePosixPath
import re

from app.schemas.types import MediaType
from app.sdk.config import settings
from app.sdk.media import MediaInfo, MetaInfo
from app.sdk.queries import MAX_QUERY_PAGE_SIZE, list_download_history


@dataclass
class Coverage:
    movie: bool = False
    seasons: set[int] = field(default_factory=set)
    episodes: dict[int, set[int]] = field(default_factory=dict)
    titles: set[str] = field(default_factory=set)

    def add(self, season: int, episodes: set[int]) -> None:
        if episodes:
            self.episodes.setdefault(season, set()).update(episodes)
        else:
            self.seasons.add(season)


def media_key(media: MediaInfo) -> tuple:
    return media.type, media.media_source, str(media.media_id), media.episode_group or ""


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
    def __init__(self, chain, recognize_media, downloader: str | None):
        self.chain = chain
        self.recognize_media = recognize_media
        self.downloader = downloader
        self.submitted: dict[tuple, Coverage] = {}
        self._tasks = None
        self._history: dict[tuple, tuple[Coverage, set[tuple]]] = {}
        self._parsed_tasks = None
        self._recognized = {}
        self._task_episodes = {}

    def _load_tasks(self) -> None:
        if self._tasks is not None:
            return
        tasks = self.chain.list_torrents(downloader=self.downloader, include_all_tags=True)
        if tasks is None:
            raise RuntimeError("无法查询下载器中的任务")
        self._tasks = {
            _task_key(task.downloader, task.hash): task
            for task in tasks
            if task.hash and (not self.downloader or task.downloader == self.downloader)
            and "已整理" not in {tag.strip() for tag in (task.tags or "").split(",")}
        }

    def _download_history(self, media: MediaInfo) -> tuple[Coverage, set[tuple]]:
        identity = media_key(media)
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
                    if media.type == MediaType.MOVIE:
                        pending.movie = True
                        continue
                    if record.torrent_name:
                        pending.titles.add(record.torrent_name.casefold())
                    seasons = _ranges(record.seasons, "S")
                    episodes = _ranges(record.episodes, "E")
                    if not record.episodes or len(seasons) == 1 and episodes:
                        for season in seasons:
                            pending.add(season, episodes)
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

    def missing(self, title: str, meta, media: MediaInfo, library) -> tuple[bool, set[int] | None]:
        """返回是否提交，以及单季资源需要补齐的集数。"""
        self._load_tasks()
        pending, matched = self._download_history(media)
        submitted = self.submitted.get(media_key(media), Coverage())
        if media.type == MediaType.MOVIE and (library or pending.movie or submitted.movie):
            return False, None

        manual = Coverage()
        for task, task_meta in self._manual_matches(meta, media, matched):
            if media.type == MediaType.MOVIE:
                return False, None
            for season, episodes in self._manual_episodes(task, task_meta).items():
                manual.add(season, episodes)

        requested = season_episodes(meta, media)
        missing = {}
        overlaps = False
        saved = (library.seasons or {}) if library else {}
        for season, episodes in requested.items():
            if season in pending.seasons or season in submitted.seasons:
                overlaps = True
                continue
            covered = (set(saved.get(season) or ()) | pending.episodes.get(season, set())
                       | submitted.episodes.get(season, set()) | manual.episodes.get(season, set()))
            remaining = episodes - covered
            if not episodes or remaining:
                missing[season] = remaining
            overlaps |= bool(episodes & covered) if episodes else bool(covered)

        if requested and not missing:
            return False, None
        if not overlaps:
            already_seen = title.casefold() in (pending.titles | submitted.titles)
            return not already_seen, None
        if len(requested) == 1:
            episodes = next(iter(missing.values()))
            if episodes:
                return True, episodes
        # 宿主选集只接收集号集合，跨季或集数未知时无法安全指定需要的文件。
        return False, None

    def remember(self, title: str, meta, media: MediaInfo, selected: set[int] | None) -> None:
        coverage = self.submitted.setdefault(media_key(media), Coverage())
        coverage.titles.add(title.casefold())
        if media.type == MediaType.MOVIE:
            coverage.movie = True
        elif media.type == MediaType.TV:
            seasons = season_episodes(meta, media)
            for season, episodes in seasons.items():
                actual = selected if selected is not None and len(seasons) == 1 else episodes
                if actual or meta.begin_season is not None:
                    coverage.add(season, actual)

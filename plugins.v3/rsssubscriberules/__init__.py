"""MoviePilot V3 自定义 RSS 订阅与下载。"""

from datetime import datetime
from threading import Lock
from time import time
from zoneinfo import ZoneInfo

from apscheduler.triggers.cron import CronTrigger
from fastapi import Depends
from pydantic import BaseModel, Field
import regex

from app.api.deps import get_current_active_superuser
from app.chain.download import DownloadChain
from app.chain.subscribe import SubscribeChain
from app.schemas.types import MediaType, SystemConfigKey
from app.sdk import scheduler
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.media import Context, MetaInfo, TorrentInfo
from app.sdk.network import RssHelper
from app.sdk.plugin import _PluginBase
from app.sdk.services import DownloaderHelper

from .coverage import DownloadCoverage, season_episodes
from .downloader import SnapshotUnavailable
from .feeds import (
    FEED_DEFAULTS, FEED_PREVIEW_LIMIT, GIB, RULE_DEFAULTS, Rule, compile_feeds, legacy_sources, migrate_feeds,
    normalize_rows, parse_feed_url, source_key, torrent_size,
)
from .forms import form
from .schedule import FeedSchedule


_DESCRIPTION = "为每个 RSS 设置独立规则，添加订阅或查重后直接下载"
_DEFAULTS = {
    "enabled": False, "onlyonce": False, "notify": True, "cron": "*/30 * * * *",
    "action": "subscribe", "proxy": False, "filter": False, "by_quality": False,
    "downloader": "", "save_path": "", "daily_download_limit": 0, "clear": False,
    "reset_download_dedup": False,
}



class PreviewRule(BaseModel):
    include: str = Field(default="", max_length=8192)
    exclude: str = Field(default="", max_length=8192)
    size: str = Field(default="", max_length=80)
    exclude_title_only: bool = False


class PreviewSample(PreviewRule):
    title: str = Field(default="", max_length=2048)
    description: str = Field(default="", max_length=8192)
    size_gib: str = Field(default="", max_length=32)


class FeedPreviewRequest(PreviewRule):
    url: str = Field(max_length=8192)
    proxy: bool = False


class RssSubscribeRules(_PluginBase):
    plugin_name = "自定义 RSS 订阅增强"
    plugin_desc = _DESCRIPTION
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/rss.png"
    plugin_version = "1.1.6"
    plugin_author = "leyung"
    author_url = "https://github.com/leyung"
    project_url = "https://github.com/leyung/MoviePilot-Plugins"
    plugin_config_prefix = "rsssubscriberules_"
    plugin_order = 19
    auth_level = 2

    _lock = Lock()
    _once_id = "refresh_once"

    def __init__(self):
        super().__init__()
        self._config = _DEFAULTS.copy()
        self._feeds = []
        self._errors = []
        self._cron = None
        self._running = False
        self._daily_download_limit = 0

    def init_plugin(self, config: dict | None = None):
        self.stop_service()
        raw = config or {}
        self._config = {**_DEFAULTS, **{key: raw[key] for key in _DEFAULTS if key in raw}}
        legacy = "rss_sources" not in raw and ("feeds" in raw or "address" in raw)
        sources = legacy_sources(migrate_feeds(raw)) if legacy else raw.get("rss_sources")
        self._config["rss_sources"] = normalize_rows(sources, FEED_DEFAULTS)
        self._config["rule_templates"] = normalize_rows(raw.get("rule_templates"), {"name": "", **RULE_DEFAULTS})
        self._feeds, self._errors = compile_feeds(self._config["rss_sources"], self._config["rule_templates"])
        raw_limit = self._config["daily_download_limit"]
        try:
            limit = int(("" if raw_limit is None else str(raw_limit)).strip() or "0")
            if limit < 0:
                raise ValueError
        except ValueError:
            self._daily_download_limit = None
            if self._config["action"] == "download":
                self._errors.append("每日自动下载上限须为非负整数，已暂停提交下载")
        else:
            self._daily_download_limit = self._config["daily_download_limit"] = limit
        try:
            self._cron = CronTrigger.from_crontab(self._config["cron"] or _DEFAULTS["cron"], timezone=settings.TZ)
        except ValueError:
            self._cron = None
            self._errors.append("执行周期须为有效的五段 Cron 表达式")
        for error in self._errors:
            logger.warning(f"[{self.plugin_name}] {error}")

        self._running = True
        logger.info(f"[{self.plugin_name}] v{self.plugin_version} 已加载，共 {len(self._feeds)} 个有效 RSS 地址")
        reset = self._config["reset_download_dedup"]
        if reset or self.get_data("download_dedup") is None:
            # 旧版本只保存发行标题，无法还原合集实际选择的集号。
            titles = [] if reset else [
                record["title"].strip().casefold()
                for record in (self.get_data("history") or [])
                if record.get("action") == "下载" and record.get("title")
            ]
            self.save_data("download_dedup", {"downloaded_titles": sorted(set(titles)), "coverage": []})
        clear = self._config["clear"]
        if clear:
            self.del_data("history")
        if reset or clear or legacy:
            self._config["clear"] = False
            self._config["reset_download_dedup"] = False
            self.update_config(self._config)
        if self._config["onlyonce"] and self._feeds:
            if not scheduler.add_plugin_once_job(
                type(self).__name__, self._once_id, self._run_once, self.plugin_name, delay_seconds=3,
            ):
                logger.warning(f"[{self.plugin_name}] 宿主调度器尚未就绪，请重新保存配置后运行")

    def get_state(self) -> bool:
        return self._running and self._config["enabled"] and bool(self._feeds)

    def get_service(self) -> list[dict]:
        if not self.get_state() or (self._cron is None and not any(feed.interval for feed in self._feeds)):
            return []
        return [{"id": "RssSubscribeRules", "name": self.plugin_name,
                 "trigger": "interval", "func": self.check, "kwargs": {"minutes": 1}}]

    @staticmethod
    def get_command() -> list[dict]:
        return []

    @staticmethod
    def get_render_mode() -> tuple[str, str]:
        return "vue", "dist/assets"

    def get_api(self) -> list[dict]:
        return [
            {"path": "/preview", "endpoint": self.preview, "methods": ["POST"],
             "auth": "bear", "summary": "离线 RSS 规则预览"},
            {"path": "/preview-feed", "endpoint": self.preview_feed, "methods": ["POST"],
             "auth": "bear", "dependencies": [Depends(get_current_active_superuser)], "summary": "RSS 条目规则预测试"},
            {"path": "/history", "endpoint": self.history, "methods": ["GET"],
             "auth": "bear", "dependencies": [Depends(get_current_active_superuser)], "summary": "RSS 提交历史"},
        ]

    def preview(self, sample: PreviewSample) -> dict:
        try:
            size = float(sample.size_gib) * GIB if sample.size_gib.strip() else None
            reason = Rule.compile(sample.model_dump()).reject(sample.title, sample.description, size)
        except (ValueError, regex.error) as error:
            reason = f"规则或样本大小无效：{error}"
        return {"matched": reason is None, "message": reason or "通过当前 RSS 的过滤规则"}

    def preview_feed(self, request: FeedPreviewRequest) -> dict:
        url = request.url.strip()
        try:
            parse_feed_url(url)
            rule = Rule.compile(request.model_dump())
        except (ValueError, regex.error) as error:
            return {"message": str(error)}

        try:
            entries = RssHelper().parse(url, proxy=request.proxy, timeout=10)
        except Exception:
            return {"message": "RSS 读取失败，请检查地址及代理设置"}
        if entries is None:
            return {"message": "RSS 地址可能已过期，请更新地址后重试"}
        if not isinstance(entries, list):
            return {"message": "RSS 读取失败，请检查地址及代理设置"}

        rows = []
        for index, entry in enumerate(entries[:FEED_PREVIEW_LIMIT]):
            title = entry.get("title") or ""
            size = torrent_size(entry.get("size"))
            reason = rule.reject(title, entry.get("description") or "", size)
            rows.append({
                "id": index,
                "title": title[:2048] if title.strip() else "（无标题）",
                "size": f"{size / GIB:.2f} GiB" if size is not None else "—",
                "reason": reason or "通过",
                "matched": reason is None,
            })
        return {"items": rows, "total": len(entries), "matched": sum(row["matched"] for row in rows)}

    def stop_service(self):
        with self._lock:
            if self._running and self._config["onlyonce"] and self._feeds:
                scheduler.remove_plugin_once_job(type(self).__name__, self._once_id)
            self._running = False

    def _run_once(self):
        with self._lock:
            if self._running and self._config["onlyonce"]:
                self._config["onlyonce"] = False
                self.update_config(self._config)
                self._refresh(force=True)

    def check(self):
        with self._lock:
            if self.get_state():
                self._refresh()

    def _schedule(self):
        keys = (source_key(source) for source in self._config["rss_sources"])
        return FeedSchedule(self.get_data("rss_schedule") or {}, self._feeds, self._cron, keys)

    def _daily_download_usage(self) -> tuple[str, int]:
        day = datetime.fromtimestamp(time(), tz=ZoneInfo(settings.TZ)).date().isoformat()
        usage = self.get_data("daily_download_usage") or {}
        return day, usage["count"] if usage.get("day") == day else 0

    def _daily_limit_reached(self) -> bool:
        limit = self._daily_download_limit
        return bool(limit and self._daily_download_usage()[1] >= limit)

    def _refresh(self, force: bool = False):
        direct = self._config["action"] == "download"
        if direct and self._daily_download_limit is None:
            return
        feeds = RssHelper()
        download = DownloadChain() if direct else None
        subscribe = None if direct else SubscribeChain()
        downloader = self._config["downloader"] or None
        coverage = DownloadCoverage(
            download, self.chain.recognize_media, downloader, self._config["by_quality"],
            submitted_history=self.get_data("download_dedup"),
        ) if direct else None
        filter_groups = (
            self.systemconfig.get(SystemConfigKey.SubscribeFilterRuleGroups) if self._config["filter"] else None
        )
        history = self.get_data("history") or []
        schedule = self._schedule()
        feeds_by_age = sorted(self._feeds, key=lambda feed: schedule.feeds[feed.key].get("last", 0))
        for feed in feeds_by_age:
            if direct and self._daily_limit_reached():
                break
            now = time()
            due = schedule.next_at(feed, now)
            if not force and (due is None or due > now):
                continue
            schedule.started(feed, now)
            self.save_data("rss_schedule", schedule.snapshot())
            try:
                entries = feeds.parse(feed.url, proxy=self._config["proxy"])
                if not isinstance(entries, list):
                    raise ValueError("RSS 未返回数据")
            except Exception as error:
                schedule.failed(feed, time(), f"RSS 读取失败（{type(error).__name__}）")
                self.save_data("rss_schedule", schedule.snapshot())
                logger.warning(f"[{self.plugin_name}] {feed.label} 读取失败（{type(error).__name__}），已延后重试")
                continue
            items = schedule.items(feed, entries, time())
            self.save_data("rss_schedule", schedule.snapshot())
            accepted = 0
            unavailable = None
            quota_reached = False
            for entry in items:
                if direct and self._daily_limit_reached():
                    quota_reached = True
                    break
                try:
                    record = self._process_entry(entry, feed, filter_groups, download, subscribe, coverage)
                except SnapshotUnavailable as error:
                    unavailable = f"暂缓提交，{error}"
                    logger.warning(f"[{self.plugin_name}] {feed.label} {unavailable}")
                    break
                except Exception as error:
                    logger.warning(f"[{self.plugin_name}] {feed.label} 条目处理失败（{type(error).__name__}）")
                    continue
                if record:
                    if direct:
                        self.save_data("download_dedup", coverage.history_snapshot())
                        day, count = self._daily_download_usage()
                        self.save_data("daily_download_usage", {"day": day, "count": count + 1})
                    history.append(record)
                    accepted += 1
            if unavailable:
                schedule.failed(feed, time(), unavailable)
            else:
                status = f"已刷新，成功处理 {accepted} 个条目"
                if quota_reached:
                    status += "，已达到每日下载上限"
                schedule.succeeded(feed, status)
                logger.info(f"[{self.plugin_name}] {feed.label} {status}")
            self.save_data("rss_schedule", schedule.snapshot())
        self.save_data("history", history[-200:])

    def _process_entry(self, entry, feed, filter_groups, download, subscribe, coverage):
        title = entry.get("title")
        description = entry.get("description") or ""
        size = entry.get("size")
        if not title or not feed.matches(title, description, size):
            return None
        if coverage and coverage.has_downloaded_title(title):
            logger.info(f"[{self.plugin_name}] 插件下载历史中已提交，跳过 {title}")
            return None

        meta = MetaInfo(title=title, subtitle=description)
        if not meta.name:
            return None
        media = self.chain.recognize_media(meta=meta)
        if not media or not media.media_source or not media.media_id or media.type not in (MediaType.MOVIE, MediaType.TV):
            return None
        torrent = TorrentInfo(
            title=title, description=description, enclosure=entry.get("enclosure"),
            page_url=entry.get("link"), size=size, site_proxy=self._config["proxy"],
            pubdate=entry["pubdate"].strftime("%Y-%m-%d %H:%M:%S") if entry.get("pubdate") else None,
        )
        if self._config["filter"] and not self.chain.filter_torrents(
            rule_groups=filter_groups, torrent_list=[torrent], mediainfo=media,
        ):
            return None
        library = self.chain.media_exists(mediainfo=media, raise_on_query_failure=True)
        if coverage:
            if not torrent.enclosure:
                return None
            decision, missing = coverage.missing(title, meta, media, library)
            if decision == "duplicate":
                logger.info(f"[{self.plugin_name}] 已入库或已提交，跳过 {title}")
                return None
            if decision == "unknown":
                logger.warning(f"[{self.plugin_name}] 无法确认季集覆盖或单独补齐，暂缓 {title}")
                return None
            context = Context(meta_info=meta, media_info=media, torrent_info=torrent)
            torrent_hash = download.download_single(
                context=context, episodes=missing, downloader=coverage.downloader,
                save_path=self._config["save_path"] or None, username="RSS订阅",
            )
            if not torrent_hash:
                logger.warning(f"[{self.plugin_name}] 下载提交失败，后续条目仍可尝试：{title}")
                return None
            coverage.remember(title, meta, media, set(context.selected_episodes) if context.selected_episodes else missing)
        else:
            if media.type == MediaType.MOVIE and library:
                return None
            saved = library.seasons or {} if library else {}
            requested = season_episodes(meta, media)
            if requested and all(episodes and episodes <= set(saved.get(season) or ())
                                 for season, episodes in requested.items()):
                return None
            if subscribe.exists(mediainfo=media, meta=meta):
                return None
            subscription_id, _ = subscribe.add(
                title=media.title, year=media.year, mtype=media.type, media_source=media.media_source,
                media_id=media.media_id, season=meta.begin_season, episode_group=media.episode_group,
                username="RSS订阅", message=self._config["notify"], exist_ok=True,
            )
            if not subscription_id:
                logger.warning(f"[{self.plugin_name}] 创建订阅失败：{title}")
                return None
        return {"title": title, "time": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S"),
                "action": "下载" if coverage else "订阅", "size": torrent_size(size)}

    def get_form(self) -> tuple[list[dict], dict]:
        downloads = [{"title": "由 MoviePilot 自动选择", "value": ""}]
        downloads.extend({"title": name, "value": name} for name in DownloaderHelper().get_configs())

        rss_sources = self._config.get("rss_sources", [])
        rule_templates = self._config.get("rule_templates", [])
        defaults = {**_DEFAULTS, "rss_sources": rss_sources, "rule_templates": rule_templates,
                    "ui_source": 0 if rss_sources else None, "ui_template": 0 if rule_templates else None,
                    "ui_preview_title": "",
                    "ui_preview_description": "", "ui_preview_size": "",
                    "ui_preview_result": "", "ui_preview_pass": False}
        return form(downloads, type(self).__name__), defaults

    def get_page(self) -> list[dict]:
        page = [
            {"component": "VAlert", "props": {"type": "warning", "text": error}}
            for error in self._errors
        ]
        if self._config["action"] == "download" and self._daily_download_limit is not None:
            day, count = self._daily_download_usage()
            limit = self._daily_download_limit
            status = f"{day} 已提交 {count} 个种子，每日上限 {limit or '不限'}"
            reached = bool(limit and count >= limit)
            if reached:
                status += f"。额度将在 {settings.TZ} 次日 00:00 重置。"
            page.append({"component": "VAlert", "props": {"type": "warning" if reached else "info", "text": status}})
        if self._feeds:
            schedule = self._schedule()
            now = time()
            statuses = []
            for feed in self._feeds:
                state = schedule.feeds[feed.key]
                status = state.get("status", "等待刷新")
                due = schedule.next_at(feed, now) if self._config["enabled"] else None
                if due is not None:
                    date = datetime.fromtimestamp(max(due, now)).astimezone()
                    status += f" · 下次可刷新 {date:%m-%d %H:%M %Z}"
                statuses.append({"component": "VListItem", "props": {"title": feed.label, "subtitle": status}})
            page.append({"component": "VList", "content": statuses})
        return page

    def history(self) -> dict:
        return {"status": self.get_page(), "items": list(reversed(self.get_data("history") or []))}

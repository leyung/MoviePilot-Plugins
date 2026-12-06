"""MoviePilot V3 自定义 RSS 订阅与下载。"""

from datetime import datetime
from threading import Lock

from apscheduler.triggers.cron import CronTrigger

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
from .feeds import migrate_feeds, parse_feeds


_DESCRIPTION = "为每个 RSS 设置独立规则，添加订阅或查重后直接下载"
_DEFAULTS = {
    "enabled": False, "onlyonce": False, "notify": True, "cron": "*/30 * * * *",
    "feeds": "", "action": "subscribe", "proxy": False, "filter": False,
    "downloader": "", "save_path": "", "clear": False,
}
_FEED_EXAMPLE = (
    "https://example.com/rss/anime\ninclude=1080p|2160p\nexclude=RAW|无字幕\n\n"
    "https://example.org/rss/movie\ninclude=WEB-DL\nexclude=CAM\nsize=3-20"
)


class RssSubscribeRules(_PluginBase):
    plugin_name = "自定义 RSS 订阅增强"
    plugin_desc = _DESCRIPTION
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/rss.png"
    plugin_version = "1.0.0"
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

    def init_plugin(self, config: dict | None = None):
        self.stop_service()
        raw = config or {}
        self._config = {**_DEFAULTS, **{key: raw[key] for key in _DEFAULTS if key in raw}}
        self._config["feeds"] = migrate_feeds(raw)
        self._feeds, self._errors = parse_feeds(self._config["feeds"])
        try:
            self._cron = CronTrigger.from_crontab(self._config["cron"] or _DEFAULTS["cron"], timezone=settings.TZ)
        except ValueError:
            self._cron = None
            self._errors.append("执行周期须为有效的五段 Cron 表达式")
        for error in self._errors:
            logger.warning(f"[{self.plugin_name}] {error}")

        self._running = True
        logger.info(f"[{self.plugin_name}] v{self.plugin_version} 已加载，共 {len(self._feeds)} 个有效 RSS 地址")
        if self._config["clear"]:
            self.del_data("history")
            self._config["clear"] = False
            self.update_config(self._config)
        elif raw.get("address") and "feeds" not in raw:
            self.update_config(self._config)
        if self._config["onlyonce"] and self._feeds:
            if not scheduler.add_plugin_once_job(
                type(self).__name__, self._once_id, self._run_once, self.plugin_name, delay_seconds=3,
            ):
                logger.warning(f"[{self.plugin_name}] 宿主调度器尚未就绪，请重新保存配置后运行")

    def get_state(self) -> bool:
        return self._running and self._config["enabled"] and bool(self._feeds)

    def get_service(self) -> list[dict]:
        if not self.get_state() or self._cron is None:
            return []
        return [{"id": "RssSubscribeRules", "name": self.plugin_name,
                 "trigger": self._cron, "func": self.check, "kwargs": {}}]

    @staticmethod
    def get_command() -> list[dict]:
        return []

    def get_api(self) -> list[dict]:
        return []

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
                self._refresh()

    def check(self):
        with self._lock:
            if self.get_state():
                self._refresh()

    def _refresh(self):
        feeds = RssHelper()
        direct = self._config["action"] == "download"
        download = DownloadChain() if direct else None
        subscribe = None if direct else SubscribeChain()
        downloader = self._config["downloader"] or None
        coverage = DownloadCoverage(download, self.chain.recognize_media, downloader) if direct else None
        filter_groups = (
            self.systemconfig.get(SystemConfigKey.SubscribeFilterRuleGroups) if self._config["filter"] else None
        )
        history = self.get_data("history") or []
        for feed in self._feeds:
            try:
                entries = feeds.parse(feed.url, proxy=self._config["proxy"])
            except Exception as error:
                logger.warning(f"[{self.plugin_name}] 第 {feed.line} 行 RSS 读取失败（{type(error).__name__}）")
                continue
            if entries is None or entries is False:
                logger.warning(f"[{self.plugin_name}] 第 {feed.line} 行 RSS 未返回数据")
                continue
            accepted = 0
            for entry in entries:
                try:
                    record = self._process_entry(entry, feed, filter_groups, download, subscribe, coverage)
                except Exception as error:
                    logger.warning(f"[{self.plugin_name}] 第 {feed.line} 行 RSS 条目处理失败（{type(error).__name__}）")
                    continue
                if record:
                    history.append(record)
                    accepted += 1
            logger.info(f"[{self.plugin_name}] 第 {feed.line} 行 RSS 已刷新，成功处理 {accepted} 个条目")
        self.save_data("history", history[-200:])

    def _process_entry(self, entry, feed, filter_groups, download, subscribe, coverage):
        title = entry.get("title")
        description = entry.get("description") or ""
        size = entry.get("size")
        if not title or not feed.matches(title, description, size):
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
        if media.type == MediaType.MOVIE and library:
            return None
        if coverage:
            if not torrent.enclosure:
                return None
            submit, missing = coverage.missing(title, meta, media, library)
            if not submit:
                logger.info(f"[{self.plugin_name}] 已入库、已提交或无法单独补齐，跳过 {title}")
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
                "action": "下载" if coverage else "订阅"}

    def get_form(self) -> tuple[list[dict], dict]:
        downloads = [{"title": "由 MoviePilot 自动选择", "value": ""}]
        downloads.extend({"title": name, "value": name} for name in DownloaderHelper().get_configs())

        def field(component, name, label, cols=4, **props):
            return {"component": "VCol", "props": {"cols": 12, "md": cols}, "content": [
                {"component": component, "props": {"model": name, "label": label, **props}},
            ]}

        fields = [
            field("VSwitch", "enabled", "启用插件"),
            field("VSwitch", "onlyonce", "立即运行一次"),
            field("VSwitch", "proxy", "使用代理服务器"),
            field("VCronField", "cron", "执行周期", 6),
            field("VSelect", "action", "动作", 6, items=[
                {"title": "订阅", "value": "subscribe"}, {"title": "下载", "value": "download"},
            ]),
            field("VTextarea", "feeds", "RSS 地址与过滤规则", 12, rows=9, placeholder=_FEED_EXAMPLE,
                  hint="每组先填网址，随后按需填写 include=、exclude=、size=。下一行网址开启新组。",
                  **{"persistent-hint": True}),
            field("VSelect", "downloader", "下载器", 6, items=downloads, show="action === 'download'"),
            field("VTextField", "save_path", "保存目录", 6, placeholder="留空自动", show="action === 'download'"),
            field("VSwitch", "filter", "使用订阅优先级规则"),
            field("VSwitch", "notify", "发送订阅通知", show="action === 'subscribe'"),
            field("VSwitch", "clear", "清理历史记录"),
        ]
        return [{"component": "VForm", "content": [{"component": "VRow", "content": fields}]}], _DEFAULTS.copy()

    def get_page(self) -> list[dict]:
        page = [
            {"component": "VAlert", "props": {"type": "warning", "text": error}}
            for error in self._errors
        ]
        history = self.get_data("history") or []
        if not history:
            return page + [{"component": "p", "text": "暂无订阅或下载记录。"}]
        return page + [{"component": "VList", "content": [
            {"component": "VListItem", "props": {
                "title": record["title"], "subtitle": f"{record['time']} · {record['action']}",
            }}
            for record in reversed(history)
        ]}]

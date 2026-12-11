"""MoviePilot V3 的 qBittorrent 智能体积调度插件。"""

from dataclasses import dataclass, replace
from datetime import datetime
from ntpath import normpath as normalize_windows_path
from pathlib import Path, PurePosixPath, PureWindowsPath
from posixpath import normpath as normalize_posix_path
from threading import Lock
from time import time

from apscheduler.triggers.cron import CronTrigger

from app.schemas.system import TransferDirectoryConf
from app.schemas.types import EventType, MessageType, SystemConfigKey
from app.sdk import scheduler
from app.sdk.config import settings
from app.sdk.events import Event, eventmanager
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.sdk.services import DownloaderHelper, ServiceConfigHelper

from .queue import (
    ACTIVE_STATES, DEFAULTS, GIB, PAUSED_STATES, DiskBudget, Torrent,
    choose_starts, choose_stops, normalize_config,
)

_DESCRIPTION = "按剩余下载体积调度 qBittorrent 队列，支持加权排序、磁盘保护和死种检测"


@dataclass
class _DownloaderResult:
    """记录一轮调度的队列统计与操作结果。"""

    name: str
    status: str = "下载器不可用"
    queue: tuple[int, int, int] | None = None
    paused: int = 0
    started: int = 0
    disk_skipped: int = 0


class QbSmartQueue(_PluginBase):
    plugin_name = "qBittorrent 智能体积调度"
    plugin_desc = _DESCRIPTION
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/Qbittorrent_A.png"
    plugin_version = "3.0.3"
    plugin_author = "leyung"
    author_url = "https://github.com/leyung"
    project_url = "https://github.com/leyung/MoviePilot-Plugins"
    plugin_config_prefix = "qbsmartqueue_"
    plugin_order = 5
    auth_level = 2

    _run_lock = Lock()
    _once_id = "run_once"

    def __init__(self):
        super().__init__()
        self._config = normalize_config({})
        self._running = False
        self._cron = None
        self._last_run: tuple[datetime, tuple[_DownloaderResult, ...]] | None = None

    def init_plugin(self, config: dict | None = None) -> None:
        """读取配置，使用宿主调度器登记一次性运行。"""
        self.stop_service()
        self._config = normalize_config(config or {})
        self._last_run = None
        try:
            self._cron = CronTrigger.from_crontab(self._config["cron"], timezone=settings.TZ)
        except ValueError as error:
            self._cron = None
            logger.warning(f"[{self.plugin_name}] Cron 配置无效，定时服务未注册：{error}")
        self._running = True
        enabled = "已启用" if self._config["enabled"] else "未启用"
        logger.info(
            f"{self.plugin_name} v{self.plugin_version} 已加载，{enabled}，"
            f"配置了 {len(self._config['downloaders'])} 个下载器"
        )
        if self._config["onlyonce"] and self._config["downloaders"]:
            scheduled = scheduler.add_plugin_once_job(
                type(self).__name__, self._once_id, self._run_once,
                f"{self.plugin_name}立即运行一次", delay_seconds=3,
            )
            if not scheduled:
                logger.warning(f"[{self.plugin_name}] 宿主调度器尚未就绪，请就绪后重新保存配置")

    def _run_once(self) -> None:
        with self._run_lock:
            if self._running and self._config["onlyonce"]:
                self._config["onlyonce"] = False
                self.update_config(self._config)
                self._run_queue()

    def get_state(self) -> bool:
        return self._running and self._config["enabled"] and bool(self._config["downloaders"])

    @staticmethod
    def get_command() -> list[dict]:
        return [{
            "cmd": "/smart_queue",
            "event": EventType.PluginAction,
            "desc": "立即执行 qBittorrent 智能体积调度",
            "category": "qBittorrent",
            "data": {"action": "smart_queue"},
        }]

    def get_service(self) -> list[dict]:
        if not self.get_state() or self._cron is None:
            return []
        return [{
            "id": "QbSmartQueue",
            "name": self.plugin_name,
            "trigger": self._cron,
            "func": self.manage_queue,
            "kwargs": {},
        }]

    def get_api(self) -> list[dict]:
        return []

    def get_page(self) -> list[dict]:
        """显示缓存的调度结果，打开详情时无需连接下载器。"""
        config = self._config
        if not config["downloaders"]:
            state = "尚未配置下载器，请在插件设置中选择 qBittorrent 下载器。"
        elif not self.get_state():
            state = "自动调度未启用，可在插件设置中启用或执行一次。"
        elif self._cron is None:
            state = "Cron 表达式无效，请在插件设置中修正。"
        else:
            state = f"自动调度已启用，执行周期 {config['cron']}。"
        last_run = self._last_run
        summary = "本次加载后尚未执行调度。"
        if last_run is not None:
            finished, results = last_run
            summary = f"最近调度结束于 {finished:%Y-%m-%d %H:%M:%S %Z}。"
        page = [{"component": "VAlert", "props": {
            "type": "info", "variant": "tonal", "text": f"{state} {summary}",
        }}]
        if last_run is None:
            return page

        headers = ("下载器", "本轮结果", "调度前活跃", "调度前等待", "调度前活跃剩余",
                   "已暂停", "请求放行", "磁盘空间跳过")
        rows = []
        for item in results:
            queue = ("—", "—", "—")
            if item.queue is not None:
                active, waiting, remaining = item.queue
                queue = (str(active), str(waiting), f"{remaining / GIB:.2f} GiB")
            values = (item.name, item.status, *queue, item.paused, item.started, item.disk_skipped)
            rows.append({
                "component": "tr",
                "content": [{"component": "td", "text": str(value)} for value in values],
            })
        page.append({
            "component": "VTable",
            "props": {"density": "compact", "class": "mt-4"},
            "content": [
                {"component": "thead", "content": [{
                    "component": "tr",
                    "content": [{"component": "th", "text": title} for title in headers],
                }]},
                {"component": "tbody", "content": rows},
            ],
        })
        return page

    @eventmanager.register(EventType.PluginAction)
    def handle_command(self, event: Event) -> None:
        if event and (event.event_data or {}).get("action") == "smart_queue":
            self.manage_queue()

    @eventmanager.register(EventType.DownloadAdded)
    def on_download_added(self, event: Event) -> None:
        # 多个下载器可能使用同一块磁盘，每个触发周期都需要完整快照。
        self.manage_queue()

    def manage_queue(self) -> None:
        with self._run_lock:
            if self.get_state():
                self._run_queue()

    def stop_service(self) -> None:
        with self._run_lock:
            self._running = False
        if self._config["onlyonce"]:
            scheduler.remove_plugin_once_job(type(self).__name__, self._once_id)

    def _run_queue(self) -> None:
        results = {name: _DownloaderResult(name) for name in self._config["downloaders"]}
        try:
            self._schedule_queue(results)
        except Exception:
            for item in results.values():
                item.status = "调度失败"
            logger.exception(f"[{self.plugin_name}] 调度失败")
        finally:
            timezone = self._cron.timezone if self._cron else None
            self._last_run = datetime.now().astimezone(timezone), tuple(results.values())
            statuses = "、".join(f"{item.name} {item.status}" for item in results.values())
            logger.info(f"[{self.plugin_name}] 调度结束，{statuses}")

    def _schedule_queue(self, results: dict[str, _DownloaderResult]) -> None:
        config = self._config
        names = config["downloaders"]
        services = DownloaderHelper().get_services(type_filter="qbittorrent", name_filters=names)
        if not services:
            logger.warning(f"[{self.plugin_name}] 所选 qBittorrent 下载器当前不可用")
            return
        tags = frozenset(tag.strip() for tag in (settings.TORRENT_TAG or "").split(",") if tag.strip())
        if config["mponly"] and not tags:
            for name in services:
                results[name].status = "MoviePilot 种子标签为空"
            logger.warning(f"[{self.plugin_name}] 已启用标签筛选，但 MoviePilot 种子标签为空")
            return
        required_tags = tags if config["mponly"] else frozenset()
        exclude_tags = frozenset(config["exclude_tags"])

        def is_managed(torrent: Torrent) -> bool:
            return required_tags <= torrent.tags and exclude_tags.isdisjoint(torrent.tags)

        disks = DiskBudget(config["download_paths"], int(config["min_free_gb"] * GIB))
        for path in disks.unavailable:
            logger.warning(f"[{self.plugin_name}] 无法读取监控目录空间：{path}")

        snapshots = {}
        for name, service in services.items():
            try:
                snapshots[name] = self._fetch(service)
            except Exception:
                results[name].status = "读取队列失败"
                logger.exception(f"[{name}] 读取 qBittorrent 队列失败")

        blocked = set()
        for name, torrents in snapshots.items():
            service = services[name]
            result = results[name]
            try:
                managed = [t for t in torrents if is_managed(t)]
                active = [t for t in managed if t.state in ACTIVE_STATES]
                result.queue = (
                    len(active),
                    sum(t.state in PAUSED_STATES for t in managed),
                    sum(t.left for t in active),
                )
                dead, newly_dead = self._observe_dead(name, service, managed)
                waiting = [t for t in managed if t.state in PAUSED_STATES and t.hash not in dead]
                dead_stops = [
                    t for t in active if t.hash in dead and t.looks_dead
                    and config["dead_seed_action"] == "pause"
                ]
                dead_stop_hashes = {t.hash for t in dead_stops}
                actions = choose_stops(
                    [t for t in active if t.hash not in dead_stop_hashes], waiting, disks, config,
                )
                actions["已确认死种，暂停"] = dead_stops
                stop_ids = list(dict.fromkeys(t.hash for batch in actions.values() for t in batch))
                if newly_dead:
                    self._report(name, {"确认死种": newly_dead})
                if stop_ids:
                    accepted = service.instance.stop_torrents(ids=stop_ids)
                    updated = self._fetch(service)
                    snapshots[name] = updated
                    after = {t.hash: t.state for t in updated}
                    confirmed_stops = {
                        reason: [t for t in batch if after.get(t.hash) in PAUSED_STATES]
                        for reason, batch in actions.items()
                    }
                    result.paused = sum(len(batch) for batch in confirmed_stops.values())
                    self._report(name, confirmed_stops)
                    if not accepted or any(after.get(h) in ACTIVE_STATES for h in stop_ids):
                        result.status = "暂停结果未确认"
                        blocked.add(name)
                        logger.warning(f"[{name}] 暂停结果尚未确认，本轮跳过放行")
            except Exception:
                result.status = "暂停阶段失败"
                blocked.add(name)
                logger.exception(f"[{name}] 调度暂停阶段失败，本轮跳过放行")

        # 跳过调度的活跃种子也会继续写盘，和其他活跃种子一起预留空间。
        for torrents in snapshots.values():
            for torrent in torrents:
                if torrent.state in ACTIVE_STATES:
                    disks.reserve(torrent)

        for name, torrents in snapshots.items():
            if name in blocked:
                continue
            result = results[name]
            result.status = "已完成"
            try:
                managed = [t for t in torrents if is_managed(t)]
                active = [t for t in managed if t.state in ACTIVE_STATES]
                confirmed = self._confirmed(name) if config["enable_dead_seed_detection"] else set()
                waiting = [t for t in managed if t.state in PAUSED_STATES and t.hash not in confirmed]
                starts, skipped, oversized = choose_starts(active, waiting, disks, config)
                result.disk_skipped = len(skipped)
                if skipped:
                    logger.info(f"[{name}] 磁盘空间不足或不可读，跳过 {len(skipped)} 个任务")
                if starts:
                    if services[name].instance.start_torrents(ids=[t.hash for t in starts]):
                        result.started = len(starts)
                        self._report(name, {
                            "请求放行": [t for t in starts if t != oversized],
                            "防死锁放行": [oversized] if oversized else [],
                        })
                    else:
                        result.status = "放行请求未确认"
                        logger.warning(f"[{name}] qBittorrent 未确认放行请求")
            except Exception:
                result.status = "放行阶段失败"
                logger.exception(f"[{name}] 调度放行阶段失败")

    @staticmethod
    def _fetch(service) -> list[Torrent]:
        data, failed = service.instance.get_torrents()
        if failed:
            raise RuntimeError("qBittorrent 查询失败")
        mappings = service.config.path_mapping or []
        torrents = []
        for item in data:
            if item.get("hash"):
                torrent = Torrent.from_qb(item)
                path = QbSmartQueue._storage_path(torrent.path, mappings)
                torrents.append(replace(torrent, path=path))
        return torrents

    @staticmethod
    def _storage_path(save_path: str, mappings: list) -> str:
        """使用下载器的路径映射将远端保存路径转成本地监控路径。"""
        best_match = None
        for local_root, remote_root in mappings:
            if PureWindowsPath(remote_root).drive or "\\" in remote_root:
                remote = PureWindowsPath(normalize_windows_path(remote_root))
                target = PureWindowsPath(normalize_windows_path(save_path))
            else:
                remote = PurePosixPath(normalize_posix_path(remote_root))
                target = PurePosixPath(normalize_posix_path(save_path))
            if not remote.is_absolute():
                continue
            if target.is_relative_to(remote) and (
                best_match is None or len(remote.parts) > best_match[0]
            ):
                local = Path(local_root.removeprefix("local:"), *target.relative_to(remote).parts)
                best_match = len(remote.parts), local
        return str(best_match[1]) if best_match else save_path

    def _dead_state(self, name: str) -> dict:
        state = self.get_data(f"dead_seed_state:{name}")
        return state if isinstance(state, dict) else {}

    def _confirmed(self, name: str) -> set[str]:
        return set(self._dead_state(name).get("confirmed", []))

    def _observe_dead(self, name: str, service, torrents: list[Torrent]) -> tuple[set, list[Torrent]]:
        """持续观察死种，按下载器隔离并持久化候选及确认信息。"""
        config = self._config
        if not config["enable_dead_seed_detection"]:
            return set(), []
        previous = self._dead_state(name)
        seen = {t.hash for t in torrents}
        confirmed = set(previous.get("confirmed", [])) & seen
        candidates = {}
        newly_confirmed = []
        now = time()
        wait_seconds = config["dead_seed_confirmed_hours"] * 3600

        for t in torrents:
            if t.hash in confirmed:
                if t.state in ACTIVE_STATES and (t.complete or t.speed > 0 or (t.seeders or 0) > 0):
                    confirmed.remove(t.hash)
                continue
            if not t.looks_dead:
                continue
            since = previous.get("candidates", {}).get(t.hash, now)
            candidates[t.hash] = since
            if now - since >= wait_seconds:
                newly_confirmed.append(t)

        tag = config["dead_seed_tag"]
        if newly_confirmed and tag and not service.instance.set_torrents_tag(
            ids=[t.hash for t in newly_confirmed], tags=[tag],
        ):
            logger.warning(f"[{name}] 死种标签写入失败，下轮重试")
            newly_confirmed = []
        for t in newly_confirmed:
            confirmed.add(t.hash)
            candidates.pop(t.hash)
        current = {"confirmed": sorted(confirmed), "candidates": candidates}
        if current != previous:
            self.save_data(f"dead_seed_state:{name}", current)
        return confirmed, newly_confirmed

    def _report(self, downloader: str, actions: dict[str, list[Torrent]]) -> None:
        lines = [
            f"{action} {len(items)} 个：{', '.join(t.name for t in items[:5])}"
            for action, items in actions.items() if items
        ]
        if not lines:
            return
        logger.info(f"[{downloader}] {'；'.join(lines)}")
        if self._config["notify"]:
            try:
                self.post_message(
                    mtype=MessageType.SiteMessage, title=self.plugin_name,
                    text="\n".join([f"下载器 {downloader}", *lines]),
                )
            except Exception:
                logger.exception(f"[{downloader}] 发送调度通知失败")

    def get_form(self) -> tuple[list[dict], dict]:
        downloaders = [
            {"title": name, "value": name}
            for name, item in DownloaderHelper().get_configs().items()
            if item.type == "qbittorrent"
        ]
        directories = ServiceConfigHelper.get_configs(SystemConfigKey.Directories, TransferDirectoryConf)
        paths = sorted({
            path for directory in directories
            if directory.storage == "local"
            and (path := (directory.download_path or "").removeprefix("local:"))
            and Path(path).is_absolute()
        })
        groups = [
            [("enabled", "启用插件", "VSwitch", {}),
             ("notify", "发送通知", "VSwitch", {}),
             ("onlyonce", "立即运行一次", "VSwitch", {})],
            [("downloaders", "下载器", "VSelect", {"items": downloaders, "multiple": True, "chips": True}),
             ("cron", "执行周期", "VCronField", {})],
            [("mponly", "仅 MoviePilot 任务", "VSwitch", {}),
             ("max_capacity_gb", "最大并发下载体积 (GiB)", "VTextField", {"min": 0, "step": "any"}),
             ("max_active_downloads", "最大并发下载任务数", "VTextField",
              {"min": 0, "step": 1, "hint": "每个下载器单独计算，0 表示不限数量。",
               "persistent-hint": True})],
            [("exclude_tags", "跳过调度的种子标签", "VCombobox",
              {"multiple": True, "chips": True, "clearable": True, "delimiters": [","],
               "hint": "填写 qBittorrent 标签，按回车添加。命中任一标签即跳过调度。",
               "persistent-hint": True})],
            [(key, label, "VTextField", {"min": 0, "max": 10, "step": "any"})
             for key, label in (("weight_wait", "等待时间权重"), ("weight_size", "体积权重"),
                                ("weight_seeders", "做种数权重"), ("weight_progress", "完成度权重"))],
            [("enable_low_speed_tolerance", "低速种子宽容", "VSwitch", {}),
             ("low_speed_threshold_kib", "低速阈值 (KiB/s)", "VTextField", {"min": 0, "step": "any"}),
             ("low_speed_stalled_only", "仅 stalledDL 生效", "VSwitch", {})],
            [("download_paths", "监控下载目录", "VCombobox",
              {"multiple": True, "chips": True, "clearable": True, "items": paths,
               "hint": "选择下载目录，或输入本地绝对路径后按回车", "persistent-hint": True}),
             ("min_free_gb", "最低磁盘剩余空间 (GiB)", "VTextField", {"min": 0, "step": "any"})],
            [("enable_dead_seed_detection", "启用死种检测", "VSwitch", {}),
             ("dead_seed_confirmed_hours", "确认阈值（小时）", "VTextField", {"min": 0, "step": "any"}),
             ("dead_seed_action", "确认后动作", "VSelect", {"items": [
                 {"title": "仅通知", "value": "notify"}, {"title": "暂停", "value": "pause"},
             ]}),
             ("dead_seed_tag", "qBittorrent 标签", "VTextField", {"clearable": True})],
        ]
        rows = []
        for group in groups:
            columns = []
            for key, label, component, extra in group:
                props = {"model": key, "label": label, **extra}
                if "min" in extra:
                    props["type"] = "number"
                columns.append({
                    "component": "VCol", "props": {"cols": 12, "md": 12 // len(group)},
                    "content": [{"component": component, "props": props}],
                })
            rows.append({"component": "VRow", "content": columns})
        return [{"component": "VForm", "content": rows}], normalize_config(DEFAULTS)

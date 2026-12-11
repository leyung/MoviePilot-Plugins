"""MoviePilot V3 的 qBittorrent 智能拆包下载插件。"""

from dataclasses import asdict
from json import dumps
from math import isfinite
from pathlib import Path, PurePosixPath, PureWindowsPath
from re import fullmatch
from threading import Lock

from apscheduler.triggers.interval import IntervalTrigger
from fastapi import Depends
from pydantic import BaseModel

from app.api.dependencies.auth import get_current_active_superuser
from app.application.directory import DirectoryHelper
from app.chain.transfer import TransferChain
from app.schemas import Response
from app.schemas.file import FileItem
from app.schemas.system import TransferDirectoryConf
from app.sdk.config import settings
from app.sdk.logging import logger
from app.sdk.plugin import _PluginBase
from app.sdk.queries import list_transfer_history
from app.sdk.services import DownloaderHelper, StorageHelper

from .batch import (
    CHECKING, GIB, MAX_ORGANIZE_ATTEMPTS, POLL_SECONDS, QUIET, UNAVAILABLE,
    Batch, BatchError, BatchState, TorrentFile,
)

_DESCRIPTION = "按标签接管种子，根据容量上限和磁盘可用空间分批下载，通过 MoviePilot 自动整理。"
_DEFAULTS = {
    "enabled": False, "downloader": "", "tag": "智能拆包下载",
    "download_path": "", "directory": "", "batch_gib": 50, "reserve_gib": 1,
    "completion_action": "keep",
}
_HISTORY_PAGE = {"count": 1}


class RetryRequest(BaseModel):
    torrent_hash: str
    added_on: int
    file_index: int


class _BatchTransferChain(TransferChain):
    CONFIG_WATCH = set()

    def _TransferChain__init(self) -> bool:
        # 拆包整理同步执行，复用宿主的整理流程而无需启动额外的 worker。
        return False

    def _can_cleanup_transfer(self, task) -> bool:
        # 保护同一下载目录中仍在下载的其他种子文件。
        return False


class QbFileBatch(_PluginBase):
    plugin_name = "qBittorrent 智能拆包下载"
    plugin_desc = _DESCRIPTION
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/Qbittorrent_A.png"
    plugin_version = "0.8.0"
    plugin_author = "leyung"
    author_url = "https://github.com/leyung"
    project_url = "https://github.com/leyung/MoviePilot-Plugins"
    plugin_config_prefix = "qbfilebatch_"
    plugin_order = 6
    auth_level = 2

    _run_lock = Lock()

    def __init__(self):
        super().__init__()
        self._enabled = False
        self._config = _DEFAULTS.copy()
        self._retry_rows = []
        self._status = "请在插件设置中选择 qBittorrent 下载器。"

    def init_plugin(self, config: dict | None = None):
        with self._run_lock:
            self._config = _DEFAULTS | (config or {})
            self._enabled = bool(self._config["enabled"])
            self._retry_rows = []
            self._status = "等待第一次检查。" if self._enabled else "智能拆包下载未启用。"
            logger.info(f"{self.plugin_name} v{self.plugin_version} 已加载。")

    def get_state(self):
        return self._enabled

    def get_service(self):
        if not self.get_state():
            return []
        return [{
            "id": type(self).__name__,
            "name": self.plugin_name,
            "trigger": IntervalTrigger(seconds=POLL_SECONDS, timezone=settings.TZ),
            "func": self.run_batch,
            "kwargs": {},
        }]

    def stop_service(self):
        with self._run_lock:
            self._enabled = False
            if (chain := _BatchTransferChain.get_existing_instance()) is not None:
                _BatchTransferChain.release_existing_instance(chain)

    @staticmethod
    def get_command():
        return []

    def get_api(self):
        return [{
            "path": "/retry_organize",
            "endpoint": self.retry_organize,
            "methods": ["POST"],
            "auth": "bear",
            "dependencies": [Depends(get_current_active_superuser)],
            "summary": "重新排队整理视频",
        }]

    def retry_organize(self, payload: RetryRequest) -> Response:
        with self._run_lock:
            name = str(self._config["downloader"] or "").strip()
            if not self.get_state() or not fullmatch(r"[0-9a-fA-F]{40}", payload.torrent_hash):
                return Response(success=False, message="当前没有可重试的整理任务。")
            key = f"batch:{name}:{payload.torrent_hash}"
            saved = self.get_data(key)
            if saved is not None:
                state = BatchState.from_saved(saved)
                if state.added_on == payload.added_on:
                    for item in state.awaiting_organize:
                        if item.index == payload.file_index and item.organize_attempts:
                            item.organize_attempts = 0
                            item.organize_retry_at = 0
                            item.organize_status = ""
                            self.save_data(key, asdict(state))
                            self._retry_rows = [row for row in self._retry_rows if row["params"] != payload.model_dump()]
                            return Response(success=True, message="视频已重新排队，下一轮检查时会重试整理。")
            return Response(success=False, message="该视频当前没有待重试的整理任务。")

    def get_page(self):
        page = [{"component": "VAlert", "props": {
            "type": "info", "variant": "tonal", "text": self._status, "style": "white-space: pre-wrap",
        }}]
        for row in self._retry_rows:
            page.append({"component": "div", "props": {"class": "mt-3"}, "content": [
                {"component": "VAlert", "props": {
                    "type": "warning", "variant": "tonal", "text": row["text"],
                    "style": "white-space: pre-wrap; overflow-wrap: anywhere",
                }},
                {"component": "VBtn", "props": {"class": "mt-2", "variant": "tonal"}, "text": "重试整理",
                 "events": {"click": {
                     "api": f"plugin/{type(self).__name__}/retry_organize", "method": "post", "params": row["params"],
                 }}},
            ]})
        return page

    def get_form(self):
        downloaders = [
            {"title": name, "value": name}
            for name, config in DownloaderHelper().get_configs().items()
            if config.type == "qbittorrent"
        ]
        directories = [
            {
                "title": f"{directory.name or directory.download_path or '整理目录'} · {directory.library_path}",
                "value": self._directory_key(directory),
            }
            for directory in DirectoryHelper.get_dirs() if directory.library_path
        ]
        fields = [
            ("VSwitch", "enabled", "启用智能拆包下载", {}),
            ("VSelect", "downloader", "qBittorrent 下载器", {"items": downloaders}),
            ("VTextField", "tag", "qBittorrent 种子标签", {"placeholder": _DEFAULTS["tag"]}),
            ("VSelect", "directory", "MoviePilot 整理目录（可选）", {
                "items": [{"title": "按 MoviePilot 目录设置自动匹配", "value": ""}, *directories],
                "clearable": True,
            }),
            ("VTextField", "download_path", "专用下载目录（可选）", {
                "placeholder": "/downloads/batch",
                "hint": "可限定种子的实际保存目录。手选整理目录且种子保存在其下载路径之外时需填写。",
            }),
            ("VTextField", "reserve_gib", "下载盘可用空间下限（GiB）", {
                "type": "number", "min": 0, "step": "any",
                "hint": "插件按下载速度提前暂停，空间恢复后可缩小批次续传。填 0 可关闭低空间暂停。",
                "persistent-hint": True,
            }),
            ("VTextField", "batch_gib", "每批文件总大小上限（GiB）", {
                "type": "number", "min": 0, "step": "any",
            }),
            ("VSelect", "completion_action", "拆包完成后", {
                "items": [
                    {"title": "不执行额外操作", "value": "keep"},
                    {"title": "仅删除种子", "value": "delete_torrent"},
                    {"title": "删除种子和文件", "value": "delete_with_files"},
                ],
                "hint": "所有视频完成整理且下载源文件已移除后执行。",
                "persistent-hint": True,
            }),
        ]
        return [
            {"component": "VAlert", "props": {"type": "info", "variant": "tonal", "text": (
                "为需要拆包的种子添加所设标签。插件按容量与下载盘可用空间选择每批文件，"
                "并调用 MoviePilot 自动整理，等待下载源文件移除后检查换批所需空间。"
            )}},
            {"component": "VForm", "content": [{
                "component": "VRow", "content": [
                    {"component": "VCol", "props": {"cols": 12, "md": 6}, "content": [{
                        "component": widget, "props": {"model": model, "label": label, **props},
                    }]} for widget, model, label, props in fields
                ],
            }]},
        ], _DEFAULTS.copy()

    def run_batch(self):
        with self._run_lock:
            if not self.get_state():
                return
            try:
                status = self._step()
            except BatchError as error:
                status = str(error)
            except Exception:
                status = "分批下载检查失败，请查看插件日志。"
                logger.exception(f"[{self.plugin_name}] 分批下载检查失败")
            if status != self._status:
                self._status = status
                logger.info(f"[{self.plugin_name}] {status}")

    def _step(self):
        self._retry_rows = []
        name = str(self._config["downloader"] or "").strip()
        tag = str(self._config["tag"] or "").strip()
        if not name:
            raise BatchError("请选择 qBittorrent 下载器。")
        if not tag or "," in tag:
            raise BatchError("请填写一个 qBittorrent 标签名称。")
        directory = self._selected_directory()
        reserve = self._size_setting("reserve_gib", "下载盘可用空间下限", 0)
        limit = self._size_setting("batch_gib", "每批文件总大小上限", 1)

        service = DownloaderHelper().get_service(name, type_filter="qbittorrent")
        if not service or not service.instance.qbc:
            raise BatchError("所选 qBittorrent 下载器不可用。")
        qb = service.instance
        queue, failed = qb.get_torrents(tags=tag)
        if failed:
            raise BatchError("读取 qBittorrent 任务失败。")
        tagged = [
            torrent for torrent in queue
            if tag in {value.strip() for value in (torrent.get("tags") or "").split(",")}
            and fullmatch(r"[0-9a-fA-F]{40}", torrent.get("hash") or "")
        ]
        if not tagged:
            return f"等待带有「{tag}」标签的种子。"
        preferences = qb.qbc.app_preferences()
        if preferences.get("temp_path_enabled") or preferences.get("preallocate_all"):
            raise BatchError("请关闭 qBittorrent 的「未完成种子保存到」及「为所有文件预分配磁盘空间」。")

        tasks = []
        for torrent in sorted(tagged, key=lambda item: (item.get("added_on") or 0, item["hash"])):
            saved = self.get_data(f"batch:{name}:{torrent['hash']}")
            state = BatchState.from_saved(saved) if saved is not None else None
            tasks.append((torrent, state))
        active = next((torrent["hash"] for torrent, state in tasks if state and state.current), None)

        # 同一个下载器只放行一个批次。先等其他带标签的种子停稳。
        just_paused = []
        for torrent, state in tasks:
            torrent_hash = torrent["hash"]
            if torrent_hash == active or torrent["state"] in QUIET | UNAVAILABLE | {"metaDL", "forcedMetaDL"}:
                continue
            if torrent["state"] not in CHECKING and not qb.stop_torrents(ids=torrent_hash):
                raise BatchError(f"qBittorrent 未确认暂停 {torrent['name']}。")
            just_paused.append(torrent["name"])
        if just_paused:
            return f"等待带标签的种子停稳：{', '.join(just_paused)}。"

        results = []
        for torrent, state in tasks:
            allow_download = active is None or torrent["hash"] == active
            if not allow_download and (state is None or not (state.awaiting_organize or state.awaiting_cleanup)):
                continue
            try:
                message, state = self._step_torrent(
                    name, service, directory, torrent, state, reserve, limit, allow_download=allow_download,
                )
            except BatchError as error:
                message = str(error)
            completed = len(state.done) if state else 0
            progress = f"{completed}/{len(state.queue)}" if state and state.queue is not None else str(completed)
            waiting_cleanup = len(state.awaiting_cleanup) if state else 0
            cleanup = f" · 待源文件移除 {waiting_cleanup} 个" if waiting_cleanup else ""
            waiting_organize = len(state.awaiting_organize) if state else 0
            organize = f" · 待整理 {waiting_organize} 个" if waiting_organize else ""
            results.append(f"{torrent['name']} · 已处理 {progress} 个视频{cleanup}{organize}\n{message}")
            if state:
                self._add_retry_rows(torrent, state)
                if state.current and active is None:
                    active = torrent["hash"]
        skipped = len(tasks) - len(results)
        if skipped:
            results.append(f"另有 {skipped} 个带标签的种子。")
        return "\n\n".join(results)

    def _add_retry_rows(self, torrent, state):
        for item in state.awaiting_organize:
            if not item.organize_attempts:
                continue
            status = "等待手动重试" if item.organize_attempts >= MAX_ORGANIZE_ATTEMPTS else "等待自动重试"
            self._retry_rows.append({
                "text": f"{torrent['name']} · {item.name}\n{status} · {item.organize_status}",
                "params": {"torrent_hash": torrent["hash"], "added_on": state.added_on, "file_index": item.index},
            })

    def _size_setting(self, key, label, minimum):
        try:
            value = float(self._config[key] or 0) * GIB
        except (TypeError, ValueError, OverflowError):
            value = -1
        if not isfinite(value) or value < minimum:
            requirement = "正数" if minimum else "非负数字"
            raise BatchError(f"{label}必须是{requirement}。")
        return int(value)

    def _step_torrent(self, name, service, directory, torrent, state, reserve, limit, *, allow_download):
        qb = service.instance
        torrent_hash = torrent["hash"]

        status = torrent["state"]
        if torrent.get("auto_tmm"):
            raise BatchError("请将这个种子的管理模式切换为手动。")
        remote = torrent.get("save_path") or ""
        path = self._mapped_path(remote, service.config.path_mapping or [])
        if path is None or path.resolve() != path or not path.is_dir() or path == path.parent:
            raise BatchError(f"MoviePilot 无法使用种子保存目录 {remote}，请检查下载器路径映射。")
        explicit_path = str(self._config["download_path"] or "").strip()
        if explicit_path and path != Path(explicit_path):
            raise BatchError(f"种子保存目录 {remote} 经下载器路径映射后需与专用下载目录一致。")
        if directory is not None and not explicit_path and (
            StorageHelper().get_storage_type(directory.storage or "local") != "local"
            or not directory.download_path or not path.is_relative_to(Path(directory.download_path))
        ):
            raise BatchError("种子保存目录在所选配置的下载路径之外，请填写专用下载目录。")
        key = f"batch:{name}:{torrent_hash}"
        added_on = torrent.get("added_on")
        if not isinstance(added_on, int) or added_on <= 0:
            raise BatchError("qBittorrent 未返回有效的任务添加时间。")
        if status in {"metaDL", "forcedMetaDL"}:
            return "等待种子元数据。", state
        files = qb.get_files(torrent_hash)
        if not files:
            return "等待种子元数据和文件列表。", state
        if state is None:
            state = BatchState(str(path), added_on)
        elif state.root != str(path) or state.added_on != added_on:
            raise BatchError("种子的保存目录或添加时间与已有拆包记录不符。")

        metadata = qb.qbc.torrents_properties(torrent_hash=torrent_hash)
        piece_size = metadata.get("piece_size", 0)
        if not isinstance(piece_size, int) or piece_size <= 0:
            return "等待 qBittorrent 提供种子分片大小。", state
        extensions = {value.lower() for value in settings.RMT_MEDIAEXT}
        batch = Batch(
            qb, torrent_hash, path, reserve, limit, extensions,
            lambda data: self.save_data(key, asdict(data)),
            self._previous_history,
            lambda source, info: self._organize(source, info, directory),
            completion_action=self._config["completion_action"],
        )
        result = batch.step(
            state, status, [TorrentFile.from_qb(item) for item in files], piece_size, torrent.get("dlspeed") or 0,
            allow_download=allow_download,
        )
        return result, state

    @staticmethod
    def _directory_key(directory: TransferDirectoryConf) -> str:
        return dumps([
            directory.name, directory.storage, directory.download_path, directory.media_type,
            directory.media_category_id or directory.media_category, directory.library_storage, directory.library_path,
        ], ensure_ascii=False)

    def _selected_directory(self) -> TransferDirectoryConf | None:
        selected = self._config["directory"]
        if not selected:
            return None
        directories = [
            directory for directory in DirectoryHelper.get_dirs()
            if directory.library_path and self._directory_key(directory) == selected
        ]
        if len(directories) != 1:
            raise BatchError("请在插件设置中选择一项有效的 MoviePilot 整理目录。")
        return directories[0]

    @staticmethod
    def _mapped_path(remote, mappings):
        # MoviePilot 的下载器映射按「本地目录，qBittorrent 目录」保存。
        remote_path = PureWindowsPath(remote) if PureWindowsPath(remote).drive else PurePosixPath(remote)
        if not remote_path.is_absolute() or ".." in remote_path.parts:
            return None
        matches = []
        for local, server in mappings:
            prefix = type(remote_path)(server)
            if remote_path.is_relative_to(prefix):
                matches.append((len(prefix.parts), Path(local.removeprefix("local:"),
                                                        *remote_path.relative_to(prefix).parts)))
        if matches:
            return max(matches, key=lambda entry: entry[0])[1]
        return Path(remote)

    @staticmethod
    def _latest_success(source):
        items = list_transfer_history({"src": source.as_posix(), "status": True}, _HISTORY_PAGE).items
        return items[0] if items else None

    @classmethod
    def _previous_history(cls, source):
        history = cls._latest_success(source)
        return [history.id, history.date] if history else []

    @staticmethod
    def _organize(source: Path, info, directory: TransferDirectoryConf | None):
        fileitem = FileItem(
            storage="local", path=source.as_posix(), type="file",
            name=source.name, basename=source.stem, extension=source.suffix[1:],
            size=info.st_size, modify_time=info.st_mtime,
            modify_time_ns=info.st_mtime_ns, change_time_ns=info.st_ctime_ns,
        )
        return _BatchTransferChain().do_transfer(
            fileitem=fileitem, target_directory=directory, background=False, sync_extra_files=False,
        )

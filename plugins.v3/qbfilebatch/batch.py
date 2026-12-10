"""按文件总大小与下载盘可用空间编排种子批次。"""

from dataclasses import dataclass, field
from hashlib import file_digest
from pathlib import Path, PurePosixPath, PureWindowsPath
from shutil import disk_usage
from stat import S_ISREG
from time import time

GIB = 1024 ** 3
POLL_SECONDS = 15
PAUSED = {"pausedDL", "pausedUP", "stoppedDL", "stoppedUP"}
CHECKING = {"checkingDL", "checkingUP", "checkingResumeData", "allocating", "moving"}
QUIET = PAUSED | {"missingFiles"}
UNAVAILABLE = {"error", "unknown"}


class BatchError(Exception):
    """需要在详情页显示的等待条件。"""


@dataclass
class TorrentFile:
    index: int
    name: str
    size: int
    priority: int
    progress: float

    @classmethod
    def from_qb(cls, row):
        return cls(row["index"], row["name"], row["size"], row["priority"], row["progress"])


@dataclass
class CurrentFile:
    index: int
    name: str
    size: int
    previous_history: list[int | str | None]
    digest: str = ""
    identity: list[int] = field(default_factory=list)
    organize_retry_at: float = 0
    organize_status: str = ""


@dataclass
class BatchState:
    root: str
    added_on: int
    current: list[CurrentFile] = field(default_factory=list)
    done: dict[str, str] = field(default_factory=dict)
    phase: str = "selecting"
    organize_indexes: list[int] | None = None

    @classmethod
    def from_saved(cls, saved):
        data = dict(saved)
        current = data.pop("current", None)
        # 旧版把下载阶段保存在唯一的当前文件中。
        if isinstance(current, dict):
            legacy_file = dict(current)
            data["phase"] = legacy_file.pop("phase", "selecting")
            current = [legacy_file]
        return cls(current=[CurrentFile(**item) for item in current or []], **data)


def source_path(root: Path, name: str) -> Path:
    relative = PurePosixPath(name)
    if (not relative.parts or relative.is_absolute() or ".." in relative.parts
            or PureWindowsPath(name).drive or "\\" in name):
        raise BatchError(f"种子文件路径无效：{name}")
    path = root.joinpath(*relative.parts)
    if path.resolve() != path:
        raise BatchError(f"下载文件路径含符号链接：{path}")
    return path


def file_identity(path: Path) -> list[int]:
    if path.resolve() != path:
        raise BatchError(f"文件路径含符号链接：{path}")
    try:
        info = path.lstat()
    except FileNotFoundError:
        return []
    if not S_ISREG(info.st_mode):
        raise BatchError(f"路径需要是普通文件：{path}")
    return [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns]


def digest_file(path: Path, expected: list[int]) -> str:
    with path.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    if file_identity(path) != expected:
        raise BatchError(f"核对时文件发生变化：{path}")
    return digest


def format_space(size: int) -> str:
    for unit, divisor in (("GiB", GIB), ("MiB", 1024 ** 2), ("KiB", 1024)):
        if size >= divisor:
            return f"{size / divisor:.2f} {unit}"
    return f"{size} B"


class Batch:
    def __init__(self, qb, torrent_hash, root, reserve, limit, extensions, save, previous_history, destination, organize,
                 *, completion_action):
        self.qb = qb
        self.hash = torrent_hash
        self.root = root
        self.reserve = reserve
        self.limit = limit
        self.extensions = extensions
        self.save = save
        self.previous_history = previous_history
        self.destination = destination
        self.organize = organize
        self.completion_action = completion_action

    def step(self, state: BatchState, status: str, files: list[TorrentFile], piece_size: int,
             download_speed: int = 0) -> str:
        if status in CHECKING:
            return "等待 qBittorrent 完成校验或磁盘操作。"
        if status in UNAVAILABLE:
            raise BatchError(f"qBittorrent 状态为 {status}，请在下载器中检查任务。")
        if not state.current:
            return self.select_next(state, status, files, piece_size)

        selected = {item.index for item in state.current}
        by_index = {item.index: item for item in files}
        for item in state.current:
            observed = by_index.get(item.index)
            if observed is None or (observed.name, observed.size) != (item.name, item.size):
                raise BatchError(f"本批文件的索引、路径或大小已变化：{item.name}")
        items = [by_index[item.index] for item in state.current]
        wanted = {entry.index for entry in files if entry.priority > 0}

        if state.phase == "selecting":
            if status not in QUIET:
                return self.pause("等待暂停后设置本批文件优先级。")
            free = disk_usage(self.root).free
            costs = self.space_costs(items, piece_size)
            if free < self.reserve + sum(cost for _, cost in costs):
                return self.shrink_or_wait(state, costs, free)
            if wanted != selected:
                self.set_priorities(files, selected)
                return f"已请求设置本批 {len(items)} 个文件的优先级，等待 qBittorrent 确认。"
            if not self.qb.recheck_torrents(ids=self.hash):
                raise BatchError("qBittorrent 未确认重新校验请求。")
            state.phase = "checked"
            self.save(state)
            return f"已请求校验本批 {len(items)} 个文件及其分片。"

        if wanted != selected:
            if status not in QUIET:
                return self.pause("文件选择发生变化，已请求暂停。")
            raise BatchError("文件选择发生变化，请在 qBittorrent 恢复本批文件的选择。")
        if state.phase == "organizing":
            if status not in QUIET:
                return self.pause("等待种子暂停后整理本批文件。")
            return self.organize_next(state)

        if status == "missingFiles":
            raise BatchError("qBittorrent 报告本批文件丢失，请检查路径并重新校验。")
        completed = [item for item in items if item.progress == 1]
        if len(completed) == len(items):
            if status not in PAUSED:
                return self.pause(f"本批 {len(items)} 个文件已下载完成，等待种子暂停。")
            return self.begin_organizing(state, completed)

        if state.phase in {"checked", "space_paused"} or (state.phase == "starting" and status in PAUSED):
            if status not in PAUSED:
                return self.pause("等待校验或磁盘保护暂停完成。")
            if state.phase == "space_paused" and completed:
                return self.begin_organizing(state, completed)
            free = disk_usage(self.root).free
            costs = self.space_costs(items, piece_size)
            if free < self.reserve + sum(cost for _, cost in costs):
                if completed:
                    return self.begin_organizing(state, completed)
                return self.shrink_or_wait(state, costs, free)
            if not self.qb.start_torrents(ids=self.hash):
                raise BatchError("qBittorrent 未确认恢复下载请求。")
            state.phase = "starting"
            self.save(state)
            return f"已请求恢复下载本批 {len(items)} 个文件。"

        if status in PAUSED:
            return "本批下载已暂停，可在 qBittorrent 恢复。"
        free = disk_usage(self.root).free
        if self.reserve and free < self.reserve + max(0, download_speed) * POLL_SECONDS:
            paused = self.check_space_during_download(state, items, piece_size, free, download_speed)
            if paused is not None:
                return paused
        if state.phase == "starting":
            state.phase = "downloading"
            self.save(state)
        progress = sum(item.progress * item.size for item in items) / sum(item.size for item in items)
        return f"正在下载本批 {len(items)} 个文件（{progress:.1%}，已完成 {len(completed)} 个）。"

    def check_space_during_download(self, state, items, piece_size, free, download_speed):
        if free < self.reserve:
            reason = "低于下限，已请求暂停下载"
        else:
            incomplete = [item for item in items if item.progress < 1]
            remaining = sum(cost for _, cost in self.space_costs(incomplete, piece_size))
            predicted_write = min(download_speed * POLL_SECONDS, remaining)
            if free >= self.reserve + predicted_write:
                return None
            reason = f"预计 {POLL_SECONDS} 秒内新增写入可达 {format_space(predicted_write)}，已提前请求暂停下载"
        state.phase = "space_paused"
        self.save(state)
        return self.pause(f"{self.disk_space_status(free)}。{reason}。")

    def select_next(self, state, status, files, piece_size):
        if status not in QUIET:
            return self.pause("等待种子暂停后选择下一批文件。")
        pending = [
            item for item in files
            if item.size > 0 and Path(item.name).suffix.casefold() in self.extensions
            and state.done.get(str(item.index)) != item.name
        ]
        if pending:
            smallest = min(pending, key=lambda item: (item.size, item.index))
            eligible = [item for item in pending if item.size <= self.limit]
            free = disk_usage(self.root).free
            costs = self.space_costs(eligible, piece_size)
            chosen = self.pack_files(costs, free)
            if chosen:
                state.current = [
                    CurrentFile(item.index, item.name, item.size, self.previous_history(source_path(self.root, item.name)))
                    for item in chosen
                ]
                state.phase = "selecting"
                self.save(state)
                return f"下一批 {len(chosen)} 个文件，共 {format_space(sum(item.size for item in chosen))}。"
            if not costs:
                message = (f"还剩 {len(pending)} 个视频。最小文件 {smallest.name} 大小为 {format_space(smallest.size)}，"
                           f"超过每批上限 {format_space(self.limit)}。")
            else:
                message = f"还剩 {len(pending)} 个视频。{self.wait_for_space(free, costs)}"
        elif state.done:
            message = f"已整理 {len(state.done)} 个文件，拆包下载完成。"
            if self.completion_action in ("delete_torrent", "delete_with_files"):
                delete_files = self.completion_action == "delete_with_files"
                action = "删除种子和文件" if delete_files else "删除种子"
                if not self.qb.delete_torrents(ids=self.hash, delete_file=delete_files):
                    raise BatchError(f"{message}qBittorrent 未确认{action}请求，将在下次检查时重试。")
                return f"{message}已向 qBittorrent 请求{action}。"
        else:
            message = "未找到可整理的视频文件。"
        self.set_priorities(files, set())
        return message

    def space_costs(self, items, piece_size):
        return [(item, self.required_space(item, piece_size, source_path(self.root, item.name))) for item in items]

    def pack_files(self, costs, free):
        remaining_space = free - self.reserve
        remaining_limit = self.limit
        chosen = []
        # 优先选择还需占用空间最少的文件，尤其是已经写入部分数据的文件。
        for item, cost in sorted(costs, key=lambda entry: (entry[1], entry[0].size, entry[0].index)):
            if item.size <= remaining_limit and cost <= remaining_space:
                chosen.append(item)
                remaining_space -= cost
                remaining_limit -= item.size
        return chosen

    def shrink_or_wait(self, state, costs, free):
        chosen = {item.index for item in self.pack_files(costs, free)}
        if not chosen:
            return self.wait_for_space(free, costs)
        previous_count = len(state.current)
        state.current = [item for item in state.current if item.index in chosen]
        state.phase = "selecting"
        self.save(state)
        return f"{self.disk_space_status(free)}。本批由 {previous_count} 个文件缩至 {len(chosen)} 个，将重新校验分片。"

    def begin_organizing(self, state, completed):
        # qBittorrent 可能先报告下载完成，再去掉未完成文件的后缀。
        for item in completed:
            path = source_path(self.root, item.name)
            identity = file_identity(path)
            if not identity or identity[2] != item.size:
                return f"等待 qBittorrent 将完整文件写入 {path}。"
        state.phase = "organizing"
        state.organize_indexes = [item.index for item in completed]
        self.save(state)
        return self.organize_next(state)

    @staticmethod
    def pending_organize(state):
        indexes = set(state.organize_indexes) if state.organize_indexes is not None else None
        return [
            item for item in state.current
            if (indexes is None or item.index in indexes)
            and state.done.get(str(item.index)) != item.name
        ]

    def organize_next(self, state):
        current = self.pending_organize(state)[0]
        source = source_path(self.root, current.name)
        if not current.digest:
            identity = file_identity(source)
            if not identity or identity[2] != current.size:
                raise BatchError(f"待整理源文件已丢失或大小不符：{source}")
            current.digest = digest_file(source, identity)
            current.identity = identity
            self.save(state)
        return self.finish(state, current, source)

    def finish(self, state, current, source):
        target = self.destination(source, current.previous_history)
        if target is None:
            if file_identity(source) != current.identity:
                raise BatchError(f"下载源文件发生变化或已丢失，等待核对整理结果：{source}")
            now = time()
            if now < current.organize_retry_at:
                return current.organize_status
            current.organize_retry_at = now + 60
            current.organize_status = f"等待 MoviePilot 确认整理结果：{source.name}"
            self.save(state)
            success, message = self.organize(source, current.identity)
            target = self.destination(source, current.previous_history)
            if target is None:
                if not success or message:
                    current.organize_status = f"自动整理尚未完成，已保留源文件 {source.name}。{message or ''}"
                    self.save(state)
                return current.organize_status

        target_info = file_identity(target)
        if not target_info or target_info[2] != current.size:
            raise BatchError(f"整理目标不存在或大小不符：{target}")
        source_info = file_identity(source)
        # 硬链接会改变 inode 的 ctime。仍需校验目标字节和删除前的文件身份。
        linked = source_info[:2] == target_info[:2] and source_info[:4] == current.identity[:4]
        if source_info and source_info != current.identity and not linked:
            raise BatchError(f"下载源文件在等待整理时发生变化，已保留：{source}")
        if digest_file(target, target_info) != current.digest:
            raise BatchError(f"整理后的内容与下载文件不一致，已暂停：{target}")
        if source_info:
            if file_identity(source) != source_info or file_identity(target) != target_info:
                raise BatchError("整理目标或下载源文件发生变化，暂缓删除。")
            source.unlink()
        state.done[str(current.index)] = current.name
        if not self.pending_organize(state):
            state.current = []
            state.phase = "selecting"
            state.organize_indexes = None
        self.save(state)
        return f"已确认整理完成并清理下载源文件：{current.name}。"

    def required_space(self, item, piece_size, path):
        allocated = 0
        for candidate in (path, path.with_name(path.name + ".!qB")):
            if file_identity(candidate):
                info = candidate.stat()
                if info.st_dev != self.root.stat().st_dev:
                    raise BatchError(f"下载文件与专用下载目录在不同文件系统：{candidate}")
                allocated = max(allocated, getattr(info, "st_blocks", 0) * 512)
        # BT 分片可能横跨文件边界，给未选文件的部分分片预留空间。
        return max(0, item.size - allocated) + 2 * piece_size

    def wait_for_space(self, free, costs):
        eligible = [(item, cost) for item, cost in costs if item.size <= self.limit]
        if not eligible:
            smallest = min((item for item, _ in costs), key=lambda item: (item.size, item.index))
            return (f"最小文件 {smallest.name} 大小为 {format_space(smallest.size)}，"
                    f"超过每批上限 {format_space(self.limit)}。")
        item, cost = min(eligible, key=lambda entry: (entry[1], entry[0].index))
        shortage = max(0, self.reserve + cost - free)
        return (f"{self.disk_space_status(free)}。下一个可续传文件 {item.name} 预计还需 {format_space(cost)}，"
                f"计入下限后实际还差约 {format_space(shortage)}。等待释放足够空间。")

    def disk_space_status(self, free):
        return f"下载盘可用 {format_space(free)}，配置下限 {format_space(self.reserve)}"

    def set_priorities(self, files, selected):
        # 种子保持暂停，等下载器确认已选中本批，再提交取消选择。
        wanted = [item.index for item in files if item.index in selected and item.priority == 0]
        if wanted:
            if not self.qb.set_files(torrent_hash=self.hash, file_ids=wanted, priority=1):
                raise BatchError("qBittorrent 未确认选中文件。")
            return
        unwanted = [item.index for item in files if item.index not in selected and item.priority > 0]
        if unwanted and not self.qb.set_files(torrent_hash=self.hash, file_ids=unwanted, priority=0):
            raise BatchError("qBittorrent 未确认取消其他文件。")

    def pause(self, message):
        if not self.qb.stop_torrents(ids=self.hash):
            raise BatchError("qBittorrent 未确认暂停请求。")
        return message

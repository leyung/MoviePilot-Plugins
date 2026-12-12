"""本地目录遍历、预检结果与报告。"""

import csv
import io
import os
import stat
from dataclasses import dataclass, field
from pathlib import Path


LABELS = {
    "passed": "预览通过",
    "recognition": "识别失败",
    "episode": "季集待确认",
    "target": "目标路径异常",
    "conflict": "批内目标冲突",
    "access": "读取异常",
    "service": "预检异常",
    "skipped": "已跳过",
}
ISSUES = frozenset(LABELS) - {"passed", "skipped"}
LIMIT = 20_000


@dataclass
class Row:
    path: str
    status: str
    reason: str = ""
    title: str = ""
    episode: str = ""
    target: str = ""
    action: str = ""
    words: list[str] = field(default_factory=list)
    target_conflict: bool = False
    is_file: bool = True

    @property
    def display_status(self):
        return "conflict" if self.target_conflict else self.status


def absolute_directory(value: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("请输入 MoviePilot 可访问的绝对目录路径。")
    # 不沿路径中的目录符号链接进入其它目录。Docker 挂载目录仍可直接访问。
    for part in (*reversed(path.parents), path):
        if part.is_symlink():
            raise ValueError("请选择实际目录路径，预检不会跟随符号链接。")
    if not path.is_dir():
        raise ValueError("目录不存在或无法访问，请检查路径和容器挂载。")
    return path


def checked_file(root: Path, relative: str) -> tuple[Path, os.stat_result]:
    path = root / relative
    if not relative or Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("源文件不在扫描目录内。")
    for directory in path.parents:
        if directory == root:
            break
        if not stat.S_ISDIR(directory.lstat().st_mode):
            raise OSError("文件的父目录已变更或不可访问。")
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        raise OSError("源路径不是普通文件，或该路径已变更。")
    return path, info


def walk_entries(root: Path, stopped):
    """返回相对于根目录的候选，目录读取错误也进入报告。"""
    stack = [root]
    while stack and not stopped():
        directory = stack.pop()
        try:
            if not stat.S_ISDIR(directory.lstat().st_mode):
                raise OSError("目录已变更。")
            with os.scandir(directory) as entries:
                for entry in entries:
                    if stopped():
                        return
                    path = Path(entry.path)
                    relative = path.relative_to(root).as_posix()
                    try:
                        if entry.is_symlink():
                            yield Row(relative, "skipped", "符号链接")
                        elif entry.is_dir(follow_symlinks=False):
                            if entry.name.startswith(".") or entry.name in {"@Recycle", "#recycle", "@eaDir"}:
                                yield Row(relative, "skipped", "隐藏目录或系统目录", is_file=False)
                            else:
                                stack.append(path)
                                # 目录也计入扫描上限，空目录树同样可取消。
                                yield None
                        elif entry.is_file(follow_symlinks=False):
                            yield relative
                        else:
                            yield Row(relative, "skipped", "非常规文件")
                    except OSError:
                        yield Row(relative, "access", "无法读取目录项。", is_file=False)
        except OSError:
            yield Row(directory.relative_to(root).as_posix(), "access", "无法读取目录，请检查权限或挂载。", is_file=False)


def write_csv(rows: list[Row]) -> str:
    def safe(value):
        value = str(value or "")
        # 防止来自文件名、服务消息的内容在电子表格中被当作公式执行。
        if value.lstrip().startswith(("=", "+", "-", "@")) or value.startswith(("\t", "\r", "\n")):
            return "'" + value
        return value

    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["相对路径", "结果", "原因", "识别结果", "季集", "预计目标路径", "建议", "识别词"])
    for row in rows:
        writer.writerow(map(safe, (
            row.path, LABELS[row.display_status],
            "多个文件预计落到同一路径" if row.target_conflict else row.reason,
            row.title, row.episode, row.target, row.action, " · ".join(row.words),
        )))
    return "\ufeff" + stream.getvalue()

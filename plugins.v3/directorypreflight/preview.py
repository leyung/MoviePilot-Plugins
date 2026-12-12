"""适配 MoviePilot 3.3 的同步手动整理预览。"""

from pathlib import Path
from stat import S_ISDIR

from app.application.directory import DirectoryHelper
from app.chain.media import MediaChain
from app.chain.transfer import TransferChain
from app.schemas import FileItem
from app.sdk.config import settings
from app.sdk.media import MetaInfoPath

from .scan import Row, checked_file


class _PreviewChain(TransferChain):
    CONFIG_WATCH = set()

    def _TransferChain__init(self) -> bool:
        return False

    def _execute_transfer(self, *args, **kwargs):
        if kwargs.get("preview") is not True:
            raise RuntimeError("目录整理预检仅允许调用预览模式。")
        return super()._execute_transfer(*args, **kwargs)

    def _TransferChain__execute_legacy_transfer_providers(self, *args, **kwargs):
        # 第三方旧整理 provider 的预览契约无法由插件保证，使用宿主的原生计划。
        return None

    def _can_cleanup_transfer(self, task):
        return False


def local_directories():
    return DirectoryHelper.get_dirs()


def library_choices(directories):
    choices = {}
    for directory in directories:
        target = directory.library_path
        if target and (directory.library_storage or "local") == "local":
            choices.setdefault(target, f"{directory.name} · {target}" if directory.name else target)
    return [{"value": path, "label": title} for path, title in choices.items()]


def media_extensions() -> frozenset[str]:
    return frozenset("." + value.lower().lstrip(".") for value in settings.RMT_MEDIAEXT)


def classify(relative: str, item: dict, message: str) -> Row:
    reason = str(item.get("message") or message or "")
    title = str(item.get("title") or "")
    target = str(item.get("target") or "")
    stage = item.get("failure_stage")
    episode = "".join(f"{prefix}{number:02d}" for prefix, number in (
        ("S", item.get("season")), ("E", item.get("episode")),
    ) if isinstance(number, int))
    if episode and isinstance(item.get("episode_end"), int) and item["episode_end"] != item.get("episode"):
        episode += f"–E{item['episode_end']:02d}"
    if item.get("overwrite_skipped") or any(word in reason for word in ("命中排除", "命中过滤", "样片", "已成功整理", "排除词", "没有找到可整理的媒体文件")):
        status = "skipped"
    elif item.get("success") and target:
        status = "passed"
    elif stage == "source_access" or any(word in reason for word in ("源文件不存在", "无法访问源文件")):
        status = "access"
    elif any(word in reason.lower() for word in ("超时", "timeout", "连接失败", "服务不可用", "429")):
        status = "service"
    elif any(word in reason for word in ("季集", "集数", "季号", "集号", "季数", "剧集信息")):
        status = "episode"
    elif stage in ("planning", "destination_access", "overwrite") or any(
        word in reason for word in ("目标", "重命名", "媒体库", "整理目录", "分类目录")
    ):
        status = "target"
    elif stage == "recognition" or any(word in reason for word in ("未识别", "无法识别", "识别失败")):
        status = "recognition"
    else:
        status = "service"
    return Row(relative, status, reason, title, episode, target, str(item.get("recovery_action") or ""),
               [str(word) for word in item.get("apply_words") or []])


def preview_file(root: Path, relative: str, target: str, extensions: frozenset[str]) -> Row:
    row, _ = _preview(root, relative, target, extensions)
    return row


def preview_with_words(root: Path, relative: str, target: str, words: list[str]) -> tuple[Row, dict]:
    return _preview(root, relative, target, media_extensions(), words)


def _preview(
    root: Path, relative: str, target: str, extensions: frozenset[str], words: list[str] | None = None,
) -> tuple[Row, dict]:
    path = Path(relative)
    if path.name.startswith(".") or path.suffix.lower() not in extensions:
        return Row(relative, "skipped", "非影视文件或隐藏文件"), {}
    try:
        if not S_ISDIR(root.lstat().st_mode):
            raise OSError("源目录已变更。")
        path, info = checked_file(root, relative)
    except (OSError, ValueError):
        return Row(relative, "access", "源文件已移除、类型已变更或无法读取。"), {}
    item = FileItem(
        storage="local", path=path.as_posix(), type="file", name=path.name,
        basename=path.stem, extension=path.suffix[1:], size=info.st_size,
        modify_time=info.st_mtime, modify_time_ns=info.st_mtime_ns, change_time_ns=info.st_ctime_ns,
    )
    options = dict(
        fileitem=item, target_path=Path(target) if target else None,
        target_storage="local" if target else None, preview=True, background=False,
        scrape=False, sync_extra_files=False, reorganize=False,
    )
    parsed = {}
    media = None
    if words is None:
        _, result = _PreviewChain().manual_transfer(**options, skip_success=False)
    else:
        # 像名称识别测试一样按本次解析结果识别，防止下载历史中的媒体身份掩盖测试结果。
        meta = MetaInfoPath(path, custom_words=words, force_video=True)
        applied = list(meta.apply_words or [])
        parsed = {
            "name": meta.name,
            "year": meta.year,
            "season": meta.begin_season,
            "episode": meta.begin_episode,
            "episode_end": meta.end_episode,
            "words": applied,
        }
        media = MediaChain().recognize_by_meta(meta)
        if not media:
            return Row(relative, "recognition", "未识别到媒体信息", words=applied), parsed
        _, result = _PreviewChain().do_transfer(**options, meta=meta, mediainfo=media, manual=True)
    found = {}
    message = result
    if isinstance(result, dict):
        found = next((row for row in result.get("items", []) if row.get("source") == item.path), {})
        message = result.get("message")
    row = classify(relative, found, str(message or "宿主未返回该文件的预览结果。"))
    if media and not row.title:
        row.title = media.title_year or ""
    return row, parsed

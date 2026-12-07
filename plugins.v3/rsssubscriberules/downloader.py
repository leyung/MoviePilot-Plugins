"""从已配置的下载器读取带错误标志的任务快照。"""

from collections.abc import Mapping

from app.schemas.transfer import DownloaderTorrent
from app.sdk.services import DownloaderHelper


class SnapshotUnavailable(RuntimeError):
    """任务列表未能确认，当前轮次稍后重试。"""


def _torrent(name: str, provider: str, raw) -> DownloaderTorrent:
    if provider == "transmission":
        torrent_hash = raw.hashString
        title = raw.name
        tags = ",".join(getattr(raw, "labels", None) or [])
        size = getattr(raw, "total_size", None) or getattr(raw, "totalSize", None)
        selected = getattr(raw, "size_when_done", None)
        if selected is None:
            selected = getattr(raw, "sizeWhenDone", None)
    elif isinstance(raw, Mapping):
        torrent_hash = raw.get("hash")
        title = raw.get("name")
        tags = raw.get("tags")
        size = raw.get("total_size")
        selected = raw.get("size") if provider == "qbittorrent" else None
    else:
        raise ValueError("任务格式无效")
    if not torrent_hash:
        raise ValueError("任务缺少哈希")
    return DownloaderTorrent(
        downloader=name, hash=torrent_hash, title=title, tags=tags, size=size, selected_size=selected,
    )


def read_tasks(downloader: str | None) -> list[DownloaderTorrent]:
    helper = DownloaderHelper()
    try:
        names = [downloader] if downloader else list(helper.get_configs())
        services = helper.get_services(name_filters=names)
    except Exception:
        raise SnapshotUnavailable("无法读取 MoviePilot 下载器配置") from None
    if not names:
        raise SnapshotUnavailable("没有可查询的下载器")
    tasks = []
    for name in names:
        try:
            service = services.get(name)
            if not service or service.type not in {"qbittorrent", "transmission", "rtorrent"}:
                raise ValueError("下载器未连接")
            rows, failed = service.instance.get_torrents()
            if failed is not False or not isinstance(rows, (list, tuple)):
                raise ValueError("任务查询结果不可用")
            tasks.extend(_torrent(name, service.type, raw) for raw in rows)
        except Exception:
            raise SnapshotUnavailable(f"无法确认下载器「{name}」的任务列表") from None
    return tasks

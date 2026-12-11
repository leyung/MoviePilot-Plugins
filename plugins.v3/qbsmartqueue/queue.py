"""qBittorrent 种子排序与本地磁盘预算。"""

from dataclasses import dataclass
from math import isfinite
from os.path import normpath
from pathlib import Path
from shutil import disk_usage

GIB = 1024 ** 3
ACTIVE_STATES = frozenset({
    "downloading", "stalledDL", "metaDL", "checkingDL", "forcedDL",
    "allocating", "queuedDL", "forcedMetaDL",
})
PAUSED_STATES = frozenset({"pausedDL", "stoppedDL"})
FORCED_STATES = frozenset({"forcedDL", "forcedMetaDL"})
DEFAULTS = {
    "enabled": False,
    "notify": True,
    "onlyonce": False,
    "downloaders": [],
    "cron": "*/2 * * * *",
    "max_capacity_gb": 35,
    "max_active_downloads": 0,
    "weight_wait": 5,
    "weight_size": 3,
    "weight_seeders": 3,
    "weight_progress": 2,
    "mponly": True,
    "exclude_tags": [],
    "enable_low_speed_tolerance": True,
    "low_speed_threshold_kib": 100,
    "low_speed_stalled_only": False,
    "download_paths": [],
    "min_free_gb": 5,
    "enable_dead_seed_detection": False,
    "dead_seed_confirmed_hours": 24,
    "dead_seed_action": "notify",
    "dead_seed_tag": "死种",
}
WEIGHT_KEYS = ("weight_wait", "weight_size", "weight_seeders", "weight_progress")


def normalize_config(saved: dict) -> dict:
    """兼容 V2 的配置键及表单提交的数字字符串。"""
    config = {}
    for key, default in DEFAULTS.items():
        value = saved.get(key, default)
        if isinstance(default, bool):
            config[key] = (
                value is True or str(value).strip().lower() in {"1", "true", "on"}
            )
        elif isinstance(default, int):
            try:
                number = float(value)
            except (TypeError, ValueError, OverflowError):
                number = default
            number = number if isfinite(number) and 0 <= number <= 2**31 else default
            if key in WEIGHT_KEYS:
                number = min(number, 10)
            if key in {"max_capacity_gb", "dead_seed_confirmed_hours"} and not number:
                number = default
            config[key] = int(number) if key == "max_active_downloads" else number
        elif isinstance(default, list):
            values = [value] if isinstance(value, str) else value
            if not isinstance(values, (list, tuple)):
                values = []
            items = [item for item in values if isinstance(item, str)]
            if key == "exclude_tags":
                items = [tag for item in items for tag in item.split(",")]
            config[key] = list(dict.fromkeys(item.strip() for item in items if item.strip()))
        else:
            if key == "dead_seed_tag" and value is None:
                value = ""
            config[key] = value.strip() if isinstance(value, str) else default
    config["cron"] = config["cron"] or DEFAULTS["cron"]
    if config["dead_seed_action"] not in {"notify", "pause"}:
        config["dead_seed_action"] = DEFAULTS["dead_seed_action"]
    return config


@dataclass(frozen=True)
class Torrent:
    hash: str
    name: str
    state: str
    path: str
    left: int
    size: int
    added: int
    seeders: int
    speed: int
    tags: frozenset[str]

    @classmethod
    def from_qb(cls, data):
        return cls(
            hash=data["hash"],
            name=data.get("name") or data["hash"],
            state=data.get("state") or "",
            path=data.get("save_path") or "",
            left=max(0, data.get("amount_left") or 0),
            size=max(0, data.get("total_size") or 0),
            added=data.get("added_on") or 0,
            seeders=data.get("num_complete", -1),
            speed=max(0, data.get("dlspeed") or 0),
            tags=frozenset(tag.strip() for tag in (data.get("tags") or "").split(",")),
        )

    @property
    def complete(self) -> bool:
        return self.size > 0 and self.left == 0

    @property
    def looks_dead(self) -> bool:
        return self.state == "stalledDL" and self.seeders == 0 and self.speed == 0


def rank(torrents: list[Torrent], weights: tuple[float, ...]) -> list[Torrent]:
    """对每个维度做最小最大归一化，以添加时间打破同分。"""
    if not torrents:
        return []
    values = {
        t.hash: (-t.added, -t.size, max(0, t.seeders or 0),
                 max(0.0, 1 - t.left / t.size) if t.size else 0.0)
        for t in torrents
    }
    ranges = [(min(column), max(column)) for column in zip(*values.values())]

    def order(torrent):
        score = sum(
            weight * (value - low) / (high - low)
            for value, (low, high), weight in zip(values[torrent.hash], ranges, weights)
            if high > low
        )
        return -score, torrent.added, torrent.hash

    return sorted(torrents, key=order)


def is_low_speed(torrent: Torrent, config: dict) -> bool:
    threshold = config["low_speed_threshold_kib"] * 1024
    return (
        config["enable_low_speed_tolerance"]
        and threshold > 0
        and torrent.speed <= threshold
        and (not config["low_speed_stalled_only"] or torrent.state == "stalledDL")
    )


class DiskBudget:
    """匹配最具体的监控目录，按设备共享可用空间。"""

    def __init__(self, paths: list[str], minimum: int):
        self.minimum = minimum
        self.roots: dict[Path, int | None] = {}
        self.free: dict[int, int] = {}
        self.reserved: dict[int, int] = {}
        self.unavailable: list[str] = []
        self._matches: dict[str, Path | None] = {}
        for value in paths:
            path = Path(normpath(value))
            if not path.is_absolute():
                self.unavailable.append(value)
                continue
            try:
                device = path.stat().st_dev
                if not path.is_dir():
                    raise NotADirectoryError(value)
                available = disk_usage(path).free
            except OSError:
                self.roots[path] = None
                self.unavailable.append(value)
                continue
            self.roots[path] = device
            self.free[device] = min(available, self.free.get(device, available))

    def _match(self, save_path: str) -> Path | None:
        if save_path not in self._matches:
            path = Path(normpath(save_path))
            self._matches[save_path] = max(
                (root for root in self.roots if path.is_relative_to(root)),
                key=lambda root: len(root.parts),
                default=None,
            )
        return self._matches[save_path]

    def is_low(self, torrent: Torrent) -> bool:
        root = self._match(torrent.path)
        if root is None:
            return False
        device = self.roots[root]
        return device is not None and self.free[device] < self.minimum

    def can_start(self, torrent: Torrent) -> bool:
        root = self._match(torrent.path)
        if root is None or torrent.complete:
            return True
        device = self.roots[root]
        return device is not None and (
            self.free[device] - self.reserved.get(device, 0) - torrent.left >= self.minimum
        )

    def reserve(self, torrent: Torrent) -> None:
        device = self.roots.get(self._match(torrent.path))
        if device is not None:
            self.reserved[device] = self.reserved.get(device, 0) + torrent.left


def choose_stops(
    active: list[Torrent], waiting: list[Torrent], disks: DiskBudget, config: dict
) -> dict[str, list[Torrent]]:
    """先处理低空间磁盘，再按体积、数量和低速宽容规则暂停过量任务。"""
    disk_stops = [
        torrent for torrent in active
        if torrent.state not in FORCED_STATES and disks.is_low(torrent)
    ]
    disk_hashes = {t.hash for t in disk_stops}
    remaining = [t for t in active if t.hash not in disk_hashes]
    capacity = int(config["max_capacity_gb"] * GIB)
    limit = config["max_active_downloads"]
    left = sum(t.left for t in remaining)
    active_count = sum(not t.complete for t in remaining)
    candidates = sorted(
        (t for t in remaining if t.state not in FORCED_STATES and not t.complete),
        key=lambda t: (is_low_speed(t, config), -t.added, t.hash),
    )
    volume_stops, count_stops = [], []
    for torrent in candidates:
        over_count = limit > 0 and active_count > limit
        if left <= capacity and not over_count:
            break
        if not torrent.left and not over_count:
            continue
        # 防死锁放行的单个大任务已在运行时，避免每轮重复暂停并恢复。
        if (
            not over_count
            and len(remaining) - len(volume_stops) - len(count_stops) == 1
            and torrent.left > capacity
            and disks.can_start(torrent)
            and not any(0 < t.left <= capacity and disks.can_start(t) for t in waiting)
        ):
            break
        if left > capacity and torrent.left:
            volume_stops.append(torrent)
        else:
            count_stops.append(torrent)
        left -= torrent.left
        active_count -= 1
    return {
        "磁盘空间不足，暂停": disk_stops,
        "超出并发体积，暂停": volume_stops,
        "超出并发下载任务数，暂停": count_stops,
    }


def choose_starts(
    active: list[Torrent], waiting: list[Torrent], disks: DiskBudget, config: dict
) -> tuple[list[Torrent], list[Torrent], Torrent | None]:
    """按评分填充容量和下载名额，必要时放行单个大任务。"""
    capacity = int(config["max_capacity_gb"] * GIB)
    limit = config["max_active_downloads"]
    left = sum(t.left for t in active)
    active_count = sum(not t.complete for t in active)
    ranked = rank(waiting, tuple(config[key] for key in WEIGHT_KEYS))
    starts, disk_skips = [], []
    for torrent in ranked:
        if not torrent.complete and limit > 0 and active_count >= limit:
            continue
        if not disks.can_start(torrent):
            disk_skips.append(torrent)
        elif torrent.complete or left + torrent.left <= capacity:
            starts.append(torrent)
            left += torrent.left
            active_count += not torrent.complete
            disks.reserve(torrent)
    if not active and not any(not t.complete for t in starts):
        blocked = {t.hash for t in disk_skips}
        oversized = next((t for t in ranked if t.left > capacity and t.hash not in blocked), None)
        if oversized:
            disks.reserve(oversized)
            starts.append(oversized)
            return starts, disk_skips, oversized
    return starts, disk_skips, None

"""逐源刷新周期、同主机错峰与首次读取基线。"""

from datetime import datetime, timedelta

from .feeds import item_key

HOST_GAP = 60
MAX_FAILURE_DELAY = 3600


class FeedSchedule:
    def __init__(self, saved: dict, feeds, cron, source_keys=()):
        self.cron = cron
        saved_feeds = saved.get("feeds", {})
        saved_hosts = saved.get("hosts", {})
        keys = set(source_keys) | {feed.key for feed in feeds}
        self.feeds = {key: dict(saved_feeds.get(key) or {}) for key in keys}
        self.hosts = {feed.host: saved_hosts.get(feed.host, 0) for feed in feeds}
        self.host_counts = {}
        for feed in feeds:
            self.host_counts[feed.host] = self.host_counts.get(feed.host, 0) + 1

    def next_at(self, feed, now: float) -> float | None:
        state = self.feeds[feed.key]
        last = state.get("last")
        if feed.interval is not None:
            planned = state.get("finished", last) + feed.interval * 60 if last is not None else 0
        elif self.cron:
            current = datetime.fromtimestamp(now, tz=self.cron.timezone).replace(second=0, microsecond=0)
            if last is not None:
                last_minute = datetime.fromtimestamp(last, tz=self.cron.timezone).replace(second=0, microsecond=0)
                current = last_minute + timedelta(minutes=1)
            next_fire = self.cron.get_next_fire_time(None, current)
            if next_fire is None and not state.get("retry"):
                return None
            planned = next_fire.timestamp() if next_fire else 0
            if state.get("retry"):
                planned = state["retry"]
        else:
            return None
        host_at = self.hosts[feed.host] + HOST_GAP if self.host_counts[feed.host] > 1 else 0
        return max(planned, host_at, state.get("retry", 0))

    def started(self, feed, now: float) -> None:
        state = self.feeds[feed.key]
        state.update(last=now, finished=now)
        self.hosts[feed.host] = now

    def failed(self, feed, now: float, reason: str) -> None:
        state = self.feeds[feed.key]
        count = min(state.get("failures", 0) + 1, 7)
        state.update(finished=now, failures=count, status=reason,
                     retry=now + min(60 * 2**(count - 1), MAX_FAILURE_DELAY))

    def items(self, feed, entries: list, now: float) -> list:
        state = self.feeds[feed.key]
        state["finished"] = now
        if not feed.new_only:
            state.pop("baseline", None)
            return entries
        if "baseline" not in state:
            state["baseline"] = sorted({item_key(entry) for entry in entries})
            return []
        baseline = set(state["baseline"])
        return [entry for entry in entries if item_key(entry) not in baseline]

    def succeeded(self, feed, status: str) -> None:
        self.feeds[feed.key].update(retry=0, failures=0, status=status)

    def snapshot(self) -> dict:
        return {"feeds": self.feeds, "hosts": self.hosts}

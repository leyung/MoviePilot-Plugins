"""RSS 配置迁移与运行时、预览共用的过滤规则。"""

from dataclasses import dataclass
from hashlib import sha256
from math import isfinite
import re
from urllib.parse import SplitResult, urlsplit

import regex

GIB = 1024**3
FEED_PREVIEW_LIMIT = 100
RULE_DEFAULTS = {"include": "", "exclude": "", "size": "", "exclude_title_only": False}
FEED_DEFAULTS = {
    "name": "", "url": "", "enabled": True, "interval": "", "initial": "all",
    "template": "", **RULE_DEFAULTS,
}


def torrent_size(value) -> float | None:
    try:
        amount = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return amount if not isinstance(value, bool) and isfinite(amount) and amount > 0 else None


def _size_range(value: str) -> tuple[float, float] | None:
    if not value:
        return None
    parts = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?", value)
    if not parts:
        raise ValueError("体积填写最小值或最小值-最大值")
    minimum = float(parts[1]) * GIB
    maximum = float(parts[2]) * GIB if parts[2] else float("inf")
    if not isfinite(minimum) or (parts[2] and not isfinite(maximum)) or minimum > maximum:
        raise ValueError("体积范围无效")
    return minimum, maximum


@dataclass(frozen=True)
class Rule:
    include: regex.Pattern | None
    exclude: regex.Pattern | None
    size: tuple[float, float] | None
    exclude_title_only: bool

    @classmethod
    def compile(cls, values: dict):
        return cls(
            regex.compile(values["include"], regex.IGNORECASE | regex.VERSION0) if values.get("include") else None,
            regex.compile(values["exclude"], regex.IGNORECASE | regex.VERSION0) if values.get("exclude") else None,
            _size_range(str(values.get("size") or "").strip()),
            bool(values.get("exclude_title_only")),
        )

    def reject(self, title: str, description: str, size) -> str | None:
        if not title.strip():
            return "缺少发行标题"
        release = title[:2048]
        text = f"{release} {(description or '')[:8192]}"
        try:
            if self.include and not self.include.search(text, timeout=0.05):
                return "未命中包含正则"
            target = release if self.exclude_title_only else text
            if self.exclude and self.exclude.search(target, timeout=0.05):
                return "命中排除正则"
        except TimeoutError:
            return "正则匹配超时"
        if self.size:
            amount = torrent_size(size)
            if amount is None:
                return "缺少有效的种子大小"
            if not self.size[0] <= amount <= self.size[1]:
                return "种子大小超出范围"
        return None


@dataclass(frozen=True)
class Feed:
    key: str
    label: str
    url: str
    host: str
    interval: int | None
    new_only: bool
    rule: Rule

    def matches(self, title: str, description: str, size) -> bool:
        return self.rule.reject(title, description, size) is None


def _digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


def item_key(entry: dict) -> str:
    value = entry.get("guid") or entry.get("enclosure") or entry.get("link") or entry.get("title") or ""
    return _digest(str(value))


def source_key(source: dict) -> str:
    return _digest(f"{source['id']}\n{str(source.get('url') or '').strip()}")


def migrate_feeds(config: dict) -> str:
    if "feeds" in config:
        return config["feeds"] or ""
    rules = [
        f"{key}={config[old_key]}"
        for key, old_key in (("include", "include"), ("exclude", "exclude"), ("size", "size_range"))
        if config.get(old_key)
    ]
    return "\n\n".join(
        "\n".join([address.strip(), *rules])
        for address in (config.get("address") or "").splitlines() if address.strip()
    )


def legacy_sources(value: str) -> list[dict]:
    blocks = []
    for number, raw in enumerate(value.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if not blocks or line.lower().startswith(("https://", "http://")):
            blocks.append((number, [line]))
        else:
            blocks[-1][1].append(line)

    sources = []
    for number, (url, *rules) in blocks:
        source = dict(FEED_DEFAULTS, id=f"legacy-{number}", url=url, legacy_line=number)
        seen = set()
        for rule in rules:
            key, equals, expression = rule.partition("=")
            key = key.strip().lower()
            if not equals or key not in {"include", "exclude", "size"} or key in seen:
                source["legacy_rules"] = "\n".join(rules)
                break
            seen.add(key)
            source[key] = expression.strip()
        sources.append(source)
    return sources


def _interval(value) -> int | None:
    value = str(value or "").strip()
    if not value:
        return None
    if not re.fullmatch(r"[0-9]{1,5}", value) or not 1 <= int(value) <= 10080:
        raise ValueError("刷新间隔须为 1 到 10080 分钟的整数")
    return int(value)


def parse_feed_url(url: str) -> SplitResult:
    try:
        parsed = urlsplit(url)
    except ValueError:
        raise ValueError("请输入有效的 HTTP 或 HTTPS RSS 地址") from None
    if parsed.scheme not in ("http", "https") or not parsed.hostname or any(c.isspace() for c in url):
        raise ValueError("请输入有效的 HTTP 或 HTTPS RSS 地址")
    try:
        port = parsed.port
    except ValueError:
        raise ValueError("RSS 端口无效") from None
    if port == 0:
        raise ValueError("RSS 端口无效")
    return parsed


def compile_feeds(sources: list[dict], templates: list[dict]) -> tuple[list[Feed], list[str]]:
    feeds, errors = [], []
    for index, source in enumerate(sources, start=1):
        url = str(source.get("url") or "").strip()
        label = source.get("name") or (
            f"第 {source['legacy_line']} 行 RSS" if source.get("legacy_line") else f"RSS {index}"
        )
        if source.get("enabled") is False:
            continue
        try:
            if source.get("legacy_rules"):
                raise ValueError("旧规则含重复或无法识别的字段，请在卡片中确认并重新保存规则")
            parsed = parse_feed_url(url)
            values = rule_values(source, templates)
            feeds.append(Feed(
                source_key(source), label, url, parsed.hostname.rstrip(".").casefold(), _interval(source.get("interval")),
                source.get("initial") == "new_only", Rule.compile(values),
            ))
        except (ValueError, regex.error) as error:
            errors.append(f"{label} 配置无效：{error}")
    return feeds, errors


def rule_values(source: dict, templates: list[dict]) -> dict:
    if not source.get("template"):
        return source
    for template in templates:
        if template.get("id") == source["template"]:
            return template
    raise ValueError("引用的规则模板已删除，请重新选择")


def normalize_rows(rows, defaults: dict) -> list[dict]:
    if not isinstance(rows, list):
        return []
    normalized = []
    used_ids = set()
    for index, row in enumerate(rows, start=1):
        if not isinstance(row, dict):
            continue
        item = {**defaults, **{key: row.get(key, value) for key, value in defaults.items()}}
        identity = str(row.get("id") or "").strip()
        if not identity or identity in used_ids:
            identity = f"import-{index}-{_digest(repr(item))[:12]}"
        used_ids.add(identity)
        item["id"] = identity
        for key in ("legacy_line", "legacy_rules"):
            if row.get(key):
                item[key] = row[key]
        normalized.append(item)
    return normalized

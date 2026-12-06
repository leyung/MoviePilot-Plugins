"""解析每个 RSS 地址附带的过滤规则。"""

from dataclasses import dataclass
from math import isfinite
import re
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Feed:
    line: int
    url: str
    include: re.Pattern | None
    exclude: re.Pattern | None
    size: tuple[float, float] | None

    def matches(self, title: str, description: str, size: int | None) -> bool:
        text = f"{title} {description or ''}"
        if self.include and not self.include.search(text):
            return False
        if self.exclude and self.exclude.search(text):
            return False
        return self.size is None or (size is not None and self.size[0] <= size <= self.size[1])


def _size_range(value: str) -> tuple[float, float] | None:
    if not value:
        return None
    parts = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:-\s*(\d+(?:\.\d+)?))?", value)
    if not parts:
        raise ValueError("size 请填写最小体积，或最小-最大体积")
    minimum = float(parts[1]) * 1024**3
    maximum = float(parts[2]) * 1024**3 if parts[2] else float("inf")
    if not isfinite(minimum) or parts[2] and not isfinite(maximum) or minimum > maximum:
        raise ValueError("size 体积范围无效")
    return minimum, maximum


def parse_feeds(value: str) -> tuple[list[Feed], list[str]]:
    """每个地址开启一组，地址下面可填写 include、exclude、size。"""
    blocks: list[tuple[int, list[str]]] = []
    for number, raw in enumerate(value.splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith(("https://", "http://")) or not blocks:
            blocks.append((number, [line]))
        else:
            blocks[-1][1].append(line)

    feeds, errors = [], []
    for number, (url, *rules) in blocks:
        try:
            parsed = urlsplit(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname or any(c.isspace() for c in url):
                raise ValueError("请输入有效的 HTTP 或 HTTPS RSS 地址")
            fields = {}
            for rule in rules:
                key, equals, expression = rule.partition("=")
                key = key.strip().lower()
                if not equals or key not in {"include", "exclude", "size"}:
                    raise ValueError("规则只支持 include=、exclude= 和 size=")
                if key in fields:
                    raise ValueError(f"重复设置 {key}")
                fields[key] = expression.strip()
            feeds.append(Feed(
                number, url,
                re.compile(fields["include"], re.IGNORECASE) if fields.get("include") else None,
                re.compile(fields["exclude"], re.IGNORECASE) if fields.get("exclude") else None,
                _size_range(fields.get("size", "")),
            ))
        except (ValueError, re.error) as error:
            errors.append(f"第 {number} 行 RSS 配置无效：{error}")
    return feeds, errors


def migrate_feeds(config: dict) -> str:
    """导入旧版配置时，把全局条件复制到每个原有 RSS 地址。"""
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

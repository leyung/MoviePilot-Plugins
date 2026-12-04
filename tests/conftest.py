"""测试使用 MoviePilot V3 自带的隔离环境。"""

from pathlib import Path

from app.testing.bootstrap import block_real_network, prepare_v3_backend  # noqa: F401


def pytest_configure(config):
    prepare_v3_backend(Path(__file__).resolve().parents[1])

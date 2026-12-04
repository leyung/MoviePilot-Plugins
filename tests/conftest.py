"""测试使用 MoviePilot V3 自带的隔离环境。"""

from dataclasses import fields
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from app.testing.bootstrap import prepare_v3_backend
from app.testing.network import block_real_network  # noqa: F401


def pytest_configure(config):
    prepare_v3_backend(Path(__file__).resolve().parents[1])


@pytest.fixture(autouse=True)
def isolated_chain_context():
    """用宿主运行上下文构造插件，替换测试不使用的外部依赖。"""
    from app.application.chain.context import (
        ChainRuntimeContext, configure_chain_runtime_context_provider,
    )

    context = ChainRuntimeContext(**{field.name: MagicMock() for field in fields(ChainRuntimeContext)})
    configure_chain_runtime_context_provider(lambda: context)
    try:
        yield
    finally:
        configure_chain_runtime_context_provider(None)

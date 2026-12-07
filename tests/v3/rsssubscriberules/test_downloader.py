from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.plugins.rsssubscriberules import downloader


@pytest.fixture
def helper(monkeypatch):
    service = Mock(type="qbittorrent")
    service.instance.get_torrents.return_value = ([], False)
    helper = Mock()
    helper.get_configs.return_value = {"one": {}, "two": {}}
    helper.get_services.return_value = {"one": service, "two": service}
    monkeypatch.setattr(downloader, "DownloaderHelper", lambda: helper)
    return helper


def test_empty_success_differs_from_failed_snapshot(helper):
    qb = helper.get_services.return_value["one"]
    assert downloader.read_tasks("one") == []
    qb.instance.get_torrents.return_value = ([], True)
    with pytest.raises(downloader.SnapshotUnavailable, match="one"):
        downloader.read_tasks("one")


def test_automatic_scope_rejects_partial_downloaders(helper):
    helper.get_services.return_value.pop("two")
    with pytest.raises(downloader.SnapshotUnavailable, match="two"):
        downloader.read_tasks(None)


@pytest.mark.parametrize(("provider", "raw"), [
    ("qbittorrent", {"hash": "123", "name": "release", "tags": "tag", "total_size": 8, "size": 3}),
    ("transmission", SimpleNamespace(hashString="123", name="release", labels=["tag"],
                                    total_size=8, size_when_done=3)),
    ("rtorrent", {"hash": "123", "name": "release", "tags": "tag", "total_size": 8}),
])
def test_normalizes_configured_downloaders(helper, provider, raw):
    service = helper.get_services.return_value["one"]
    service.type = provider
    service.instance.get_torrents.return_value = ([raw], False)
    task, = downloader.read_tasks("one")
    assert (task.downloader, task.hash, task.title, task.tags, task.size) == ("one", "123", "release", "tag", 8)
    assert task.selected_size == (None if provider == "rtorrent" else 3)

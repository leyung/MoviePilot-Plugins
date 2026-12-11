from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.plugins import qbsmartqueue as plugin
from app.plugins.qbsmartqueue import QbSmartQueue
from app.plugins.qbsmartqueue import queue
from app.schemas.types import EventType


def torrent(name, *, left=1, size=10, added=1, state="stoppedDL", **fields):
    return queue.Torrent.from_qb({
        "hash": name, "name": name, "amount_left": left * queue.GIB,
        "total_size": size * queue.GIB, "added_on": added, "state": state, **fields,
    })


def payload(name, state, size, *, tags="MOVIEPILOT", path="", added=1):
    return {
        "hash": name, "name": name, "amount_left": size * queue.GIB,
        "total_size": size * queue.GIB, "state": state, "tags": tags,
        "save_path": path, "added_on": added,
    }


def test_zero_weights_and_older_tasks():
    config = queue.normalize_config({"weight_wait": 0, "low_speed_threshold_kib": "0"})
    assert config["weight_wait"] == config["low_speed_threshold_kib"] == 0
    old = torrent("old", added=1, size=20)
    small = torrent("small", added=2, size=1)
    assert queue.rank([small, old], (0, 0, 0, 0)) == [old, small]
    assert queue.rank([old, small], (0, 1, 0, 0)) == [small, old]


def test_overflow_keeps_forced_and_prefers_low_speed():
    config = queue.normalize_config({"max_capacity_gb": 10})
    forced = torrent("forced", left=5, added=4, state="forcedDL")
    slow = torrent("slow", left=5, added=3, state="stalledDL")
    fast = torrent("fast", left=5, added=2, state="downloading", dlspeed=200_000)
    actions = queue.choose_stops([forced, slow, fast], [], queue.DiskBudget([], 0), config)
    assert actions["超出并发体积，暂停"] == [fast]


@pytest.mark.parametrize("saved_limit, expected_stops", [(None, ["larger"]), ("1", ["larger", "metadata"])])
def test_download_limit_counts_queued_metadata_and_forced_tasks(saved_limit, expected_stops):
    config = queue.normalize_config({"max_capacity_gb": 10, "max_active_downloads": saved_limit})
    forced = torrent("forced", left=5, state="forcedDL")
    larger = torrent("larger", left=6, added=3, state="queuedDL")
    metadata = torrent("metadata", left=0, size=0, added=2, state="metaDL")
    done = torrent("done", left=0, state="checkingDL")

    actions = queue.choose_stops([forced, larger, metadata, done], [], queue.DiskBudget([], 0), config)

    assert [task.hash for batch in actions.values() for task in batch] == expected_stops


@pytest.mark.parametrize("limit, expected_starts", [(0, ["first", "second", "done"]), (2, ["first", "done"])])
def test_start_batch_counts_each_download_but_allows_seeding(limit, expected_starts):
    config = queue.normalize_config({"max_active_downloads": limit, **dict.fromkeys(queue.WEIGHT_KEYS, 0)})
    queued = torrent("queued", state="queuedDL")
    first = torrent("first", added=1)
    second = torrent("second", added=2)
    done = torrent("done", left=0, added=3)

    starts, skipped, oversized = queue.choose_starts([queued], [first, second, done], queue.DiskBudget([], 0), config)

    assert [task.hash for task in starts] == expected_starts
    assert skipped == []
    assert oversized is None


def test_disk_budget_accounts_for_multiple_roots(tmp_path, monkeypatch):
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    monkeypatch.setattr(queue, "disk_usage", lambda _: SimpleNamespace(free=10 * queue.GIB))
    disks = queue.DiskBudget([str(first), str(second)], 2 * queue.GIB)
    running = torrent("running", left=4, save_path=str(first), state="downloading")
    fit = torrent("fit", left=4, save_path=str(second))
    other = torrent("other", left=1, save_path=str(first / "sub"))
    disks.reserve(running)
    assert disks.can_start(fit)
    disks.reserve(fit)
    assert not disks.can_start(other)


def test_nested_disk_and_oversized_fallback(tmp_path, monkeypatch):
    missing = tmp_path / "missing"
    monkeypatch.setattr(queue, "disk_usage", lambda _: SimpleNamespace(free=100 * queue.GIB))
    disks = queue.DiskBudget([str(tmp_path), str(missing)], 5 * queue.GIB)
    config = queue.normalize_config({"max_capacity_gb": 5})
    blocked = torrent("blocked", left=10, save_path=str(missing / "sub"))
    allowed = torrent("allowed", left=10, save_path=str(tmp_path / "sibling"))
    done = torrent("done", left=0, save_path=str(missing))
    starts, skipped, oversized = queue.choose_starts([], [blocked, allowed, done], disks, config)
    assert starts == [done, allowed]
    assert skipped == [blocked]
    assert oversized == allowed


@pytest.fixture
def running_plugin(monkeypatch):
    instance = QbSmartQueue()
    monkeypatch.setattr(instance, "post_message", Mock())
    monkeypatch.setattr(instance, "get_data", Mock(return_value=None))
    monkeypatch.setattr(instance, "save_data", Mock())
    instance.init_plugin({"enabled": True, "downloaders": ["one"], "max_capacity_gb": 5})
    return instance


def test_failed_pause_never_triggers_resume(running_plugin, monkeypatch):
    items = [
        payload("kept", "downloading", 3),
        payload("new", "queuedDL", 4, added=2),
        payload("waiting", "stoppedDL", 2),
        payload("outside_scope", "stoppedDL", 1, tags="OTHER"),
    ]
    downloader = Mock()
    downloader.get_torrents.return_value = (items, False)
    downloader.stop_torrents.return_value = False
    services = Mock(return_value={"one": SimpleNamespace(
        instance=downloader, config=SimpleNamespace(path_mapping=[]),
    )})
    monkeypatch.setattr(plugin.DownloaderHelper, "get_services", services)
    monkeypatch.setattr(plugin.settings, "TORRENT_TAG", "MOVIEPILOT")
    assert "尚未执行调度" in running_plugin.get_page()[0]["props"]["text"]
    services.assert_not_called()
    running_plugin.manage_queue()
    downloader.stop_torrents.assert_called_once_with(ids=["new"])
    downloader.start_torrents.assert_not_called()
    row = running_plugin.get_page()[1]["content"][1]["content"][0]["content"]
    assert [cell["text"] for cell in row] == [
        "one", "暂停结果未确认", "2", "1", "7.00 GiB", "0", "0", "0",
    ]
    downloader.stop_torrents.reset_mock()
    downloader.stop_torrents.return_value = True
    updated = [dict(item, state="stoppedDL") if item["hash"] == "new" else item for item in items]
    downloader.get_torrents.side_effect = [(items, False), (updated, False)]
    running_plugin.manage_queue()
    downloader.start_torrents.assert_called_once_with(ids=["waiting"])
    row = running_plugin.get_page()[1]["content"][1]["content"][0]["content"]
    assert [cell["text"] for cell in row] == [
        "one", "已完成", "2", "1", "7.00 GiB", "1", "1", "0",
    ]


def test_confirmed_dead_seed_is_excluded_from_fallback(running_plugin, monkeypatch):
    running_plugin._config.update(enable_dead_seed_detection=True, dead_seed_action="pause")
    record = {"candidates": {"old": 1}, "confirmed": []}
    running_plugin.get_data.return_value = record
    downloader = Mock()
    raw = payload("old", "stalledDL", 8)
    raw["num_complete"] = 0
    downloader.get_torrents.side_effect = [
        ([raw], False), ([dict(raw, state="stoppedDL")], False),
    ]
    downloader.set_torrents_tag.return_value = True
    downloader.stop_torrents.return_value = True
    monkeypatch.setattr(running_plugin, "save_data", lambda key, value: record.update(value))
    monkeypatch.setattr(plugin.settings, "TORRENT_TAG", "MOVIEPILOT")
    monkeypatch.setattr(plugin.DownloaderHelper, "get_services", lambda *_, **__: {
        "one": SimpleNamespace(instance=downloader, config=SimpleNamespace(path_mapping=[])),
    })
    running_plugin.manage_queue()
    downloader.set_torrents_tag.assert_called_once_with(ids=["old"], tags=["死种"])
    downloader.stop_torrents.assert_called_once_with(ids=["old"])
    downloader.start_torrents.assert_not_called()
    assert record["confirmed"] == ["old"]


def test_excluded_tags_skip_actions_and_queue_capacity(running_plugin, monkeypatch):
    running_plugin.init_plugin({
        "enabled": True, "downloaders": ["one"], "max_capacity_gb": 5,
        "exclude_tags": [" 手动 ", "保留, 手动", ""], "max_active_downloads": 1,
        "enable_dead_seed_detection": True, "dead_seed_action": "pause",
    })
    ignored_active = payload("ignored_active", "stalledDL", 8, tags="MOVIEPILOT, 手动")
    ignored_active["num_complete"] = 0
    running_plugin.get_data.return_value = {"candidates": {"ignored_active": 1}, "confirmed": []}
    downloader = Mock()
    downloader.get_torrents.return_value = ([
        ignored_active,
        payload("ignored_stopped", "stoppedDL", 1, tags="MOVIEPILOT, 保留"),
        payload("eligible", "stoppedDL", 5, tags="MOVIEPILOT, 手动下载"),
    ], False)
    monkeypatch.setattr(plugin.settings, "TORRENT_TAG", "MOVIEPILOT")
    monkeypatch.setattr(plugin.DownloaderHelper, "get_services", lambda *_, **__: {
        "one": SimpleNamespace(instance=downloader, config=SimpleNamespace(path_mapping=[])),
    })

    assert running_plugin._config["exclude_tags"] == ["手动", "保留"]
    running_plugin.manage_queue()

    downloader.stop_torrents.assert_not_called()
    downloader.set_torrents_tag.assert_not_called()
    downloader.start_torrents.assert_called_once_with(ids=["eligible"])


def test_excluded_active_torrent_reserves_disk_without_being_paused(
    running_plugin, tmp_path, monkeypatch,
):
    path = str(tmp_path)
    running_plugin.init_plugin({
        "enabled": True, "downloaders": ["one"], "max_capacity_gb": 5,
        "exclude_tags": "手动", "mponly": False, "download_paths": [path],
        "min_free_gb": 5,
    })
    ignored = payload("ignored", "downloading", 6, tags="手动", path=path)
    waiting = payload("waiting", "stoppedDL", 1, path=path)
    downloader = Mock()
    downloader.get_torrents.return_value = ([ignored, waiting], False)
    monkeypatch.setattr(plugin.DownloaderHelper, "get_services", lambda *_, **__: {
        "one": SimpleNamespace(instance=downloader, config=SimpleNamespace(path_mapping=[])),
    })
    monkeypatch.setattr(queue, "disk_usage", lambda _: SimpleNamespace(free=10 * queue.GIB))
    running_plugin.manage_queue()
    downloader.stop_torrents.assert_not_called()
    downloader.start_torrents.assert_not_called()
    assert running_plugin._last_run[1][0].disk_skipped == 1

    monkeypatch.setattr(queue, "disk_usage", lambda _: SimpleNamespace(free=4 * queue.GIB))
    downloader.get_torrents.side_effect = [
        ([ignored, dict(waiting, state="downloading")], False),
        ([ignored, waiting], False),
    ]
    downloader.stop_torrents.return_value = True
    running_plugin.manage_queue()
    downloader.stop_torrents.assert_called_once_with(ids=["waiting"])
    downloader.start_torrents.assert_not_called()


def test_v3_lifecycle_and_one_shot(monkeypatch):
    instance = QbSmartQueue()
    register = Mock(return_value=True)
    cancel = Mock()
    run = Mock()
    save = Mock()
    monkeypatch.setattr(plugin.scheduler, "add_plugin_once_job", register)
    monkeypatch.setattr(plugin.scheduler, "remove_plugin_once_job", cancel)
    monkeypatch.setattr(instance, "_run_queue", run)
    monkeypatch.setattr(instance, "update_config", save)
    config = {"enabled": False, "onlyonce": True, "downloaders": ["one"]}
    instance.init_plugin(config)
    assert not instance.get_state()
    assert instance.get_service() == []
    assert QbSmartQueue.get_command()[0]["event"] == EventType.PluginAction
    callback = register.call_args.args[2]
    callback()
    callback()
    run.assert_called_once()
    assert save.call_args.args[0]["onlyonce"] is False
    instance.init_plugin(config)
    instance.stop_service()
    cancel.assert_called_once_with("QbSmartQueue", "run_once")
    callback()
    run.assert_called_once()


def test_path_mapping_chooses_deepest_match():
    paths = [("/mnt/all", "D:\\downloads"), ("/mnt/special", "D:\\downloads\\tv")]
    assert QbSmartQueue._storage_path("D:/downloads/tv/show", paths) == "/mnt/special/show"
    assert QbSmartQueue._storage_path("D:/downloads2/show", paths) == "D:/downloads2/show"

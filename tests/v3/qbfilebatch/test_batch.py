from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.schemas.system import TransferDirectoryConf
from app.plugins.qbfilebatch import QbFileBatch
from app.plugins.qbfilebatch import batch as batch_module

HASH = "a" * 40
TAG = "智能拆包下载"


class Downloader:
    def __init__(self, root):
        self.qbc = self
        self.torrent = {
            "hash": HASH, "state": "pausedDL", "save_path": str(root), "name": "Season", "added_on": 12,
            "tags": TAG,
        }
        self.files = [
            {"index": 0, "name": "Season/large.mkv", "size": 40, "priority": 1, "progress": 0},
            {"index": 1, "name": "Season/small.mkv", "size": 12, "priority": 0, "progress": 0},
            {"index": 2, "name": "Season/info.nfo", "size": 6, "priority": 1, "progress": 0},
        ]
        self.actions = []
        self.other_torrents = []
        self.requested_tag = None

    def app_preferences(self):
        return {}

    def torrents_properties(self, **kwargs):
        return {"piece_size": 16}

    def get_torrents(self, tags):
        self.requested_tag = tags
        return [self.torrent, *self.other_torrents], False

    def get_files(self, torrent_hash):
        assert torrent_hash == HASH
        return self.files

    def set_files(self, torrent_hash, file_ids, priority):
        assert torrent_hash == HASH
        assert self.torrent["state"] in batch_module.QUIET
        self.actions.append(("files", file_ids, priority))
        for item in self.files:
            if item["index"] in file_ids:
                item["priority"] = priority
        return True

    def recheck_torrents(self, ids):
        assert ids == HASH
        self.actions.append("recheck")
        self.torrent["state"] = "checkingDL"
        return True

    def start_torrents(self, ids):
        assert ids == HASH
        self.actions.append("resume")
        self.torrent["state"] = "downloading"
        return True

    def stop_torrents(self, ids):
        assert ids == HASH
        self.actions.append("pause")
        self.torrent["state"] = "pausedUP"
        return True


def setup_plugin(monkeypatch, tmp_path, transfer_type="copy", limit=40):
    import app.plugins.qbfilebatch as plugin_module

    downloads = tmp_path / "downloads"
    library = tmp_path / "library"
    downloads.mkdir()
    library.mkdir()
    qb = Downloader(downloads)
    directory = TransferDirectoryConf(
        name="电视剧", download_path=str(downloads), library_path=str(library), transfer_type=transfer_type,
        storage="local", library_storage="local", renaming=True,
    )
    monkeypatch.setattr(plugin_module.DirectoryHelper, "get_dirs", staticmethod(lambda: [directory]))
    monkeypatch.setattr(plugin_module.DownloaderHelper, "get_configs", lambda self: {})
    service = SimpleNamespace(instance=qb, config=SimpleNamespace(path_mapping=[]))
    monkeypatch.setattr(plugin_module.DownloaderHelper, "get_service", lambda *args, **kwargs: service)
    monkeypatch.setattr(plugin_module.StorageHelper, "get_storage_type", lambda self, value: value)
    monkeypatch.setattr(plugin_module.StorageHelper, "get_storage_id", lambda self, value: value)
    monkeypatch.setattr(plugin_module.settings, "RMT_MEDIAEXT", [".mkv"])
    saved = {}
    instance = QbFileBatch()
    monkeypatch.setattr(instance, "get_data", saved.get)
    monkeypatch.setattr(instance, "save_data", saved.__setitem__)
    instance.init_plugin({
        "enabled": True, "downloader": "test",
        "directory": QbFileBatch._directory_key(directory), "reserve_gib": 0, "batch_gib": limit / batch_module.GIB,
    })
    return instance, qb, directory


@pytest.mark.parametrize("auto_directory", [False, True])
def test_download_triggers_transfer_and_waits_for_verified_result(monkeypatch, tmp_path, auto_directory):
    import app.plugins.qbfilebatch as plugin_module

    instance, qb, directory = setup_plugin(monkeypatch, tmp_path)
    if auto_directory:
        instance.init_plugin({key: value for key, value in instance._config.items() if key != "directory"})
    source = tmp_path / "downloads" / qb.files[1]["name"]
    target = tmp_path / "library" / "organized.mkv"
    source.parent.mkdir()
    history = SimpleNamespace(
        id=7, date="2026-12-04 12:00:00", mode="copy",
        src_fileitem={"path": str(source), "type": "file", "storage": "local"},
        dest_fileitem={"path": str(target), "type": "file", "storage": "local"},
    )
    monkeypatch.setattr(plugin_module, "list_transfer_history", lambda *_: SimpleNamespace(items=[history]))
    clock = SimpleNamespace(now=100)
    monkeypatch.setattr(batch_module, "time", lambda: clock.now)
    calls = []

    def organize(**kwargs):
        fileitem = kwargs.pop("fileitem")
        assert fileitem.path == str(source)
        assert fileitem.type == "file" and fileitem.size == 12 and fileitem.modify_time_ns
        destination = {"target_storage": "local"} if auto_directory else {"target_directory": directory}
        assert kwargs == {"background": False, "sync_extra_files": False, **destination}
        calls.append(fileitem.path)
        if len(calls) == 1:
            return False, "暂时无法识别"
        target.write_bytes(b"wrong file!!")
        history.date = "2026-12-04 12:01:00"
        return True, ""

    monkeypatch.setattr(plugin_module, "TransferChain", lambda: SimpleNamespace(do_transfer=organize))

    assert "下一批 1 个文件" in instance._step()
    instance._step()
    instance._step()
    instance._step()
    assert qb.actions == [("files", [1], 1), ("files", [0, 2], 0), "recheck"]
    assert "校验" in instance._step()
    qb.torrent["state"] = "pausedDL"
    instance._step()
    assert qb.actions[-1] == "resume"
    qb.torrent["state"] = "pausedDL"
    instance._step()
    assert qb.actions[-2:] == ["resume", "resume"]
    assert "正在下载" in instance._step()

    source.write_bytes(b"first file!!")
    qb.files[1]["progress"] = 1
    instance._step()
    assert qb.actions[-1] == "pause"
    assert "暂时无法识别" in instance._step()
    assert "暂时无法识别" in instance._step()
    assert source.is_file()
    assert calls == [str(source)]
    assert qb.actions[-1] == "pause"

    clock.now += 61
    instance.run_batch()
    assert "内容与下载文件不一致" in instance.get_page()[0]["props"]["text"]
    assert source.is_file()
    assert calls == [str(source), str(source)]

    target.write_bytes(source.read_bytes())
    instance.run_batch()
    assert not source.exists()
    assert target.read_bytes() == b"first file!!"
    assert "已整理 1 个文件" in instance.get_page()[0]["props"]["text"]
    assert "下一批 1 个文件" in instance._step()
    instance._step()
    instance._step()
    assert qb.actions[-2:] == [("files", [0], 1), ("files", [1], 0)]


def test_insufficient_space_preserves_files_and_waits(monkeypatch, tmp_path):
    instance, qb, _ = setup_plugin(monkeypatch, tmp_path)
    monkeypatch.setattr(batch_module, "disk_usage", lambda _: SimpleNamespace(free=43))
    result = instance._step()
    assert "等待释放足够空间" in result
    assert "Season/small.mkv 预计还需 44 B" in result
    assert "还差约 1 B" in result
    assert all(item["priority"] == 0 for item in qb.files)
    assert "resume" not in qb.actions


def test_download_pauses_below_configured_disk_floor_and_resumes_when_batch_fits(monkeypatch, tmp_path):
    instance, qb, _ = setup_plugin(monkeypatch, tmp_path)
    instance.init_plugin(instance._config | {"reserve_gib": "20"})
    floor = 20 * batch_module.GIB
    free = SimpleNamespace(free=floor + 44)
    download_path = Path(qb.torrent["save_path"])

    def measure(path):
        assert path == download_path
        return free

    monkeypatch.setattr(batch_module, "disk_usage", measure)
    monkeypatch.setattr(instance, "_previous_history", lambda _: [])
    assert "下一批 1 个文件" in instance._step()
    instance._step()
    instance._step()
    instance._step()
    qb.torrent["state"] = "pausedDL"
    assert "已请求恢复下载" in instance._step()

    free.free = floor
    assert "正在下载" in instance._step()
    assert "pause" not in qb.actions
    free.free = floor - batch_module.GIB
    instance.run_batch()
    text = instance.get_page()[0]["props"]["text"]
    assert "下载盘可用 19.00 GiB，配置下限 20.00 GiB" in text
    assert qb.actions[-1] == "pause"

    free.free = floor + 43
    assert "等待释放足够空间" in instance._step()
    assert qb.actions.count("resume") == 1
    free.free = floor + 44
    assert "已请求恢复下载" in instance._step()
    assert qb.actions[-1] == "resume"
    assert qb.actions.count("resume") == 2


def test_oversized_file_displays_name_and_batch_limit(monkeypatch, tmp_path):
    instance, qb, _ = setup_plugin(monkeypatch, tmp_path, limit=10)
    message = instance._step()
    assert "Season/small.mkv 大小为 12 B，超过每批上限 10 B" in message
    assert "resume" not in qb.actions


def save_in_progress_batch(instance, qb, files):
    qb.files = files
    qb.torrent["state"] = "downloading"
    state = batch_module.BatchState(
        root=qb.torrent["save_path"], added_on=qb.torrent["added_on"], phase="downloading",
        current=[batch_module.CurrentFile(file["index"], file["name"], file["size"], []) for file in files],
    )
    instance.save_data(f"batch:test:{HASH}", asdict(state))


def test_estimated_writes_trigger_pause_and_smaller_batch_rechecks_before_resuming(monkeypatch, tmp_path):
    instance, qb, _ = setup_plugin(monkeypatch, tmp_path, limit=20_000)
    instance._config["reserve_gib"] = 4096 / batch_module.GIB
    save_in_progress_batch(instance, qb, [
        {"index": 0, "name": "large.mkv", "size": 8192, "priority": 1, "progress": .1},
        {"index": 1, "name": "small.mkv", "size": 8192, "priority": 1, "progress": .5},
    ])
    partial = Path(qb.torrent["save_path"]) / "small.mkv.!qB"
    payload = b"x" * 4096
    partial.write_bytes(payload)
    gib_free = SimpleNamespace(free=4096 + 4160)
    monkeypatch.setattr(batch_module, "disk_usage", lambda _: gib_free)

    qb.torrent["dlspeed"] = 276
    assert "正在下载" in instance._step()
    assert not qb.actions
    qb.torrent["dlspeed"] = 300
    assert "预计 15 秒内新增写入" in instance._step()
    assert qb.actions == ["pause"]
    qb.torrent["state"] = "pausedDL"
    qb.torrent["dlspeed"] = 0
    assert "本批由 2 个文件缩至 1 个" in instance._step()
    instance._step()
    instance._step()
    assert qb.actions == ["pause", ("files", [0], 0), "recheck"]
    assert "校验" in instance._step()
    qb.torrent["state"] = "pausedDL"
    assert "恢复下载" in instance._step()
    assert partial.read_bytes() == payload
    assert qb.actions[-1] == "resume"


def test_low_space_pause_organizes_finished_files_without_touching_partial_files(monkeypatch, tmp_path):
    import app.plugins.qbfilebatch as plugin_module

    instance, qb, _ = setup_plugin(monkeypatch, tmp_path, limit=20_000)
    instance._config["reserve_gib"] = 4096 / batch_module.GIB
    save_in_progress_batch(instance, qb, [
        {"index": 0, "name": "first.mkv", "size": 4096, "priority": 1, "progress": 1},
        {"index": 1, "name": "second.mkv", "size": 8192, "priority": 1, "progress": .5},
    ])
    root = Path(qb.torrent["save_path"])
    finished = root / "first.mkv"
    finished.write_bytes(b"x" * 4096)
    partial = root / "second.mkv.!qB"
    partial.write_bytes(b"y" * 4096)
    target = tmp_path / "library" / "first.mkv"
    history = {}

    def organize(fileitem, **kwargs):
        assert Path(fileitem.path) == finished
        target.hardlink_to(finished)
        history[fileitem.path] = [SimpleNamespace(
            id=1, date="2026-12-04 12:00:00", mode="link",
            src_fileitem={"path": fileitem.path, "type": "file", "storage": "local"},
            dest_fileitem={"path": str(target), "type": "file", "storage": "local"},
        )]
        return True, ""

    free = SimpleNamespace(free=100)
    monkeypatch.setattr(batch_module, "disk_usage", lambda _: free)
    monkeypatch.setattr(
        plugin_module, "list_transfer_history",
        lambda filters, _: SimpleNamespace(items=history.get(filters["src"], [])),
    )
    monkeypatch.setattr(plugin_module, "TransferChain", lambda: SimpleNamespace(do_transfer=organize))
    assert "低于下限" in instance._step()
    assert finished.exists() and not target.exists()
    assert qb.actions == ["pause"]
    assert "清理下载源文件：first.mkv" in instance._step()
    assert target.read_bytes() == b"x" * 4096
    assert not finished.exists()
    assert partial.read_bytes() == b"y" * 4096
    assert "还差约" in instance._step()


def test_softlink_prevents_batch_start(monkeypatch, tmp_path):
    instance, qb, _ = setup_plugin(monkeypatch, tmp_path, transfer_type="softlink")
    instance.run_batch()
    assert "删除源文件会使入库文件失效" in instance.get_page()[0]["props"]["text"]
    assert not qb.actions


def test_directory_selector_uses_moviepilot_configuration(monkeypatch, tmp_path):
    instance, _, directory = setup_plugin(monkeypatch, tmp_path, transfer_type="move")
    form, defaults = instance.get_form()
    columns = form[1]["content"][0]["content"]
    widgets = {column["content"][0]["props"]["model"]: column["content"][0] for column in columns}
    selector = widgets["directory"]
    assert selector["component"] == "VSelect"
    assert selector["props"]["items"][0]["value"] == defaults["directory"] == ""
    assert selector["props"]["items"][1]["value"] == instance._config["directory"]
    assert "library_path" not in widgets and "library_path" not in defaults
    assert widgets["reserve_gib"]["props"]["label"] == "下载盘可用空间下限（GiB）"
    assert defaults["reserve_gib"] == 1
    assert defaults["tag"] == TAG
    assert instance._selected_directory() is directory
    instance._config["directory"] = None
    assert instance._selected_directory() is None


@pytest.mark.parametrize("unsafe_target", ["outside_library", "softlink"])
def test_automatic_directory_rejects_unsafe_organization_results(monkeypatch, tmp_path, unsafe_target):
    import app.plugins.qbfilebatch as plugin_module

    instance, _, _ = setup_plugin(monkeypatch, tmp_path)
    source = tmp_path / "downloads" / "downloaded.mkv"
    source.write_bytes(b"video")
    if unsafe_target == "softlink":
        target = tmp_path / "library" / "organized.mkv"
        target.symlink_to(source)
        error = "软链接"
    else:
        target = tmp_path / "organized.mkv"
        target.write_bytes(b"video")
        error = "不在对应的 MoviePilot 媒体库"
    history = SimpleNamespace(
        id=1, date="2026-12-04 12:00:00", mode="softlink" if unsafe_target == "softlink" else "copy",
        src_fileitem={"path": str(source), "type": "file", "storage": "local"},
        dest_fileitem={"path": str(target), "type": "file", "storage": "local"},
    )
    monkeypatch.setattr(plugin_module, "list_transfer_history", lambda *_: SimpleNamespace(items=[history]))
    with pytest.raises(batch_module.BatchError, match=error):
        instance._destination(source, [], None)
    assert source.read_bytes() == b"video"


def test_batch_waits_for_disk_space_after_hardlink_organization(monkeypatch, tmp_path):
    import app.plugins.qbfilebatch as plugin_module

    instance, qb, _ = setup_plugin(monkeypatch, tmp_path, transfer_type="link", limit=40)
    qb.files.append({"index": 3, "name": "Season/medium.mkv", "size": 24, "priority": 0, "progress": 0})
    instance._config["tag"] = "排队拆包"
    qb.torrent["tags"] = "剧集, 排队拆包"
    qb.other_torrents.append(qb.torrent | {"hash": "b" * 40, "tags": "排队拆包其他", "state": "downloading"})
    free = SimpleNamespace(free=100)
    monkeypatch.setattr(batch_module, "disk_usage", lambda _: free)
    history = {}
    monkeypatch.setattr(
        plugin_module, "list_transfer_history",
        lambda filters, _: SimpleNamespace(items=history.get(filters["src"], [])),
    )

    def organize(fileitem, **kwargs):
        source = Path(fileitem.path)
        target = tmp_path / "library" / source.name
        target.hardlink_to(source)
        history[fileitem.path] = [SimpleNamespace(
            id=1, date="2026-12-04 12:00:00", mode="link",
            src_fileitem={"path": str(source), "type": "file", "storage": "local"},
            dest_fileitem={"path": str(target), "type": "file", "storage": "local"},
        )]
        return True, ""

    monkeypatch.setattr(plugin_module, "TransferChain", lambda: SimpleNamespace(do_transfer=organize))
    assert "下一批 2 个文件" in instance._step()
    assert qb.requested_tag == "排队拆包"
    instance._step()
    instance._step()
    instance._step()
    assert qb.actions == [("files", [1, 3], 1), ("files", [0, 2], 0), "recheck"]
    qb.torrent["state"] = "pausedDL"
    instance._step()
    for index in (1, 3):
        item = qb.files[index]
        source = tmp_path / "downloads" / item["name"]
        source.parent.mkdir(exist_ok=True)
        source.write_bytes(b"x" * item["size"])
        item["progress"] = 1
        if index == 1:
            assert "已完成 1 个" in instance._step()
            assert source.exists() and not history

    instance._step()
    assert qb.actions[-1] == "pause"
    free.free = 60
    for name in ("small.mkv", "medium.mkv"):
        assert f"清理下载源文件：Season/{name}" in instance._step()
        assert not (tmp_path / "downloads" / "Season" / name).exists()
        assert (tmp_path / "library" / name).exists()
    assert "等待释放足够空间" in instance._step()
    assert "等待释放足够空间" in instance._step()
    assert qb.actions.count("resume") == 1
    (tmp_path / "library" / "medium.mkv").unlink()
    free.free = 84
    assert "下一批 1 个文件" in instance._step()


def test_legacy_active_file_is_loaded_as_batch():
    state = batch_module.BatchState.from_saved({
        "root": "/downloads", "added_on": 12,
        "current": {"index": 1, "name": "small.mkv", "size": 12, "previous_history": [], "phase": "organizing"},
        "done": {"0": "prior.mkv"},
    })
    assert state.phase == "organizing"
    assert [item.name for item in state.current] == ["small.mkv"]
    assert state.done == {"0": "prior.mkv"}


def test_mapping_prefers_most_specific_directory():
    path = QbFileBatch._mapped_path("D:/Incoming/Batch", [
        ("/all", "D:/"), ("local:/downloads", "D:/Incoming"),
    ])
    assert path == Path("/downloads/Batch")

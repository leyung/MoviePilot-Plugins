from copy import copy
from datetime import datetime, timezone
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.domain.metainfo import clear_rust_parse_options_cache
from app.plugins import rsssubscriberules as rss
from app.plugins.rsssubscriberules import coverage
from app.schemas import ExistMediaInfo
from app.schemas.transfer import DownloaderFile, DownloaderTorrent
from app.schemas.types import MediaSource, MediaType
from app.sdk.media import MediaInfo
from app.sdk.queries import DownloadHistorySnapshot, QueryPage


FEED_A = "https://rss.example/anime"
FEED_B = "https://rss.example/movie"


def entry(suffix="E01 1080p-CHS", prefix="Example Show 2026 S01"):
    title = f"{prefix} {suffix}"
    return {"title": title, "enclosure": f"https://rss.example/download/{title}", "size": 2 * 1024**3}


def task(**overrides):
    return DownloaderTorrent(**{"downloader": "qb", "hash": "live", **overrides})


def record(**overrides):
    return DownloadHistorySnapshot(**{
        "id": 1, "media_source": MediaSource.TMDB, "media_id": "123",
        "type": MediaType.TV.value, "downloader": "qb", "download_hash": "live",
        "seasons": "S01", "episodes": "E01", **overrides,
    })


@pytest.fixture
def plugin(monkeypatch):
    instance = rss.RssSubscribeRules()
    instance.chain = Mock()
    instance.chain.media_exists.return_value = None
    media = MediaInfo(type=MediaType.TV, title="Example Show", year="2026",
                      media_source=MediaSource.TMDB, media_id="123", seasons={1: [1, 2, 3]})
    instance.chain.recognize_media.return_value = media
    storage = {}
    monkeypatch.setattr(instance, "get_data", Mock(side_effect=storage.get))
    monkeypatch.setattr(instance, "save_data", Mock(side_effect=lambda key, value: storage.update({key: value})))
    monkeypatch.setattr(instance, "update_config", Mock())
    mock_config = Mock()
    mock_config.get.return_value = None
    monkeypatch.setattr("app.application.recognition.get_configured_system_config", lambda: mock_config)
    clear_rust_parse_options_cache()
    download = Mock()
    download.read_tasks = Mock(return_value=[])
    monkeypatch.setattr(coverage, "read_tasks", download.read_tasks)
    download.download_single.return_value = "accepted"
    download.torrent_files.return_value = []
    monkeypatch.setattr(rss, "DownloadChain", lambda: download)
    subscribe = Mock()
    subscribe.exists.return_value = False
    subscribe.add.return_value = 1, ""
    monkeypatch.setattr(rss, "SubscribeChain", lambda: subscribe)
    feed = Mock()
    feed.parse.return_value = [entry()]
    monkeypatch.setattr(rss, "RssHelper", lambda: feed)
    query = Mock(return_value=QueryPage(items=[]))
    monkeypatch.setattr(coverage, "list_download_history", query)

    def initialize(**config):
        instance.init_plugin({"enabled": True, "action": "download", "feeds": FEED_A,
                              "cron": "* * * * *", **config})
        assert instance.get_service()
        instance._refresh(force=True)

    yield SimpleNamespace(run=initialize, instance=instance, media=media, feed=feed, storage=storage,
                          download=download, query=query, subscribe=subscribe)
    clear_rust_parse_options_cache()


def test_each_feed_filters_independently(plugin):
    plugin.feed.parse.side_effect = [
        [entry("E01 1080p-RAW"), entry("E01 1080p-CHS"), entry("E02 2160p-CHS")],
        [entry("E02 1080p-CHS"), entry("E02 2160p-RAW")],
    ]
    plugin.run(feeds=f"{FEED_A}\ninclude=1080p\nexclude=RAW\nsize=1-3\n"
                     f"{FEED_B}\ninclude=2160p\nexclude=CHS")
    titles = [call.kwargs["context"].torrent_info.title for call in plugin.download.download_single.call_args_list]
    assert titles == [entry("E01 1080p-CHS")["title"], entry("E02 2160p-RAW")["title"]]


@pytest.mark.parametrize("result", (False, None, RuntimeError("feed unavailable")))
def test_unavailable_feed_does_not_prevent_other_feeds(plugin, result):
    plugin.feed.parse.side_effect = [result, [entry()]]
    plugin.run(feeds=f"{FEED_A}\n{FEED_B}")
    plugin.download.download_single.assert_called_once()


def test_invalid_rule_skips_only_its_feed(plugin):
    plugin.run(feeds=f"{FEED_A}\ninclude=[\n{FEED_B}\ninclude=CHS")
    plugin.feed.parse.assert_called_once_with(FEED_B, proxy=False)
    plugin.download.download_single.assert_called_once()
    assert "第 1 行" in plugin.instance.get_page()[0]["props"]["text"]


def test_legacy_rules_are_copied_to_each_address():
    migrated = rss.migrate_feeds({"address": f"{FEED_A}\n{FEED_B}", "include": "a|b", "exclude": "c", "size_range": "2"})
    feeds, errors = rss.compile_feeds(rss.legacy_sources(migrated), [])
    assert not errors
    assert [feed.url for feed in feeds] == [FEED_A, FEED_B]
    assert all(feed.matches("B", "", 2 * 1024**3) and not feed.matches("bc", "", 2 * 1024**3) for feed in feeds)


@pytest.mark.parametrize("state", ("downloading", "paused", "completed"))
def test_pending_task_covers_episode(plugin, state):
    plugin.download.read_tasks.return_value = [task(state=state)]
    plugin.query.return_value = QueryPage(items=[record()])
    plugin.run(downloader="qb")
    plugin.download.read_tasks.assert_called_once_with("qb")
    plugin.download.download_single.assert_not_called()


@pytest.mark.parametrize("tasks", ([], [task(tags="MOVIEPILOT, 已整理")], [task(downloader="other")]))
def test_stale_organized_and_other_downloader_tasks_allow_retry(plugin, tasks):
    plugin.download.read_tasks.return_value = tasks
    plugin.query.return_value = QueryPage(items=[record()])
    plugin.run(downloader="qb")
    assert plugin.download.download_single.call_args.kwargs["downloader"] == "qb"


def test_library_and_pending_task_leave_only_missing_episode(plugin):
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(seasons={1: [1]})
    plugin.download.read_tasks.return_value = [task()]
    plugin.query.return_value = QueryPage(items=[record(episodes="E03")])
    plugin.feed.parse.return_value = [entry("E01-E03 1080p-CHS")]
    plugin.run()
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2}


def test_manual_task_without_history_blocks_matching_episode(plugin):
    plugin.download.read_tasks.return_value = [task(title=entry("E01 2160p-RAW")["title"])]
    plugin.run()
    plugin.download.download_single.assert_not_called()


def test_manual_task_from_another_media_does_not_block(plugin):
    different = copy(plugin.media)
    different.media_id = "999"
    plugin.instance.chain.recognize_media.side_effect = [plugin.media, different]
    plugin.download.read_tasks.return_value = [task(title=entry("E01 2160p-RAW")["title"])]
    plugin.run()
    plugin.download.download_single.assert_called_once()


def test_manual_pack_counts_only_selected_files(plugin):
    plugin.download.read_tasks.return_value = [task(title="Example Show 2026 S01 2160p-RAW")]
    plugin.download.torrent_files.return_value = [
        DownloaderFile(name="Example Show.S01E01.mkv", priority=1),
        DownloaderFile(name="Example Show.S01E02.mkv", priority=0),
    ]
    plugin.feed.parse.return_value = [entry("E01-E02 1080p-CHS")]
    plugin.run()
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2}


def test_history_uses_later_pages_and_keeps_gaps(plugin):
    plugin.download.read_tasks.return_value = [task()]
    plugin.query.side_effect = [
        QueryPage(items=[record(download_hash="deleted")], total=2, page=1, count=1),
        QueryPage(items=[record(episodes="E01、E03")], total=2, page=2, count=1),
    ]
    plugin.feed.parse.return_value = [entry(), entry("E02 1080p-CHS")]
    plugin.run()
    assert plugin.query.call_count == 2
    context = plugin.download.download_single.call_args.kwargs["context"]
    assert context.meta_info.episode_list == [2]


def test_movie_in_media_library_is_skipped(plugin):
    plugin.media.type = MediaType.MOVIE
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(type=MediaType.MOVIE)
    plugin.run()
    plugin.download.download_single.assert_not_called()


def test_movie_is_deduplicated_against_pending_history(plugin):
    plugin.media.type = MediaType.MOVIE
    plugin.download.read_tasks.return_value = [task()]
    plugin.query.return_value = QueryPage(items=[record(type=MediaType.MOVIE.value, seasons=None, episodes=None)])
    plugin.run()
    plugin.download.download_single.assert_not_called()


@pytest.mark.parametrize("first_succeeded", (True, False))
def test_across_feeds_only_successful_submissions_block_other_versions(plugin, first_succeeded):
    plugin.feed.parse.side_effect = [[entry()], [entry("E01 2160p-CHT")]]
    plugin.download.download_single.side_effect = ["accepted" if first_succeeded else None, "retry"]
    plugin.run(feeds=f"{FEED_A}\n{FEED_B}")
    assert plugin.download.download_single.call_count == (1 if first_succeeded else 2)
    assert len(plugin.instance.save_data.call_args.args[1]) == 1


@pytest.mark.parametrize("action", ("download", "subscribe"))
@pytest.mark.parametrize("size, expected", ((2 * rss.GIB, 2 * rss.GIB), ("52428800", 52428800),
                                             (None, None), (0, None), (float("nan"), None)))
def test_history_saves_torrent_size_and_preserves_legacy_records(plugin, action, size, expected):
    previous = {"title": "Old release", "action": "下载", "time": "2026-12-18"}
    plugin.storage["history"] = [previous]
    plugin.feed.parse.return_value = [entry() | {"size": size}]
    plugin.run(action=action)
    history = plugin.instance.history()["items"]
    assert history[0]["size"] == expected
    assert history[0]["action"] == ("下载" if action == "download" else "订阅")
    assert history[1] == previous


def test_upgrade_uses_existing_successful_download_history(plugin):
    downloaded = entry()["title"]
    subscribed = entry("E02 1080p")["title"]
    plugin.storage["history"] = [
        {"title": downloaded.upper(), "time": "2026-12-18", "action": "下载"},
        {"title": subscribed, "time": "2026-12-18", "action": "订阅"},
    ]
    plugin.feed.parse.return_value = [entry(), entry("E02 1080p")]
    plugin.run()
    assert set(plugin.storage["download_dedup"]["downloaded_titles"]) == {
        downloaded.casefold(), subscribed.casefold(),
    }
    assert [call.kwargs["context"].torrent_info.title for call in
            plugin.download.download_single.call_args_list] == [subscribed]


def test_download_dedup_survives_reload_and_display_history_cleanup(plugin, monkeypatch):
    plugin.run()
    plugin.storage["download_dedup"] = json.loads(json.dumps(plugin.storage["download_dedup"]))
    # MP's library and downloader snapshots no longer have any record of the previous submission.
    plugin.feed.parse.return_value = [entry(), entry("E01 2160p-CHT"), entry("E02 1080p")]
    monkeypatch.setattr(plugin.instance, "del_data", lambda key: plugin.storage.pop(key, None))
    plugin.run(clear=True, feeds=FEED_B)
    assert [call.kwargs["context"].meta_info.episode_list for call in
            plugin.download.download_single.call_args_list] == [[1], [2]]
    assert [record["title"] for record in plugin.storage["history"]] == [entry("E02 1080p")["title"]]
    plugin.feed.parse.return_value = [entry()]
    plugin.run()
    assert plugin.download.download_single.call_count == 2


def test_legacy_history_imported_before_display_cleanup_on_upgrade(plugin, monkeypatch):
    plugin.storage["history"] = [{"title": entry()["title"], "action": "下载", "time": "2026-12-18"}]
    monkeypatch.setattr(plugin.instance, "del_data", lambda key: plugin.storage.pop(key, None))
    plugin.run(clear=True)
    assert not plugin.storage["history"]
    plugin.download.download_single.assert_not_called()
    plugin.run()
    plugin.download.download_single.assert_not_called()


def test_previously_submitted_release_skips_recognition_after_reload(plugin):
    plugin.run()
    plugin.instance.chain.recognize_media.reset_mock()
    plugin.instance.chain.recognize_media.side_effect = RuntimeError("recognition unavailable")
    plugin.run()
    plugin.download.download_single.assert_called_once()
    plugin.instance.chain.recognize_media.assert_not_called()


def test_persisted_movie_survives_display_history_rollover(plugin):
    plugin.media.type = MediaType.MOVIE
    plugin.feed.parse.return_value = [entry("1080p", "Example Movie 2026")]
    plugin.run()
    plugin.storage["history"] = [
        {"title": f"Another subscription {index}", "action": "订阅", "time": "2026-12-18"}
        for index in range(200)
    ]
    plugin.feed.parse.return_value = [entry("2160p", "Example Movie 2026")]
    plugin.run()
    plugin.download.download_single.assert_called_once()


def test_persisted_partial_pack_only_blocks_successfully_selected_episodes(plugin):
    pack = entry("E01-E03 1080p")
    plugin.feed.parse.return_value = [pack]
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(seasons={1: [1, 3]})
    plugin.run()
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2}
    plugin.instance.chain.media_exists.return_value = None
    plugin.run()
    assert plugin.download.download_single.call_count == 2
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {1, 3}
    plugin.run()
    assert plugin.download.download_single.call_count == 2


def test_persisted_downloads_keep_quality_for_later_policy_changes(plugin):
    plugin.run(by_quality=False)
    plugin.feed.parse.return_value = [entry("E01 2160p"), entry("E01 UHD -Other"), entry()]
    plugin.run(by_quality=True)
    assert plugin.download.download_single.call_count == 2
    assert plugin.download.download_single.call_args.kwargs["context"].torrent_info.title == entry("E01 2160p")["title"]


def test_failed_submission_remains_eligible_for_retry(plugin):
    plugin.download.download_single.return_value = None
    plugin.run()
    assert not plugin.storage["download_dedup"]["coverage"]
    plugin.download.download_single.return_value = "accepted"
    plugin.run()
    plugin.run()
    assert plugin.download.download_single.call_count == 2


def test_explicit_dedup_reset_allows_retry_without_importing_display_history_again(plugin):
    plugin.storage["history"] = [{"title": entry()["title"], "action": "下载", "time": "2026-12-18"}]
    plugin.run()
    plugin.download.download_single.assert_not_called()
    plugin.run(reset_download_dedup=True)
    plugin.download.download_single.assert_called_once()
    assert not plugin.instance._config["reset_download_dedup"]
    assert len(plugin.storage["history"]) == 2
    plugin.run()
    plugin.download.download_single.assert_called_once()


def test_subscribe_uses_per_feed_rules_and_original_chain(plugin):
    plugin.feed.parse.side_effect = [[entry()], [entry("E02 2160p-CHS")]]
    plugin.run(action="subscribe", feeds=f"{FEED_A}\nexclude=CHS\n{FEED_B}\ninclude=2160p")
    plugin.subscribe.add.assert_called_once()
    plugin.download.read_tasks.assert_not_called()
    plugin.download.download_single.assert_not_called()


def test_run_once_refreshes_even_when_periodic_service_is_disabled(plugin, monkeypatch):
    schedule = Mock(return_value=True)
    update = Mock()
    monkeypatch.setattr(rss.scheduler, "add_plugin_once_job", schedule)
    monkeypatch.setattr(plugin.instance, "update_config", update)
    plugin.instance.init_plugin({"onlyonce": True, "feeds": FEED_A, "action": "download"})
    assert not plugin.instance.get_service()
    run_once = schedule.call_args.args[2]
    run_once()
    run_once()
    assert update.call_args.args[0]["onlyonce"] is False
    plugin.download.download_single.assert_called_once()


def test_old_text_rules_become_editable_sources(plugin):
    plugin.instance.init_plugin({"feeds": f"{FEED_A}\nexclude=RAW\nsize=0-20\n\n{FEED_B}"})
    configs = plugin.instance.update_config.call_args.args[0]
    assert [source["url"] for source in configs["rss_sources"]] == [FEED_A, FEED_B]
    assert configs["rss_sources"][0]["exclude"] == "RAW"
    assert configs["rss_sources"][0]["interval"] == ""
    assert configs["rss_sources"][0]["initial"] == "all"
    assert not configs["by_quality"]


def test_preview_uses_same_rules_as_refresh(plugin):
    template = {"id": "hd", "name": "高清", "include": "1080p", "exclude": "RAW",
                "exclude_title_only": True, "size": "0-4"}
    sample = rss.PreviewSample(title=entry()["title"], description="还有 RAW 版", size_gib="2", **template)
    assert plugin.instance.preview(sample)["matched"]
    assert not plugin.instance.preview(sample.model_copy(update={"size_gib": "0"}))["matched"]
    plugin.feed.parse.return_value = [entry() | {"description": "还有 RAW 版"}, entry() | {"size": 0}]
    plugin.run(rss_sources=[{"id": "a", "url": FEED_A, "template": "hd"}], rule_templates=[template])
    plugin.download.download_single.assert_called_once()


def test_feed_preview_applies_unsaved_rules_without_running_the_plugin(plugin):
    match = entry()
    outside_range = entry() | {"size": 5 * rss.GIB}
    plugin.feed.parse.return_value = [match, entry("E02 2160p"), entry("E03 1080p-RAW"), outside_range,
                                     entry() | {"size": float("nan")}, {"title": ""}]
    result = plugin.instance.preview_feed(rss.FeedPreviewRequest(
        url=f" {FEED_A} ", include="1080p", exclude="RAW", size="1-4", proxy=True,
    ))

    plugin.feed.parse.assert_called_once_with(FEED_A, proxy=True, timeout=10)
    assert result["total"] == 6 and result["matched"] == 1
    assert [item["reason"] for item in result["items"]] == [
        "通过", "未命中包含正则", "命中排除正则", "种子大小超出范围", "缺少有效的种子大小", "缺少发行标题",
    ]
    assert result["items"][0]["size"] == "2.00 GiB"
    assert "enclosure" not in result["items"][0]
    assert not plugin.storage
    plugin.instance.chain.recognize_media.assert_not_called()
    plugin.download.download_single.assert_not_called()
    plugin.subscribe.add.assert_not_called()


def test_feed_preview_limits_items_without_losing_total(plugin):
    plugin.feed.parse.return_value = [entry()] * (rss.FEED_PREVIEW_LIMIT + 1)
    result = plugin.instance.preview_feed(rss.FeedPreviewRequest(url=FEED_A))
    assert result["total"] == rss.FEED_PREVIEW_LIMIT + 1
    assert len(result["items"]) == result["matched"] == rss.FEED_PREVIEW_LIMIT


@pytest.mark.parametrize("payload", [{"url": "file:///tmp/rss"}, {"url": FEED_A, "include": "["}])
def test_feed_preview_validates_before_fetching(plugin, payload):
    assert "message" in plugin.instance.preview_feed(rss.FeedPreviewRequest(**payload))
    plugin.feed.parse.assert_not_called()


@pytest.mark.parametrize(("entries", "expected"), [(None, "过期"), (False, "读取失败")])
def test_feed_preview_reports_fetch_errors(plugin, entries, expected):
    plugin.feed.parse.return_value = entries
    result = plugin.instance.preview_feed(rss.FeedPreviewRequest(url=FEED_A))
    assert expected in result["message"]
    assert "items" not in result


def test_preview_limits_slow_regex(plugin):
    sample = rss.PreviewSample(title="a" * 1500 + "!", include=r"\A(a|aa)+\Z")
    assert plugin.instance.preview(sample)["message"] == "正则匹配超时"


def test_downloader_query_failure_is_deferred(plugin):
    plugin.download.read_tasks.side_effect = coverage.SnapshotUnavailable("下载器离线")
    plugin.run(feeds=f"{FEED_A}\n{FEED_B}")
    plugin.download.download_single.assert_not_called()
    plugin.download.read_tasks.assert_called_once()
    states = plugin.storage["rss_schedule"]["feeds"].values()
    assert all("下载器离线" in state["status"] and state["retry"] > state["last"] for state in states)


def test_unknown_pack_coverage_defers_instead_of_claiming_duplicate(plugin, monkeypatch):
    plugin.download.read_tasks.return_value = [task(title="Example Show 2026 S01 1080p")]
    plugin.query.return_value = QueryPage(items=[record(episodes=None)])
    info, warning = Mock(), Mock()
    monkeypatch.setattr(rss.logger, "info", info)
    monkeypatch.setattr(rss.logger, "warning", warning)
    plugin.run()
    plugin.download.download_single.assert_not_called()
    assert any("无法确认季集覆盖" in call.args[0] for call in warning.call_args_list)
    assert not any("已入库或已提交" in call.args[0] for call in info.call_args_list)


@pytest.mark.parametrize("by_quality,expected", [(False, 1), (True, 2)])
def test_optional_quality_separates_same_episode_across_feeds(plugin, by_quality, expected):
    plugin.feed.parse.side_effect = [[entry()], [entry("E01 2160p-CHS"), entry("E01 UHD -Other")]]
    plugin.run(feeds=f"{FEED_A}\n{FEED_B}", by_quality=by_quality)
    assert plugin.download.download_single.call_count == expected


def test_quality_uses_pending_and_library_episode_evidence(plugin):
    from app.schemas.file import FileItem

    plugin.download.read_tasks.return_value = [task()]
    plugin.query.return_value = QueryPage(items=[record(episodes="E03", torrent_name="Show S01E03 1080p")])
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(seasons={1: [1, 2]})
    plugin.download.media_files.return_value = [
        FileItem(name="Example Show S01E01 2160p.mkv"),
        FileItem(name="Example Show S01E02 1080p.mkv"),
    ]
    plugin.feed.parse.return_value = [entry("E01-E03 2160p")]
    plugin.run(by_quality=True)
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2, 3}


def test_remote_movie_versions_use_video_resolution(plugin, monkeypatch):
    from app.schemas.mediaserver import MediaServerItemDetail, MediaServerMediaSource, MediaServerMediaStream

    plugin.media.type = MediaType.MOVIE
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(server="emby", itemid="123")
    clip = MediaServerMediaStream(type="video", width=1920)
    detail = MediaServerItemDetail(item_id="123", title="Example Movie",
                                  media_sources=[MediaServerMediaSource(id="hd", streams=[clip])])
    helper = Mock()
    helper.get_service.return_value.instance.get_item_detail.return_value = detail
    monkeypatch.setattr(coverage, "MediaServerHelper", lambda: helper)
    plugin.feed.parse.return_value = [entry("2160p", "Example Movie 2026")]
    plugin.run(by_quality=True)
    plugin.download.download_single.assert_called_once()


def test_interval_staggers_host_and_keeps_first_read_baseline_after_reload(plugin, monkeypatch):
    now = [1800000000.0]
    monkeypatch.setattr(rss, "time", lambda: now[0])
    config = {"enabled": True, "action": "download", "rss_sources": [
        {"id": "a", "url": FEED_A, "initial": "new_only", "interval": "2"},
        {"id": "b", "url": FEED_B, "interval": "5"},
    ]}
    plugin.feed.parse.side_effect = [[entry()], [], [entry(), entry("E02 1080p")]]
    plugin.instance.init_plugin(config)
    plugin.instance.get_service()[0]["func"]()
    assert [call.args[0] for call in plugin.feed.parse.call_args_list] == [FEED_A]
    plugin.download.download_single.assert_not_called()
    now[0] += 60
    plugin.instance.get_service()[0]["func"]()
    assert [call.args[0] for call in plugin.feed.parse.call_args_list] == [FEED_A, FEED_B]
    plugin.instance.init_plugin(config)
    now[0] += 60
    plugin.instance.get_service()[0]["func"]()
    assert plugin.download.download_single.call_args.kwargs["context"].meta_info.episode_list == [2]


def test_rss_failure_uses_backoff_without_blocking_other_host(plugin, monkeypatch):
    now = [1800000000.0]
    monkeypatch.setattr(rss, "time", lambda: now[0])
    plugin.feed.parse.side_effect = [False, [], False, False]
    plugin.instance.init_plugin({"enabled": True, "action": "download", "rss_sources": [
        {"id": "a", "url": FEED_A, "interval": "1"},
        {"id": "b", "url": "https://other.example/rss", "interval": "10"},
    ]})
    check = plugin.instance.get_service()[0]["func"]
    check()
    assert plugin.feed.parse.call_count == 2
    now[0] += 60
    check()
    assert plugin.feed.parse.call_count == 3
    now[0] += 60
    check()
    assert plugin.feed.parse.call_count == 3
    now[0] += 60
    check()
    assert plugin.feed.parse.call_count == 4


def test_daily_limit_is_shared_and_counts_only_successful_downloads(plugin, monkeypatch):
    monkeypatch.setattr(rss, "settings", SimpleNamespace(TZ="Asia/Shanghai"))
    monkeypatch.setattr(rss, "time", lambda: datetime(2026, 12, 10, 0, tzinfo=timezone.utc).timestamp())
    feed_c = "https://other.example/rss"
    plugin.feed.parse.side_effect = [
        [entry("E01 1080p-RAW"), entry(), entry("E02 1080p")],
        [entry("E02 1080p"), entry("E03 1080p"), entry("E04 1080p")],
    ]
    plugin.download.download_single.side_effect = [None, "second", "third"]
    plugin.run(daily_download_limit="2", rss_sources=[
        {"id": "a", "url": FEED_A, "exclude": "RAW"},
        {"id": "b", "url": FEED_B},
        {"id": "c", "url": feed_c, "initial": "new_only"},
    ])
    assert [call.args[0] for call in plugin.feed.parse.call_args_list] == [FEED_A, FEED_B]
    assert [call.kwargs["context"].meta_info.episode_list
            for call in plugin.download.download_single.call_args_list] == [[1], [2], [3]]
    assert plugin.storage["daily_download_usage"] == {"day": "2026-12-10", "count": 2}
    states = plugin.storage["rss_schedule"]["feeds"]
    assert "已达到每日下载上限" in states[rss.source_key({"id": "b", "url": FEED_B})]["status"]
    assert states[rss.source_key({"id": "c", "url": feed_c})] == {}
    assert "已提交 2 个种子" in plugin.instance.get_page()[0]["props"]["text"]


def test_daily_limit_survives_reload_and_resets_at_moviepilot_midnight(plugin, monkeypatch):
    monkeypatch.setattr(rss, "settings", SimpleNamespace(TZ="Asia/Shanghai"))
    now = [datetime(2026, 12, 10, 15, 58, tzinfo=timezone.utc).timestamp()]
    monkeypatch.setattr(rss, "time", lambda: now[0])
    one_off = Mock(return_value=True)
    monkeypatch.setattr(rss.scheduler, "add_plugin_once_job", one_off)
    monkeypatch.setattr(plugin.instance, "del_data", lambda key: plugin.storage.pop(key, None))
    config = {"enabled": True, "action": "download", "rss_sources": [
        {"id": "a", "url": FEED_A, "interval": "1"},
    ]}
    plugin.instance.init_plugin(config)
    plugin.instance.check()
    assert plugin.storage["daily_download_usage"] == {"day": "2026-12-10", "count": 1}

    plugin.feed.parse.return_value = [entry("E02 1080p")]
    plugin.instance.init_plugin({**config, "daily_download_limit": 1, "onlyonce": True, "clear": True})
    assert "history" not in plugin.storage
    one_off.call_args.args[2]()
    now[0] += 60
    plugin.instance.check()
    assert plugin.feed.parse.call_count == 1
    plugin.download.download_single.assert_called_once()

    now[0] += 60
    plugin.instance.check()
    assert plugin.download.download_single.call_count == 2
    assert plugin.storage["daily_download_usage"] == {"day": "2026-12-11", "count": 1}

    plugin.instance.init_plugin({**config, "action": "subscribe", "daily_download_limit": 1, "onlyonce": True})
    one_off.call_args.args[2]()
    plugin.subscribe.add.assert_called_once()
    assert plugin.storage["daily_download_usage"] == {"day": "2026-12-11", "count": 1}


@pytest.mark.parametrize("limit", (-1, "1.5", "invalid"))
def test_invalid_daily_limit_pauses_direct_downloads(plugin, limit):
    plugin.run(daily_download_limit=limit)
    plugin.download.download_single.assert_not_called()
    assert "须为非负整数" in plugin.instance.get_page()[0]["props"]["text"]

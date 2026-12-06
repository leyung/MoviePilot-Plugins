from copy import copy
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
    monkeypatch.setattr(instance, "get_data", Mock(return_value=[]))
    monkeypatch.setattr(instance, "save_data", Mock())
    mock_config = Mock()
    mock_config.get.return_value = None
    monkeypatch.setattr("app.application.recognition.get_configured_system_config", lambda: mock_config)
    clear_rust_parse_options_cache()
    download = Mock()
    download.list_torrents.return_value = []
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
        instance.init_plugin({"enabled": True, "action": "download", "feeds": FEED_A, **config})
        instance.get_service()[0]["func"]()

    yield SimpleNamespace(run=initialize, instance=instance, media=media, feed=feed,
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
    feeds, errors = rss.parse_feeds(migrated)
    assert not errors
    assert [feed.url for feed in feeds] == [FEED_A, FEED_B]
    assert all(feed.matches("B", "", 2 * 1024**3) and not feed.matches("bc", "", 2 * 1024**3) for feed in feeds)


@pytest.mark.parametrize("state", ("downloading", "paused", "completed"))
def test_pending_task_covers_episode(plugin, state):
    plugin.download.list_torrents.return_value = [task(state=state)]
    plugin.query.return_value = QueryPage(items=[record()])
    plugin.run(downloader="qb")
    plugin.download.list_torrents.assert_called_once_with(downloader="qb", include_all_tags=True)
    plugin.download.download_single.assert_not_called()


@pytest.mark.parametrize("tasks", ([], [task(tags="MOVIEPILOT, 已整理")], [task(downloader="other")]))
def test_stale_organized_and_other_downloader_tasks_allow_retry(plugin, tasks):
    plugin.download.list_torrents.return_value = tasks
    plugin.query.return_value = QueryPage(items=[record()])
    plugin.run(downloader="qb")
    assert plugin.download.download_single.call_args.kwargs["downloader"] == "qb"


def test_library_and_pending_task_leave_only_missing_episode(plugin):
    plugin.instance.chain.media_exists.return_value = ExistMediaInfo(seasons={1: [1]})
    plugin.download.list_torrents.return_value = [task()]
    plugin.query.return_value = QueryPage(items=[record(episodes="E03")])
    plugin.feed.parse.return_value = [entry("E01-E03 1080p-CHS")]
    plugin.run()
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2}


def test_manual_task_without_history_blocks_matching_episode(plugin):
    plugin.download.list_torrents.return_value = [task(title=entry("E01 2160p-RAW")["title"])]
    plugin.run()
    plugin.download.download_single.assert_not_called()


def test_manual_task_from_another_media_does_not_block(plugin):
    different = copy(plugin.media)
    different.media_id = "999"
    plugin.instance.chain.recognize_media.side_effect = [plugin.media, different]
    plugin.download.list_torrents.return_value = [task(title=entry("E01 2160p-RAW")["title"])]
    plugin.run()
    plugin.download.download_single.assert_called_once()


def test_manual_pack_counts_only_selected_files(plugin):
    plugin.download.list_torrents.return_value = [task(title="Example Show 2026 S01 2160p-RAW")]
    plugin.download.torrent_files.return_value = [
        DownloaderFile(name="Example Show.S01E01.mkv", priority=1),
        DownloaderFile(name="Example Show.S01E02.mkv", priority=0),
    ]
    plugin.feed.parse.return_value = [entry("E01-E02 1080p-CHS")]
    plugin.run()
    assert plugin.download.download_single.call_args.kwargs["episodes"] == {2}


def test_history_uses_later_pages_and_keeps_gaps(plugin):
    plugin.download.list_torrents.return_value = [task()]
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
    plugin.download.list_torrents.return_value = [task()]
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


def test_subscribe_uses_per_feed_rules_and_original_chain(plugin):
    plugin.feed.parse.side_effect = [[entry()], [entry("E02 2160p-CHS")]]
    plugin.run(action="subscribe", feeds=f"{FEED_A}\nexclude=CHS\n{FEED_B}\ninclude=2160p")
    plugin.subscribe.add.assert_called_once()
    plugin.download.list_torrents.assert_not_called()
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

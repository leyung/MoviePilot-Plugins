import asyncio
from pathlib import Path
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi import FastAPI, HTTPException
from httpx2 import ASGITransport, AsyncClient

from app.plugins import directorypreflight as module
from app.plugins.directorypreflight import DirectoryPreflight, ReportRequest, RetryRequest, ScanRequest
from app.plugins.directorypreflight.preview import _PreviewChain, classify, preview_file
from app.plugins.directorypreflight.scan import Row, walk_entries, write_csv
from app.schemas import TransferDirectoryConf


@pytest.fixture
def plugin(tmp_path, monkeypatch):
    monkeypatch.setattr(DirectoryPreflight, 'get_data_path', lambda self: tmp_path / 'plugin')
    instance = DirectoryPreflight()
    instance.init_plugin()
    yield instance
    instance.stop_service()
    if instance._worker:
        instance._worker.join(5)


def finish(plugin, group='all'):
    plugin._worker.join(5)
    assert not plugin._worker.is_alive()
    return plugin.report(group=group, page=1, size=40)


def test_recursive_report_flags_duplicate_targets_and_rechecks_selected(tmp_path, plugin, monkeypatch):
    root = tmp_path / 'source'
    (root / 'season').mkdir(parents=True)
    for name in ('season/episode.mkv', 'duplicate.mkv', 'poster.jpg', 'unknown.mkv'):
        (root / name).write_bytes(b'fixture')
    (root / 'outside').symlink_to(tmp_path, target_is_directory=True)
    calls = []

    def preview(root, path, target, extensions):
        calls.append(path)
        if path == 'unknown.mkv':
            return Row(path, 'recognition', '未识别到媒体信息')
        if path == 'poster.jpg':
            return Row(path, 'skipped')
        target = '/library/fixed.mkv' if path == 'duplicate.mkv' and calls.count(path) > 1 else '/library/same.mkv'
        return Row(path, 'passed', target=target)

    monkeypatch.setattr(module, 'preview_file', preview)
    started = plugin.start(ScanRequest(directory=str(root)))
    results = finish(plugin)
    assert results['report']['counts'] == {'conflict': 2, 'recognition': 1, 'skipped': 2}
    assert 'unknown.mkv' in plugin.export(started['id'])['csv']
    plugin.retry(RetryRequest(report_id=started['id'], paths=['duplicate.mkv', '../escape.mkv']))
    assert finish(plugin)['report']['counts'] == {'passed': 2, 'recognition': 1, 'skipped': 2}
    assert calls.count('duplicate.mkv') == 2
    assert calls.count('unknown.mkv') == 1
    with pytest.raises(HTTPException, match='报告已更新'):
        plugin.export(started['id'])
    reloaded = DirectoryPreflight()
    reloaded.init_plugin()
    assert reloaded.report(group='issues', page=1, size=40)['items'][0]['path'] == 'unknown.mkv'
    assert (root / 'duplicate.mkv').read_bytes() == b'fixture'


def test_cancel_preserves_completed_work_and_rejects_concurrent_scans(tmp_path, plugin, monkeypatch):
    root = tmp_path / 'source'
    root.mkdir()
    for path in ('a.mkv', 'b.mkv'):
        (root / path).touch()
    entered, release = Event(), Event()

    def preview(root, path, target, extensions):
        entered.set()
        assert release.wait(5)
        return Row(path, 'passed', target='/library/preview.mkv')

    monkeypatch.setattr(module, 'preview_file', preview)
    request = ScanRequest(directory=str(root))
    job = plugin.start(request)
    try:
        assert entered.wait(5)
        with pytest.raises(HTTPException, match='已有预检任务'):
            plugin.start(request)
        plugin.cancel(ReportRequest(report_id=job['id']))
    finally:
        release.set()
    assert finish(plugin)['report']['status'] == 'cancelled'
    assert plugin.report(group='all', page=1, size=40)['matches'] == 1


def test_directory_picker_and_api_registration(tmp_path, plugin, monkeypatch):
    (tmp_path / 'library').mkdir()
    (tmp_path / 'link').symlink_to(tmp_path / 'library', target_is_directory=True)
    monkeypatch.setattr(module, 'local_directories', lambda: [TransferDirectoryConf(
        download_path=str(tmp_path), library_path=str(tmp_path / 'library'), storage='local', library_storage='local',
    )])
    app = FastAPI()
    app.dependency_overrides[module.get_current_active_superuser] = lambda: object()
    for route in plugin.get_api():
        assert route['auth'] == 'bear'
        app.add_api_route(route['path'], route['endpoint'], methods=route['methods'], dependencies=route['dependencies'])
    async def read_api():
        async with AsyncClient(transport=ASGITransport(app=app), base_url='http://test') as client:
            assert (await client.get('/options')).json()['sources'] == [str(tmp_path), str(tmp_path / 'library')]
            assert (await client.get('/browse', params={'path': str(tmp_path)})).json()['folders'] == [str(tmp_path / 'library')]
            assert (await client.get('/browse', params={'path': str(tmp_path / 'link')})).status_code == 400
            assert (await client.post('/scan', json={'directory': str(tmp_path), 'target': '/unconfigured'})).status_code == 400
            assert (await client.get('/report', params={'size': 101})).status_code == 422

            async def deny_access():
                raise HTTPException(403)

            app.dependency_overrides[module.get_current_active_superuser] = deny_access
            assert (await client.get('/browse', params={'path': str(tmp_path)})).status_code == 403

    asyncio.run(read_api())


def test_uses_host_preview_without_writes(tmp_path, monkeypatch):
    source = tmp_path / 'Movie.2025.mkv'
    source.write_bytes(b'content')
    target = tmp_path / 'library'
    chain = Mock()
    chain.manual_transfer.return_value = (True, {'items': [{
        'source': str(source), 'success': True, 'title': '电影 (2025)',
        'target': str(target / source.name), 'apply_words': ['电影'],
    }]})
    monkeypatch.setattr('app.plugins.directorypreflight.preview._PreviewChain', lambda: chain)
    result = preview_file(tmp_path, source.name, str(target), frozenset({'.mkv'}))
    assert result.status == 'passed' and result.words == ['电影']
    args = chain.manual_transfer.call_args.kwargs
    assert args['preview'] and not args['background'] and not args['scrape'] and not args['sync_extra_files']
    assert args['fileitem'].size == 7 and args['target_path'] == target
    assert not target.exists()
    assert source.read_bytes() == b'content'


def test_native_chain_rejects_any_non_preview_execution():
    with pytest.raises(RuntimeError, match='仅允许调用预览模式'):
        _PreviewChain._execute_transfer(object(), preview=False)


@pytest.mark.parametrize(('reason', 'expected'), [
    ('未识别到媒体信息', 'recognition'), ('未获取到剧集信息，请手动指定季集', 'episode'),
    ('未匹配到整理目录', 'target'), ('识别服务连接超时', 'service'),
    ('样片，跳过整理', 'skipped'), ('没有找到可整理的媒体文件', 'skipped'),
])
def test_preserves_meaningful_failure_categories(reason, expected):
    assert classify('test.mkv', {}, reason).status == expected


def test_csv_sanitizes_formula_cells_and_keeps_unicode():
    output = write_csv([Row('=evil.mkv', 'recognition', '匹配失败')])
    assert output.startswith('\ufeff')
    assert "'=evil.mkv" in output and '匹配失败' in output


def test_walk_reports_inaccessible_directories(tmp_path, monkeypatch):
    path = tmp_path / 'nested'
    path.mkdir()
    scandir = module.os.scandir

    def guarded(directory):
        if Path(directory) == path:
            raise PermissionError()
        return scandir(directory)

    monkeypatch.setattr(module.os, 'scandir', guarded)
    entries = list(walk_entries(tmp_path, lambda: False))
    assert entries[-1].status == 'access' and not entries[-1].is_file


def test_words_preview_uses_host_parser_and_repeats_read_only_transfer(tmp_path, monkeypatch, request):
    from app.domain.context import MediaInfo
    from app.domain.metainfo import clear_rust_parse_options_cache
    from app.plugins.directorypreflight.preview import preview_with_words
    from app.schemas.types import MediaType

    config = Mock(get=Mock(return_value=None))
    monkeypatch.setattr('app.application.recognition.get_configured_system_config', lambda: config)
    clear_rust_parse_options_cache()
    request.addfinalizer(clear_rust_parse_options_cache)
    source = tmp_path / 'UnknownName.2025.mkv'
    source.write_bytes(b'content')
    target = tmp_path / 'library'
    info = MediaInfo(type=MediaType.MOVIE, title='RecognizedName', year='2025')
    recognize = Mock(return_value=info)
    monkeypatch.setattr('app.plugins.directorypreflight.preview.MediaChain', lambda: Mock(recognize_by_meta=recognize))
    chain = Mock()
    chain.do_transfer.return_value = (True, {'items': [{
        'source': str(source), 'success': True, 'title': info.title_year,
        'target': str(target / 'RecognizedName.2025.mkv'),
    }]})
    monkeypatch.setattr('app.plugins.directorypreflight.preview._PreviewChain', lambda: chain)

    rule = 'UnknownName => RecognizedName'
    row, parsed = preview_with_words(tmp_path, source.name, str(target), [rule])
    assert row.status == 'passed' and row.title == info.title_year
    assert 'recognizedname' in parsed['name'].lower()
    assert rule in parsed['words']
    args = chain.do_transfer.call_args.kwargs
    assert args['meta'] is recognize.call_args.args[0]
    assert args['mediainfo'] is info and args['manual'] and args['preview']
    assert args['target_path'] == target
    assert not target.exists() and source.read_bytes() == b'content'

    recognize.return_value = None
    chain.reset_mock()
    row, parsed = preview_with_words(tmp_path, source.name, str(target), [rule])
    assert row.status == 'recognition' and rule in parsed['words']
    chain.do_transfer.assert_not_called()


def test_words_test_is_scoped_to_failed_report_row(tmp_path, plugin, monkeypatch):
    from app.plugins.directorypreflight import WordsTestRequest

    source = tmp_path / 'source'
    source.mkdir()
    (source / 'failed.mkv').touch()
    (source / 'existing.mkv').touch()
    destinations = '/library/same.mkv'

    def preview(root, path, target, extensions):
        if path == 'existing.mkv':
            return Row(path, 'passed', target=destinations)
        return Row(path, 'recognition')

    monkeypatch.setattr(module, 'preview_file', preview)
    identifier = plugin.start(ScanRequest(directory=str(source)))['id']
    finish(plugin)
    evaluate = Mock(return_value=(Row('failed.mkv', 'passed', target=destinations), {'name': 'Media'}))
    monkeypatch.setattr(module, 'preview_with_words', evaluate)
    request = WordsTestRequest(report_id=identifier, path='failed.mkv', custom_words='@global\r\n\r\nwrong => Media')
    outcome = plugin.test_words(request)
    assert outcome['result']['display_status'] == 'conflict'
    evaluate.assert_called_once_with(source, 'failed.mkv', '', ['@global', 'wrong => Media'])
    assert plugin.report(group='issues', page=1, size=40)['items'][0]['status'] == 'recognition'
    with pytest.raises(HTTPException) as invalid:
        plugin.test_words(request.model_copy(update={'path': '../other.mkv'}))
    assert invalid.value.status_code == 400
    with pytest.raises(HTTPException) as stale:
        plugin.test_words(request.model_copy(update={'report_id': 'stale'}))
    assert stale.value.status_code == 409

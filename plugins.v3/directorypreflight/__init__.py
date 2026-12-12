"""目录整理预检。"""

import json
import os
from collections import Counter, defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Event, Lock, Thread
from uuid import uuid4

from fastapi import Depends, HTTPException, Query
from pydantic import BaseModel, Field

from app.api.deps import get_current_active_superuser
from app.sdk.plugin import _PluginBase
from app.sdk.logging import logger

from .preview import (
    _PreviewChain, library_choices, local_directories, media_extensions, preview_file, preview_with_words,
)
from .scan import ISSUES, LABELS, LIMIT, Row, absolute_directory, walk_entries, write_csv


class ScanRequest(BaseModel):
    directory: str = Field(max_length=4096)
    target: str = Field(default="", max_length=4096)


class ReportRequest(BaseModel):
    report_id: str = Field(max_length=32)


class RetryRequest(ReportRequest):
    paths: list[str] | None = Field(default=None, max_length=500)


class WordsTestRequest(ReportRequest):
    path: str = Field(min_length=1, max_length=4096)
    custom_words: str = Field(default="", max_length=12000)


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass
class Report:
    id: str
    directory: str
    target: str
    started_at: str
    status: str = "running"
    mode: str = "scan"
    discovered: int = 0
    processed: int = 0
    total: int | None = None
    message: str = ""
    finished_at: str | None = None
    rows: dict[str, Row] = field(default_factory=dict)


class DirectoryPreflight(_PluginBase):
    plugin_name = "目录整理预检"
    plugin_desc = "递归扫描影视目录，模拟整理并定位识别失败和目标路径问题。"
    plugin_icon = "https://raw.githubusercontent.com/jxxghp/MoviePilot-Plugins/main/icons/FileBrowser.png"
    plugin_version = "1.1.0"
    plugin_author = "leyung"
    author_url = "https://github.com/leyung"
    project_url = "https://github.com/leyung/MoviePilot-Plugins"
    plugin_config_prefix = "directorypreflight_"
    plugin_order = 40
    auth_level = 2

    def __init__(self):
        super().__init__()
        self._lock = Lock()
        self._cancel = Event()
        self._report: Report | None = None
        self._enabled = False
        self._testing = False
        self._worker: Thread | None = None

    def init_plugin(self, config=None):
        with self._lock:
            self._report = self._load()
            self._enabled = True
        logger.info("目录整理预检已加载")

    def get_state(self):
        return self._enabled

    @staticmethod
    def get_render_mode():
        return "vue", "dist/assets"

    def get_page(self):
        return [{"component": "VAlert", "props": {"text": "目录整理预检详情页需要 Vue 联邦组件。"}}]

    def get_form(self):
        return [], {}

    def stop_service(self):
        with self._lock:
            self._enabled = False
            self._cancel.set()
            # 重载时保留已经收集的结果。旧线程在当前文件预览返回后退出。
            if self._report and self._report.status == "running":
                self._finish(self._report, "cancelled", "插件已停止，已完成的结果已保留。")

    def get_api(self):
        return [{
            "path": path, "endpoint": endpoint, "methods": [method], "auth": "bear",
            "dependencies": [Depends(get_current_active_superuser)], "summary": summary,
        } for path, endpoint, method, summary in (
            ("/options", self.options, "GET", "查询常用目录"),
            ("/browse", self.browse, "GET", "浏览本地目录"),
            ("/report", self.report, "GET", "查询预检报告"),
            ("/scan", self.start, "POST", "开始目录预检"),
            ("/cancel", self.cancel, "POST", "停止目录预检"),
            ("/retry", self.retry, "POST", "重扫失败项"),
            ("/test-words", self.test_words, "POST", "测试失败文件的识别词"),
            ("/export", self.export, "GET", "导出失败项"),
        )]

    @property
    def _report_file(self):
        return self.get_data_path() / "latest-report.json"

    def _load(self):
        try:
            raw = json.loads(self._report_file.read_text(encoding="utf-8"))
            rows = {item["path"]: Row(**item) for item in raw.pop("rows")}
            report = Report(**raw, rows=rows)
            if report.status == "running":
                self._finish(report, "cancelled", "上次任务中断，已保留保存时的预检结果。")
            return report
        except FileNotFoundError:
            return None
        except (OSError, TypeError, KeyError, ValueError):
            logger.exception("读取目录预检报告失败")
            return None

    def _save(self, report):
        temp = None
        try:
            dest = self._report_file
            dest.parent.mkdir(parents=True, exist_ok=True)
            data = {**vars(report), "rows": [asdict(row) for row in report.rows.values()]}
            with NamedTemporaryFile(mode="w", dir=dest.parent, encoding="utf-8", delete=False) as stream:
                temp = Path(stream.name)
                json.dump(data, stream, ensure_ascii=True)
            os.replace(temp, dest)
        except OSError:
            logger.exception("保存目录预检报告失败")
            report.message = (report.message + " " if report.message else "") + "报告保存失败，请检查插件数据目录。"
        finally:
            if temp:
                try:
                    temp.unlink(missing_ok=True)
                except OSError:
                    logger.warning("清理预检报告临时文件失败")

    def options(self):
        directories = local_directories()
        sources = sorted({
            path for directory in directories for path, storage in (
                (directory.download_path, directory.storage),
                (directory.library_path, directory.library_storage),
            ) if path and (storage or "local") == "local"
        })
        return {"sources": sources, "libraries": library_choices(directories), "labels": LABELS}

    @staticmethod
    def _path(value):
        try:
            return absolute_directory(value)
        except (OSError, ValueError) as error:
            raise HTTPException(400, str(error)) from error

    def browse(self, path: str = Query("/", max_length=4096)):
        directory = self._path(path)
        try:
            with os.scandir(directory) as entries:
                folders = list(islice((
                    entry.name for entry in entries
                    if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False)
                ), 1001))
        except OSError as error:
            raise HTTPException(400, "无法浏览该目录，请检查读取权限。") from error
        return {"directory": str(directory), "parent": str(directory.parent) if directory.parent != directory else None,
                "folders": [str(directory / name) for name in sorted(folders[:1000], key=str.casefold)],
                "limited": len(folders) > 1000}

    @staticmethod
    def _match(row, group):
        return (group == "all" or (group == "issues" and row.display_status in ISSUES)
                or row.display_status == group)

    def report(self, group: str = "issues", page: int = Query(1, ge=1), size: int = Query(40, ge=1, le=100)):
        if group not in (*LABELS, "issues", "all"):
            raise HTTPException(400, "无效的结果筛选。")
        with self._lock:
            job = self._report
            if not job:
                return {"report": None, "items": [], "matches": 0}
            counts = Counter(row.display_status for row in job.rows.values())
            groups = [row for row in job.rows.values() if self._match(row, group)]
            start = (page - 1) * size
            return {
                "report": {**{key: value for key, value in vars(job).items() if key != "rows"},
                           "counts": counts, "issue_count": sum(counts[key] for key in ISSUES),
                           "retry_count": sum(self._retriable(row) for row in job.rows.values())},
                "matches": len(groups),
                "items": [{**asdict(row), "display_status": row.display_status,
                           "retriable": self._retriable(row)} for row in groups[start:start + size]],
            }

    def _require_report(self, report_id):
        if not self._report or self._report.id != report_id:
            raise HTTPException(409, "当前报告已更新，请刷新页面。")
        return self._report

    def _require_idle(self):
        if not self._enabled:
            raise HTTPException(409, "插件已停止。")
        if self._worker and self._worker.is_alive():
            raise HTTPException(409, "已有预检任务，请等待其结束。")

        if self._testing:
            raise HTTPException(409, "正在测试识别词，请等待本次测试结束。")

    def start(self, payload: ScanRequest):
        root = self._path(payload.directory.strip())
        if payload.target and payload.target not in {choice["value"] for choice in self.options()["libraries"]}:
            raise HTTPException(400, "请选择 MoviePilot 已配置的本地媒体库。")
        with self._lock:
            self._require_idle()
            job = Report(uuid4().hex, str(root), payload.target, timestamp())
            return self._launch(job, root)

    @staticmethod
    def _retriable(row):
        return row.is_file and row.display_status in ISSUES

    def retry(self, payload: RetryRequest):
        with self._lock:
            self._require_idle()
            previous = self._require_report(payload.report_id)
            root = self._path(previous.directory)
            selected = set(payload.paths) if payload.paths is not None else None
            paths = [row.path for row in previous.rows.values()
                     if self._retriable(row) and (selected is None or row.path in selected)]
            if not paths:
                raise HTTPException(400, "没有可单独复扫的影视文件。可重新预检整个目录。")
            job = Report(uuid4().hex, previous.directory, previous.target, timestamp(), mode="retry",
                         total=len(paths), rows=previous.rows.copy())
            return self._launch(job, root, paths)

    def test_words(self, payload: WordsTestRequest):
        with self._lock:
            self._require_idle()
            report = self._require_report(payload.report_id)
            row = report.rows.get(payload.path)
            if row is None or not self._retriable(row):
                raise HTTPException(400, "请选择当前报告中的待处理文件。")
            root = self._path(report.directory)
            target = report.target
            self._testing = True
        try:
            words = [line for line in payload.custom_words.strip().splitlines() if line.strip()]
            result, parsed = preview_with_words(root, payload.path, target, words)
            if result.status == "passed" and result.target:
                target_key = os.path.normpath(result.target)
                result.target_conflict = any(
                    other.path != result.path and other.status == "passed" and other.target
                    and os.path.normpath(other.target) == target_key for other in report.rows.values()
                )
            return {"result": {**asdict(result), "display_status": result.display_status}, "parsed": parsed}
        except Exception as error:
            logger.exception("预检识别词测试失败：%s", payload.path)
            raise HTTPException(500, "测试识别词时发生异常，请重试或查看插件日志。") from error
        finally:
            with self._lock:
                if (chain := _PreviewChain.get_existing_instance()) is not None:
                    _PreviewChain.release_existing_instance(chain)
                self._testing = False

    def cancel(self, payload: ReportRequest):
        with self._lock:
            job = self._require_report(payload.report_id)
            if job.status == "running":
                self._cancel.set()
                job.message = "正在停止，当前文件的预览结束后退出。"
            return {"id": job.id}

    def export(self, report_id: str = Query(max_length=32)):
        with self._lock:
            job = self._require_report(report_id)
            rows = [row for row in job.rows.values() if row.display_status in ISSUES]
            return {"filename": f"目录整理预检-{job.started_at[:10]}.csv", "csv": write_csv(rows)}

    def _launch(self, job, root, paths=None):
        self._cancel = Event()
        self._report = job
        self._save(job)
        self._worker = Thread(target=self._run, args=(job, root, paths, self._cancel),
                              name="directory-preflight", daemon=True)
        self._worker.start()
        return {"id": job.id}

    def _finish(self, job, status, message):
        job.status, job.message, job.finished_at = status, message, timestamp()
        self._save(job)

    def _run(self, job, root, paths, cancel):
        targets = defaultdict(set)
        def target_key(row):
            return os.path.normpath(row.target) if row.status == "passed" and row.target else None

        for row in job.rows.values():
            if key := target_key(row):
                targets[key].add(row.path)
        status, message = "complete", ""
        try:
            extensions = media_extensions()
            entries = paths if paths is not None else walk_entries(root, cancel.is_set)
            for index, entry in enumerate(entries):
                if cancel.is_set():
                    break
                if index >= LIMIT:
                    status, message = "limited", f"已达到本轮 {LIMIT} 个目录项上限，请选择更小的子目录预检。"
                    break
                if entry is None:
                    continue
                with self._lock:
                    if cancel.is_set():
                        break
                    job.discovered += 1
                try:
                    row = entry if isinstance(entry, Row) else preview_file(root, entry, job.target, extensions)
                except Exception:
                    logger.exception("目录预检文件失败：%s", entry)
                    row = Row(entry, "service", "宿主预览发生异常，请重试或查看插件日志。")
                with self._lock:
                    if job.status != "running":
                        return
                    old = job.rows.get(row.path)
                    job.rows[row.path] = row
                    if old and (key := target_key(old)):
                        targets[key].discard(old.path)
                        if len(targets[key]) == 1:
                            job.rows[next(iter(targets[key]))].target_conflict = False
                    if key := target_key(row):
                        targets[key].add(row.path)
                        row.target_conflict = len(targets[key]) > 1
                        if len(targets[key]) == 2:
                            for path in targets[key]:
                                job.rows[path].target_conflict = True
                    job.processed += 1
                    if job.processed % 100 == 0:
                        self._save(job)
        except Exception:
            logger.exception("目录预检任务中断")
            status, message = "failed", "任务异常中断，已保留完成的结果。请查看插件日志。"
        finally:
            with self._lock:
                if job.status == "running":
                    if cancel.is_set():
                        status, message = "cancelled", "已停止预检，保留完成的结果。"
                    self._finish(job, status, message)
                    logger.info("目录预检结束，状态 %s，已处理 %s 项", status, job.processed)
            if (chain := _PreviewChain.get_existing_instance()) is not None:
                _PreviewChain.release_existing_instance(chain)

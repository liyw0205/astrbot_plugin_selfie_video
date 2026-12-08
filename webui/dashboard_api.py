"""Expose the same management operations through AstrBot's authenticated bridge."""

from __future__ import annotations

import asyncio
import base64
import os
from typing import Any
from urllib.parse import quote

from ..core.backup import VideoBackupError
from ..core.constants import PLUGIN_NAME
from .server import VideoWebServer

try:
    from astrbot.api.web import error_response, file_response, json_response, request
except ImportError:
    error_response = file_response = json_response = request = None


class SelfieVideoDashboardAPI:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.server = VideoWebServer(plugin)

    @staticmethod
    def _ok(data: Any):
        return json_response({"data": {"success": True, "data": data}})

    @staticmethod
    def _fail(message: str, status: int = 400):
        return error_response(message, status_code=status)

    def _authorized(self) -> bool:
        return bool(getattr(request, "username", None)) and getattr(request, "plugin_name", None) == PLUGIN_NAME

    def register(self) -> bool:
        register = getattr(getattr(self.plugin, "context", None), "register_web_api", None)
        if not callable(register) or request is None:
            return False
        entries = [
            ("config", ["GET", "POST", "PUT"], "/api/config"),
            ("health", ["GET"], "/api/health"),
            ("capabilities", ["GET"], "/api/capabilities"),
            ("jobs", ["GET"], "/api/jobs"),
            ("jobs/<job_id>/cancel", ["POST"], "/api/jobs/<job_id>/cancel"),
            ("jobs/<job_id>/retry", ["POST"], "/api/jobs/<job_id>/retry"),
            ("probe", ["POST"], "/api/probe"),
            ("refresh-video-models", ["POST"], "/api/refresh-video-models"),
            ("test", ["POST"], "/api/test"),
            ("backups", ["GET", "POST"], "/api/backups"),
            ("backups/<backup_id>/delete", ["POST"], "/api/backups/<backup_id>"),
            ("backups/<backup_id>/restore", ["POST"], "/api/backups/<backup_id>/restore"),
        ]
        for endpoint, methods, flask_path in entries:
            handler = self._json_handler(endpoint, flask_path)
            for prefix in ("", "page/"):
                register(f"/{PLUGIN_NAME}/{prefix}{endpoint}", handler, methods, "Selfie Video management")
        for endpoint, handler in (
            ("media/<job_id>", self.media),
            ("media/<job_id>/chunk", self.media_chunk),
            ("backups/<backup_id>/download", self.backup_download),
            ("backups/upload/restore", self.backup_upload),
        ):
            for prefix in ("", "page/"):
                register(f"/{PLUGIN_NAME}/{prefix}{endpoint}", handler, ["POST"] if endpoint.endswith("upload/restore") else ["GET"], "Selfie Video protected file")
        return True

    def _json_handler(self, endpoint: str, flask_path: str):
        async def handler(**values):
            if not self._authorized():
                return self._fail("需要 AstrBot 管理员认证。", 401)
            method = str(request.method).upper()
            if endpoint == "config" and method == "POST":
                method = "PUT"
            if endpoint.endswith("/delete"):
                method = "DELETE"
            payload = await request.json(default=None) if method in {"POST", "PUT"} else None
            query = dict(request.query.items())
            path = flask_path
            for name, value in values.items():
                path = path.replace(f"<{name}>", quote(str(value), safe=""))
            data, status = await asyncio.to_thread(self.server.dispatch_dashboard, method, path, payload=payload, query=query)
            if status >= 400:
                return self._fail((data or {}).get("error") or "管理操作失败。", status)
            return self._ok(data)
        return handler

    def _video_path(self, job_id: str) -> str:
        row = self.plugin.store.get(job_id)
        return self.server._media_path(row) if row and row.get("status") == "succeeded" else ""

    async def media(self, job_id: str):
        if not self._authorized():
            return self._fail("需要 AstrBot 管理员认证。", 401)
        path = await asyncio.to_thread(self._video_path, job_id)
        if not path:
            return self._fail("视频文件不存在。", 404)
        return file_response(path, filename=os.path.basename(path), content_type="video/mp4", headers={"Cache-Control": "no-store"})

    async def media_chunk(self, job_id: str):
        if not self._authorized():
            return self._fail("需要 AstrBot 管理员认证。", 401)
        try:
            offset = int(request.query.get("offset", 0))
            limit = int(request.query.get("limit", 1024 * 1024))
            if offset < 0 or not 1 <= limit <= 1024 * 1024:
                raise ValueError
        except (TypeError, ValueError):
            return self._fail("视频分块范围无效。")
        def read():
            path = self._video_path(job_id)
            if not path:
                return None
            with open(path, "rb") as handle:
                total = os.fstat(handle.fileno()).st_size
                if offset > total:
                    raise ValueError
                handle.seek(offset)
                raw = handle.read(limit)
            return {"offset": offset, "total": total, "base64": base64.b64encode(raw).decode("ascii")}
        try:
            result = await asyncio.to_thread(read)
        except ValueError:
            return self._fail("视频分块范围无效。")
        except OSError:
            return self._fail("视频文件不存在。", 404)
        return self._ok(result) if result is not None else self._fail("视频文件不存在。", 404)

    async def backup_download(self, backup_id: str):
        if not self._authorized():
            return self._fail("需要 AstrBot 管理员认证。", 401)
        try:
            path = await asyncio.to_thread(self.plugin.video_backup.backup_path, backup_id)
        except VideoBackupError as exc:
            return self._fail(str(exc), 404)
        return file_response(path, filename=path.name, content_type="application/zip", headers={"Cache-Control": "no-store"})

    async def backup_upload(self):
        if not self._authorized():
            return self._fail("需要 AstrBot 管理员认证。", 401)
        uploaded = (await request.files()).get("file")
        if uploaded is None:
            return self._fail("请选择视频备份 ZIP 文件。")
        try:
            result = await asyncio.to_thread(self.plugin.prepare_video_backup_restore, upload=uploaded.file)
        except (VideoBackupError, OSError) as exc:
            return self._fail(str(exc))
        return self._ok({"ok": True, "restore": result})

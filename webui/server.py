"""Authenticated Flask management API for channels, jobs, and MP4 results."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import hmac
import math
import os
import sqlite3
import threading
import time
from typing import Any, Dict
from urllib.parse import urlsplit

from flask import Flask, jsonify, request, send_file
from werkzeug.serving import BaseWSGIServer, make_server

from ..core.backup import MAX_ARCHIVE_BYTES, VideoBackupError
from ..core.config import build_video_targets, canonical_video_priority, normalize_config, ordered_video_candidates
from ..core.constants import PLUGIN_VERSION
from ..generation.video import (
    VideoGenerateRequest,
    VideoGenerationError,
    VideoTarget,
    build_create_payload,
    normalize_video_provider_type,
    probe_video_model,
    refresh_video_models,
    video_model_capabilities,
)


class VideoWebServer:
    def __init__(self, plugin: Any) -> None:
        self.plugin = plugin
        self.app = Flask(__name__)
        self.app.config["MAX_CONTENT_LENGTH"] = MAX_ARCHIVE_BYTES + 1024 * 1024
        self._server: BaseWSGIServer | None = None
        self._thread: threading.Thread | None = None
        self._dashboard_auth_marker = object()
        self._settings_lock = getattr(plugin, "_config_lock", threading.RLock())
        self._register_routes()

    def _token(self) -> str:
        return str(self.plugin.get_settings_snapshot().get("web", {}).get("token") or "")

    def _authorized(self) -> bool:
        if request.environ.get("selfie_video.dashboard_auth") is self._dashboard_auth_marker:
            return True
        expected = self._token()
        supplied = str(request.headers.get("Authorization") or "")
        if supplied.lower().startswith("bearer "):
            supplied = supplied[7:].strip()
        else:
            supplied = str(request.headers.get("X-Web-Token") or "")
        return bool(expected) and hmac.compare_digest(expected, supplied)

    def dispatch_dashboard(self, method: str, path: str, *, payload: Any = None, query: Any = None):
        with self.app.test_request_context(
            path, method=method, json=payload, query_string=query,
            environ_overrides={"selfie_video.dashboard_auth": self._dashboard_auth_marker},
        ):
            response = self.app.full_dispatch_request()
            try:
                return response.get_json(), response.status_code
            finally:
                response.close()

    def _require_auth(self):
        if not self._authorized():
            return jsonify({"error": "需要有效的 Web Token。"}), 401
        return None

    def _media_path(self, row: Dict[str, Any]) -> str:
        raw_path = str(row.get("video_path") or "")
        if not raw_path:
            return ""
        path = os.path.realpath(raw_path)
        root = os.path.realpath(self.plugin.video_dir)
        try:
            if os.path.commonpath([root, path]) != root:
                return ""
        except ValueError:
            return ""
        return path if os.path.isfile(path) else ""

    @staticmethod
    def _masked_settings(settings: Dict[str, Any]) -> Dict[str, Any]:
        result = copy.deepcopy(settings)
        for channel in result.get("video_channels", []):
            if not isinstance(channel, dict):
                continue
            if not channel.get("channel_id"):
                name = str(channel.get("name") or "")
                channel["channel_id"] = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
            keys = channel.pop("api_keys", []) or []
            legacy_key = channel.pop("apiKey", "")
            key = str(channel.pop("api_key", "") or legacy_key or "")
            channel["has_api_key"] = bool(keys or key)
            channel["api_key"] = ""
            channel["api_keys"] = []
        result.get("web", {}).pop("token", None)
        return result

    def _merge_channel_keys(self, incoming: Any, previous: Any) -> list[dict[str, Any]]:
        if not isinstance(incoming, list) or len(incoming) > 50:
            raise ValueError("视频渠道必须是最多 50 项的数组。")
        previous_rows = {}
        for item in previous:
            if not isinstance(item, dict):
                continue
            name = str(item.get("name") or "").strip()
            channel_id = str(item.get("channel_id") or "").strip()
            if not channel_id and name:
                channel_id = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
            if channel_id:
                previous_rows[channel_id] = item
            if name:
                previous_rows[f"name:{name}"] = item
        merged: list[dict[str, Any]] = []
        names: set[str] = set()
        channel_ids: set[str] = set()
        for item in incoming:
            if not isinstance(item, dict):
                raise ValueError("渠道配置项必须是对象。")
            row = dict(item)
            name = str(row.get("name") or "").strip()
            if not name or name in names:
                raise ValueError("每个渠道都需要唯一名称。")
            if len(name) > 80:
                raise ValueError("渠道名称不能超过 80 个字符。")
            names.add(name)
            channel_id = str(row.get("channel_id") or "").strip()
            if not channel_id:
                channel_id = hashlib.sha256(name.encode("utf-8")).hexdigest()[:16]
            if channel_id in channel_ids:
                raise ValueError("渠道标识必须唯一。")
            channel_ids.add(channel_id)
            row["channel_id"] = channel_id
            provider = str(row.get("provider_type") or "").strip().lower()
            if provider not in {"agnes", "openai_video"}:
                raise ValueError(f"渠道 {name} 的 provider_type 只能是 agnes 或 openai_video。")
            base_url = str(row.get("base_url") or "").strip()
            parsed_base = urlsplit(base_url)
            if parsed_base.scheme not in {"https", "http"} or not parsed_base.netloc:
                raise ValueError(f"渠道 {name} 的 Base URL 必须以 http:// 或 https:// 开头。")
            models = row.get("models") or row.get("enabled_models") or row.get("model")
            model_names = (
                [str(value).strip() for value in models if str(value).strip()]
                if isinstance(models, list)
                else [value.strip() for value in str(models or "").replace(",", "\n").splitlines() if value.strip()]
            )
            if "enabled_models" not in row:
                row["enabled_models"] = model_names[:]
            if not row["enabled_models"]:
                row["enabled"] = False
            if len(set(model_names)) != len(model_names):
                raise ValueError(f"渠道 {name} 的模型名不能重复。")
            if len(model_names) > 5000 or any(len(model) > 256 for model in model_names):
                raise ValueError(f"渠道 {name} 的模型配置超过大小限制。")
            if "enabled_models" in row:
                if not isinstance(row["enabled_models"], list) or any(model not in model_names for model in row["enabled_models"]):
                    raise ValueError(f"渠道 {name} 的启用模型必须属于已配置模型列表。")
            row["models"] = model_names
            cache = row.get("models_cache", [])
            if not isinstance(cache, list) or len(cache) > 5000 or any(not isinstance(model, str) or not model.strip() or len(model) > 256 or "\n" in model or "\r" in model for model in cache):
                raise ValueError(f"渠道 {name} 的模型缓存必须是最多 5000 项的模型名列表。")
            row["models_cache"] = list(dict.fromkeys(model.strip() for model in cache))
            timestamp = row.get("models_cache_updated_at", 0)
            if isinstance(timestamp, bool) or not isinstance(timestamp, (int, float)) or not math.isfinite(timestamp) or timestamp < 0:
                raise ValueError(f"渠道 {name} 的模型缓存时间无效。")
            for field in ("model_extra", "extra_body"):
                if field in row and not isinstance(row[field], dict):
                    raise ValueError(f"渠道 {name} 的 {field} 必须是 JSON 对象。")
            overrides = row.get("model_provider_types") or {}
            if not isinstance(overrides, dict):
                raise ValueError(f"渠道 {name} 的逐模型协议覆盖必须是 JSON 对象。")
            for model_name, model_provider in overrides.items():
                if str(model_name) not in model_names or not normalize_video_provider_type(model_provider):
                    raise ValueError(f"渠道 {name} 的逐模型协议覆盖包含未知模型或协议。")
            supplied_key = str(row.get("api_key") or "").strip()
            supplied_keys = row.get("api_keys") if isinstance(row.get("api_keys"), list) else []
            if not supplied_key and not supplied_keys:
                copy_from = row.get("copy_from_channel_id")
                if copy_from and copy_from not in previous_rows:
                    raise ValueError("要复制的渠道不存在。")
                old = (previous_rows.get(copy_from) if copy_from else previous_rows.get(channel_id) or previous_rows.get(f"name:{name}")) or {}
                row["api_key"] = old.get("api_key") or old.get("apiKey") or ""
                row["api_keys"] = old.get("api_keys") or []
            else:
                row["api_key"] = supplied_key
                row["api_keys"] = supplied_keys if supplied_keys else ([supplied_key] if supplied_key else [])
            if row.get("enabled", True) and not row.get("api_key") and not row.get("api_keys"):
                raise ValueError(f"渠道 {name} 尚未配置 API Key。")
            row.pop("has_api_key", None)
            row.pop("apiKey", None)
            row.pop("copy_from_channel_id", None)
            merged.append(row)
        return merged

    def _register_routes(self) -> None:
        @self.app.before_request
        def preflight():
            if request.method == "OPTIONS":
                return "", 204
            return None

        @self.app.after_request
        def cors(response):
            if request.path.startswith("/api/"):
                response.headers["Cache-Control"] = "no-store"
            origin = str(request.headers.get("Origin") or "")
            parsed_origin = urlsplit(origin)
            if parsed_origin.scheme in {"http", "https"} and parsed_origin.netloc:
                response.headers["Access-Control-Allow-Origin"] = origin
                response.headers["Access-Control-Allow-Methods"] = "GET, PUT, POST, DELETE, OPTIONS"
                response.headers["Access-Control-Allow-Headers"] = "Authorization, Content-Type, X-Web-Token"
                response.headers["Vary"] = "Origin"
            return response

        @self.app.errorhandler(413)
        def request_too_large(_error):
            return jsonify({"error": "上传备份超过 2 GiB 限制。"}), 413

        @self.app.get("/")
        def index():
            path = os.path.join(self.plugin.plugin_root, "pages", "dashboard", "index.html")
            return send_file(path)

        @self.app.get("/api/plugin/page/bridge-sdk.js")
        def bridge_sdk_fallback():
            # AstrBot serves its own SDK; standalone mode must not create a bridge.
            return "/* Standalone dashboard: no parent bridge. */\n", 200, {"Content-Type": "application/javascript; charset=utf-8"}

        @self.app.get("/api/health")
        def get_health():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            settings = self.plugin.get_settings_snapshot()
            targets = build_video_targets(settings)
            loop = getattr(self.plugin, "_loop", None)
            if self.plugin.video_backup.restore_pending:
                status = "restore_pending"
            elif settings.get("video", {}).get("enable") is False:
                status = "disabled"
            else:
                status = "ready" if loop and loop.is_running() else "starting"
            return jsonify({
                "version": PLUGIN_VERSION,
                "status": status,
                "enabled_channels": sum(channel.get("enabled") is not False for channel in settings.get("video_channels", [])),
                "enabled_models": len(targets),
                "candidate_models": len(ordered_video_candidates(settings)),
                "model_call_mode": settings.get("video_model_call_mode", "sequence"),
                "jobs": self.plugin.store.status_counts(),
            })

        @self.app.get("/api/config")
        def get_config():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            return jsonify(self._masked_settings(self.plugin.get_settings_snapshot()))

        @self.app.get("/api/capabilities")
        def get_capabilities():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            return jsonify({"targets": [
                video_model_capabilities(target)
                for target in build_video_targets(self.plugin.get_settings_snapshot())
            ]})

        @self.app.post("/api/refresh-video-models")
        def refresh_channel_models():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict) or not isinstance(payload.get("channel"), dict):
                return jsonify({"error": "需要 channel 配置对象。"}), 400
            channel = dict(payload["channel"])
            # Inventory also works before the user has selected any model.
            channel.update(models=["__catalog__"], enabled_models=["__catalog__"], enabled=True, model_provider_types={})
            try:
                channel = self._merge_channel_keys([channel], self.plugin.get_settings_snapshot().get("video_channels", []))[0]
                target = VideoTarget(
                    channel_name=channel["name"], provider_type=channel["provider_type"],
                    base_url=channel["base_url"], api_key=channel.get("api_key", ""),
                    api_keys=channel.get("api_keys", []), model="", proxy=channel.get("proxy", ""),
                )
                models = asyncio.run(refresh_video_models(target))
            except (TypeError, ValueError) as exc:
                return jsonify({"error": str(exc)}), 400
            except VideoGenerationError as exc:
                return jsonify({"error": str(exc)}), 502
            return jsonify({"models": models, "updated_at": time.time()})

        @self.app.put("/api/config")
        def put_config():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            incoming = request.get_json(silent=True)
            if not isinstance(incoming, dict):
                return jsonify({"error": "请求体必须是 JSON 对象。"}), 400
            try:
                with self._settings_lock:
                    current = self.plugin.get_settings_snapshot()
                    channels = self._merge_channel_keys(
                        incoming.get("video_channels", current.get("video_channels", [])),
                        current.get("video_channels", []),
                    )
                    mode = incoming.get("video_model_call_mode", current.get("video_model_call_mode", "sequence"))
                    if mode not in {"sequence", "random", "fixed"}:
                        raise ValueError("模型调用模式只能是 sequence、random 或 fixed。")
                    priority = canonical_video_priority(
                        incoming.get("enabled_video_model_priority", current.get("enabled_video_model_priority", [])),
                        channels, self._masked_settings(current)["video_channels"],
                        strict="enabled_video_model_priority" in incoming,
                    )
                    updated = normalize_config({
                        **current,
                        "video": {**current.get("video", {}), **(incoming.get("video") or {})},
                        "video_channels": channels,
                        "enabled_video_model_priority": priority,
                        "video_model_call_mode": mode,
                        "permission": {**current.get("permission", {}), **(incoming.get("permission") or {})},
                    })
                    self.plugin.replace_settings(updated)
            except (TypeError, ValueError) as exc:
                return jsonify({"error": str(exc)}), 400
            return jsonify({"ok": True, "config": self._masked_settings(self.plugin.get_settings_snapshot())})

        @self.app.get("/api/jobs")
        def get_jobs():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            status = str(request.args.get("status") or "").strip().lower()
            if status not in {"queued", "running", "succeeded", "failed", "cancelled"}:
                status = ""
            try:
                limit = max(1, min(200, int(request.args.get("limit", 100))))
                offset = max(0, int(request.args.get("offset", 0)))
            except (TypeError, ValueError):
                return jsonify({"error": "limit 和 offset 必须为整数。"}), 400
            rows = self.plugin.store.list_jobs(
                status=status,
                search=str(request.args.get("q") or ""),
                limit=limit,
                offset=offset,
            )
            for row in rows:
                row["media_available"] = bool(self._media_path(row))
                row.pop("video_path", None)
                row.pop("video_url", None)
                row.pop("request_json", None)
            return jsonify({"jobs": rows, "limit": limit, "offset": offset})

        @self.app.post("/api/jobs/<job_id>/cancel")
        def cancel_job(job_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            if not self.plugin.cancel_job(job_id.upper()):
                return jsonify({"error": "任务不存在或已结束。"}), 404
            return jsonify({"ok": True, "job_id": job_id.upper()})

        @self.app.post("/api/jobs/<job_id>/retry")
        def retry_job(job_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            try:
                new_id = self.plugin.retry_job(job_id.upper(), owner_id=None)
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400
            except RuntimeError as exc:
                return jsonify({"error": str(exc)}), 503
            return jsonify({"ok": True, "job_id": new_id}), 202

        @self.app.get("/api/media/<job_id>")
        def get_media(job_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            row = self.plugin.store.get(job_id)
            if not row or row.get("status") != "succeeded":
                return jsonify({"error": "视频记录不存在。"}), 404
            path = self._media_path(row)
            if not path:
                return jsonify({"error": "视频文件不存在。"}), 404
            download = request.args.get("download") == "1"
            return send_file(
                path,
                mimetype="video/mp4",
                as_attachment=download,
                download_name=os.path.basename(path),
            )

        @self.app.get("/api/backups")
        def list_backups():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            return jsonify({
                "items": self.plugin.video_backup.list_backups(),
                "max": 5,
                "restore_pending": self.plugin.video_backup.restore_pending,
            })

        @self.app.post("/api/backups")
        def create_backup():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            try:
                result = self.plugin.video_backup.create_backup()
            except (VideoBackupError, OSError, sqlite3.Error) as exc:
                return jsonify({"error": str(exc) or "创建视频备份失败。"}), 400
            return jsonify({"ok": True, "backup": result}), 201

        @self.app.get("/api/backups/<backup_id>/download")
        def download_backup(backup_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            try:
                path = self.plugin.video_backup.backup_path(backup_id)
            except VideoBackupError as exc:
                return jsonify({"error": str(exc)}), 404
            return send_file(path, mimetype="application/zip", as_attachment=True, download_name=path.name)

        @self.app.delete("/api/backups/<backup_id>")
        def delete_backup(backup_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            try:
                self.plugin.video_backup.delete_backup(backup_id)
            except VideoBackupError as exc:
                return jsonify({"error": str(exc)}), 404
            return jsonify({"ok": True})

        @self.app.post("/api/backups/<backup_id>/restore")
        def restore_backup(backup_id: str):
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            try:
                result = self.plugin.prepare_video_backup_restore(backup_id=backup_id)
            except (VideoBackupError, OSError, sqlite3.Error) as exc:
                return jsonify({"error": str(exc)}), 409
            return jsonify({"ok": True, "restore": result}), 202

        @self.app.post("/api/backups/upload/restore")
        def restore_uploaded_backup():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            uploaded = request.files.get("file")
            if uploaded is None:
                return jsonify({"error": "请选择视频备份 ZIP 文件。"}), 400
            try:
                result = self.plugin.prepare_video_backup_restore(upload=uploaded.stream)
            except (VideoBackupError, OSError, sqlite3.Error) as exc:
                return jsonify({"error": str(exc)}), 400
            return jsonify({"ok": True, "restore": result}), 202

        @self.app.post("/api/probe")
        def probe_channel():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "请求体必须是 JSON 对象。"}), 400
            channel_name = str(payload.get("channel_name") or "").strip()
            model = str(payload.get("model") or "").strip()
            if not channel_name or not model:
                return jsonify({"error": "请选择渠道和模型。"}), 400
            target = next(
                (item for item in build_video_targets(self.plugin.get_settings_snapshot())
                 if item.channel_name == channel_name and item.model == model),
                None,
            )
            if not target:
                return jsonify({"error": "没有找到所选启用渠道和模型。"}), 404
            try:
                result = asyncio.run(probe_video_model(target))
            except VideoGenerationError as exc:
                return jsonify({"error": str(exc)}), 502
            return jsonify(result)

        @self.app.post("/api/test")
        def test_channel():
            unauthorized = self._require_auth()
            if unauthorized:
                return unauthorized
            payload = request.get_json(silent=True)
            if not isinstance(payload, dict):
                return jsonify({"error": "请求体必须是 JSON 对象。"}), 400
            channel_name = str(payload.get("channel_name") or "").strip()
            model = str(payload.get("model") or "").strip()
            prompt = str(payload.get("prompt") or "").strip()
            if not prompt:
                return jsonify({"error": "测试提示词不能为空。"}), 400
            if len(prompt) > 4000:
                return jsonify({"error": "测试提示词不能超过 4000 个字符。"}), 400
            settings = self.plugin.get_settings_snapshot()
            if not settings.get("video", {}).get("enable", True):
                return jsonify({"error": "视频生成当前已关闭。"}), 409
            target = next(
                (item for item in build_video_targets(settings)
                 if item.channel_name == channel_name and (not model or item.model == model)),
                None,
            )
            if not target:
                return jsonify({"error": "没有找到所选启用渠道和模型。"}), 404
            try:
                duration = int(payload.get("duration") or 5)
            except (TypeError, ValueError):
                return jsonify({"error": "视频时长必须为整数。"}), 400
            duration = max(1, min(60, duration))
            extra = payload.get("extra", {})
            if not isinstance(extra, dict):
                return jsonify({"error": "视频扩展参数必须是 JSON 对象。"}), 400
            try:
                request_data = VideoGenerateRequest(
                    prompt=prompt,
                    duration=duration,
                    size=str(payload.get("size") or ""),
                    first_frame=str(payload.get("first_frame") or ""),
                    extra=extra,
                )
                build_create_payload(target, request_data)
                job_id = self.plugin.submit_job("web-admin", request_data, [target])
            except VideoGenerationError as exc:
                return jsonify({"error": str(exc), "stage": exc.stage}), 400
            except (RuntimeError, ValueError) as exc:
                return jsonify({"error": str(exc)}), 503
            return jsonify({"ok": True, "job_id": job_id}), 202

    def start(self, host: str, port: int) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._server = make_server(host, int(port), self.app, threaded=True)
        self._thread = threading.Thread(target=self._server.serve_forever, name="selfie-video-web", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server = None
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3)
        self._thread = None

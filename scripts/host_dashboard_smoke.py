"""Smoke-test the isolated plugin against an installed AstrBot Web API runtime."""

from __future__ import annotations

import asyncio
import base64
import json
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.responses import FileResponse
from flask import Flask, jsonify, request as flask_request
from starlette.requests import Request
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot.dashboard.api.plugins import _call_plugin_extension
from astrbot_plugin_selfie_video import main as plugin_module
from astrbot_plugin_selfie_video.core.config import normalize_config
from astrbot_plugin_selfie_video.core.constants import PLUGIN_NAME


async def smoke():
    clip = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128
    upstream = Flask("host-agnes-fixture")

    @upstream.post("/v1/videos")
    def create():
        assert flask_request.json["mode"] == "text"
        return jsonify({"video_id": "host-fixture", "status": "queued"})

    @upstream.get("/agnesapi")
    def poll():
        return jsonify({"status": "completed", "metadata": {"url": f"{flask_request.host_url}clip.mp4"}})

    @upstream.get("/clip.mp4")
    def download():
        return clip, 200, {"Content-Type": "video/mp4"}

    fixture = make_server("127.0.0.1", 0, upstream, threaded=True)
    thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    thread.start()
    with tempfile.TemporaryDirectory(prefix="selfie-video-host-data-") as directory:
        plugin_module.get_astrbot_data_path = lambda: directory
        plugin = plugin_module.SelfieVideoPlugin(None)
        context = SimpleNamespace(registered_web_apis=[])
        context.register_web_api = lambda *entry: context.registered_web_apis.append(entry)
        plugin.context = context
        assert plugin.dashboard_api.register()
        plugin.replace_settings(normalize_config({
            "web": {"enable": False, "token": ""},
            "video": {"poll_interval": 1, "user_cooldown_seconds": 0},
            "video_channels": [{
                "name": "host-fixture", "provider_type": "agnes", "api_key": "offline-host-key",
                "base_url": f"http://127.0.0.1:{fixture.server_port}/v1", "model": "agnes-video-2.5",
            }],
        }))
        app = FastAPI()
        app.state.core_lifecycle = SimpleNamespace(star_context=context)

        async def call(endpoint, *, method="GET", payload=None, query="", username="admin"):
            raw = json.dumps(payload).encode() if payload is not None else b""
            async def receive():
                return {"type": "http.request", "body": raw, "more_body": False}
            request = Request({
                "type": "http", "http_version": "1.1", "method": method,
                "scheme": "http", "path": f"/api/v1/plugins/extensions/{PLUGIN_NAME}/{endpoint}",
                "query_string": query.encode(), "headers": [(b"content-type", b"application/json")],
                "client": ("127.0.0.1", 1), "server": ("127.0.0.1", 2), "app": app,
            }, receive=receive)
            return await _call_plugin_extension(f"{PLUGIN_NAME}/{endpoint}", request, username)

        def data(response):
            assert response.status_code < 400, response.body.decode()
            return json.loads(response.body)["data"]["data"]

        try:
            await plugin.initialize()
            config = data(await call("config"))
            assert "offline-host-key" not in str(config)
            assert (await call("config", username="")).status_code == 401
            assert data(await call("capabilities"))["targets"][0]["family"] == "v25"
            saved = data(await call("config", method="POST", payload={"video_channels": config["video_channels"]}))
            assert saved["ok"]
            assert plugin.settings["video_channels"][0]["api_key"] == "offline-host-key"
            created = data(await call("test", method="POST", payload={"channel_name": "host-fixture", "prompt": "pan", "extra": {"mode": "text"}}))
            job_id = created["job_id"]
            for _ in range(100):
                row = plugin.store.get(job_id)
                if row["status"] not in {"queued", "running"}:
                    break
                await asyncio.sleep(0.1)
            assert row["status"] == "succeeded", row["error"]
            media = await call(f"media/{job_id}")
            assert isinstance(media, FileResponse)
            assert Path(media.path).read_bytes() == clip
            chunk = data(await call(f"media/{job_id}/chunk"))
            assert base64.b64decode(chunk["base64"]) == clip
            assert "offline-host-key" not in str(chunk) and directory not in str(chunk)
            backup = data(await call("backups", method="POST", payload={}))
            assert isinstance(await call(f"backups/{backup['backup']['id']}/download"), FileResponse)
            print(json.dumps({"host_routes": len(context.registered_web_apis), "generation": "succeeded", "media": "protected", "backup": "protected", "web_listener": "disabled"}), flush=True)
        finally:
            await plugin.terminate()
            fixture.shutdown()
            fixture.server_close()
            thread.join(timeout=3)


if __name__ == "__main__":
    asyncio.run(smoke())

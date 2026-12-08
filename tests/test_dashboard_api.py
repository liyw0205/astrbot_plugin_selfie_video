import asyncio
import base64
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.core.constants import PLUGIN_NAME
from astrbot_plugin_selfie_video.webui import dashboard_api as module
from astrbot_plugin_selfie_video.webui.dashboard_api import SelfieVideoDashboardAPI
from test_web_api import FakePlugin


class HostRequest:
    username = "admin"
    plugin_name = PLUGIN_NAME
    method = "GET"
    query = {}
    payload = None

    async def json(self, default=None):
        return self.payload


@pytest.fixture
def host(tmp_path, monkeypatch):
    request = HostRequest()
    monkeypatch.setattr(module, "request", request)
    monkeypatch.setattr(module, "json_response", lambda data: data)
    monkeypatch.setattr(module, "error_response", lambda message, status_code=400: {"error": message, "status": status_code})
    monkeypatch.setattr(module, "file_response", lambda path, **kwargs: {"path": str(path), **kwargs})
    plugin = FakePlugin(tmp_path)
    api = SelfieVideoDashboardAPI(plugin)
    return api, plugin, request


def test_registered_bridge_routes_cover_common_management_and_files(host):
    api, plugin, _ = host
    calls = []

    class Context:
        def register_web_api(self, *entry):
            calls.append(entry)

    plugin.context = Context()
    assert api.register() is True
    routes = {row[0]: row for row in calls}
    for endpoint in ("config", "health", "test", "capabilities", "refresh-video-models", "jobs", "jobs/<job_id>/retry", "media/<job_id>/chunk", "backups/upload/restore"):
        assert f"/{PLUGIN_NAME}/{endpoint}" in routes
        assert f"/{PLUGIN_NAME}/page/{endpoint}" in routes


def test_dashboard_config_reuses_masking_and_preserves_keys_with_web_disabled(host):
    api, plugin, request = host
    plugin.settings["web"] = {"enable": False, "token": ""}
    handler = api._json_handler("config", "/api/config")
    result = asyncio.run(handler())["data"]["data"]
    assert "test-api-key" not in str(result)
    request.method = "POST"
    request.payload = {"video_channels": result["video_channels"], "video": {"default_duration": 7}}
    saved = asyncio.run(handler())
    assert saved["data"]["success"] is True
    assert plugin.settings["video_channels"][0]["api_key"] == "test-api-key"
    assert plugin.settings["video"]["default_duration"] == 7
    assert api.server.app.test_client().get("/api/config").status_code == 401
    assert api.server.app.test_client().get("/api/config", headers={"selfie_video.dashboard_auth": "true"}).status_code == 401


def test_dashboard_health_works_without_web_listener_or_token(host):
    api, plugin, request = host
    plugin.settings["web"] = {"enable": False, "token": ""}
    handler = api._json_handler("health", "/api/health")
    health = asyncio.run(handler())["data"]["data"]
    assert health["enabled_channels"] == 1
    assert health["jobs"]["total"] == 1
    request.username = None
    assert asyncio.run(handler())["status"] == 401


def test_dashboard_inventory_uses_host_auth_and_saved_credentials_without_web_token(host, monkeypatch):
    api, plugin, request = host
    from astrbot_plugin_selfie_video.webui import server
    captured = []
    async def refresh(target):
        captured.append(target)
        return ["catalog-fixture"]
    monkeypatch.setattr(server, "refresh_video_models", refresh)
    plugin.settings["web"] = {"enable": False, "token": ""}
    config = asyncio.run(api._json_handler("config", "/api/config")())["data"]["data"]
    request.method = "POST"
    request.payload = {"channel": config["video_channels"][0]}
    handler = api._json_handler("refresh-video-models", "/api/refresh-video-models")
    result = asyncio.run(handler())["data"]["data"]
    assert result["models"] == ["catalog-fixture"]
    assert captured[0].api_key == "test-api-key"
    assert "test-api-key" not in str(result)
    request.username = None
    assert asyncio.run(handler())["status"] == 401
    assert len(captured) == 1


@pytest.mark.parametrize("username,plugin_name", [(None, PLUGIN_NAME), ("admin", "different-plugin")])
def test_dashboard_handlers_reject_missing_or_wrong_host_identity(host, username, plugin_name):
    api, _, request = host
    request.username = username
    request.plugin_name = plugin_name
    for function in (api._json_handler("config", "/api/config"), lambda: api.media("A1"), lambda: api.media_chunk("A1")):
        assert asyncio.run(function())["status"] == 401


def test_dashboard_test_passes_extra_options_and_uses_common_validation(host):
    api, plugin, request = host
    plugin.settings["video_channels"][0]["model"] = "agnes-video-2.5"
    request.method = "POST"
    request.payload = {"channel_name": "primary", "model": "agnes-video-2.5", "prompt": "pan", "extra": {"mode": "reference", "images": ["https://cdn.test/image.png"]}}
    result = asyncio.run(api._json_handler("test", "/api/test")())
    assert result["data"]["data"]["job_id"] == "C3"
    assert plugin.submitted[1].extra == request.payload["extra"]
    request.payload["extra"] = {"mode": "reference"}
    assert asyncio.run(api._json_handler("test", "/api/test")())["status"] == 400


def test_dashboard_video_chunks_are_bounded_and_do_not_expose_local_paths(host, tmp_path):
    api, plugin, request = host
    raw = b"\x00\x00\x00\x18ftypmp42" + b"x" * 16384
    video = tmp_path / "clip.mp4"
    video.write_bytes(raw)
    plugin.store.get = lambda _: {"status": "succeeded", "video_path": str(video)}
    chunks = []
    for offset in range(0, len(raw), 4096):
        request.query = {"offset": str(offset), "limit": "4096"}
        result = asyncio.run(api.media_chunk("A1"))["data"]["data"]
        assert result["total"] == len(raw)
        assert result["offset"] == offset
        assert str(tmp_path) not in str(result)
        chunks.append(base64.b64decode(result["base64"]))
    assert b"".join(chunks) == raw
    for query in ({"offset": "-1"}, {"limit": "1048577"}, {"offset": str(len(raw) + 1)}):
        request.query = query
        assert asyncio.run(api.media_chunk("A1"))["status"] == 400


def test_dashboard_media_rejects_paths_outside_managed_directory(host, tmp_path):
    api, plugin, _ = host
    outside = tmp_path.parent / "outside.mp4"
    outside.write_bytes(b"not-a-managed-video")
    plugin.store.get = lambda _: {"status": "succeeded", "video_path": str(outside)}
    assert asyncio.run(api.media("A1"))["status"] == 404
    assert asyncio.run(api.media_chunk("A1"))["status"] == 404

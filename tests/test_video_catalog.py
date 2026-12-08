import asyncio
import sys
from pathlib import Path

import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.core.config import build_video_targets, select_video_targets
from astrbot_plugin_selfie_video.generation.video import VideoGenerationError, VideoTarget, refresh_video_models


@pytest.mark.parametrize("provider", ["agnes", "openai_video"])
@pytest.mark.parametrize("body,expected", [
    ({"data": [{"id": "clip-b"}, {"model": "custom/clip"}, {"name": "chat-a"}, "clip-b", "clip-a"]}, ["clip-b", "custom/clip", "chat-a", "clip-a"]),
    ({"models": []}, []),
    ({"data": {"models": ["nested"]}}, ["nested"]),
    (["plain"], ["plain"]),
])
def test_inventory_keeps_all_ids_and_order_without_creating_tasks(provider, body, expected):
    async def scenario():
        calls = []
        async def catalog(request):
            calls.append((request.method, request.path, request.headers["Authorization"]))
            if request.headers["Authorization"] == "Bearer expired-fixture":
                return web.json_response({"error": "expired"}, status=401)
            return web.json_response(body)
        app = web.Application()
        app.router.add_get("/v1/models", catalog)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        target = VideoTarget("fixture", provider, f"http://127.0.0.1:{port}/v1/videos", "expired-fixture", "", api_keys=["expired-fixture", "catalog-fixture"])
        try:
            result = await refresh_video_models(target)
            assert result == expected
            assert calls == [("GET", "/v1/models", "Bearer expired-fixture"), ("GET", "/v1/models", "Bearer catalog-fixture")]
        finally:
            await runner.cleanup()
    asyncio.run(scenario())


@pytest.mark.parametrize("body", [{"error": "no catalog"}, {"data": [{"error": "not a model"}]}, {"data": ["bad\nname"]}, {"data": [str(index) for index in range(5001)]}])
def test_inventory_rejects_malformed_or_oversized_catalogs(monkeypatch, body):
    from astrbot_plugin_selfie_video.generation import video
    async def catalog(*args, **kwargs):
        return body
    monkeypatch.setattr(video, "_read_video_catalog", catalog)
    with pytest.raises(VideoGenerationError):
        asyncio.run(refresh_video_models(VideoTarget("fixture", "agnes", "https://fixture.invalid/v1", "fixture-key", "")))


def test_inventory_errors_redact_saved_credentials():
    async def scenario():
        async def catalog(request):
            return web.json_response({"error": f"token echo {request.headers['Authorization']}"}, status=403)
        app = web.Application(); app.router.add_get("/v1/models", catalog)
        runner = web.AppRunner(app); await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0); await site.start()
        port = site._server.sockets[0].getsockname()[1]
        try:
            with pytest.raises(VideoGenerationError) as error:
                await refresh_video_models(VideoTarget("fixture", "agnes", f"http://127.0.0.1:{port}", "secret-fixture", ""))
            assert "secret-fixture" not in str(error.value)
            assert "403" in str(error.value)
        finally:
            await runner.cleanup()
    asyncio.run(scenario())


def test_catalog_key_rotation_respects_remaining_deadline(monkeypatch):
    from astrbot_plugin_selfie_video.generation import video
    elapsed = [0]
    timeouts = []
    async def request(*args, **kwargs):
        timeouts.append(kwargs["timeout"])
        if len(timeouts) == 1:
            elapsed[0] = 13
            raise VideoGenerationError("expired", stage="probe", status_code=401)
        return {"data": ["clip"]}
    monkeypatch.setattr(video, "_request_json", request)
    monkeypatch.setattr(video.time, "monotonic", lambda: elapsed[0])
    target = VideoTarget("fixture", "agnes", "https://fixture.invalid/v1", "", "", api_keys=["first", "second"])
    assert asyncio.run(video._read_video_catalog(target)) == {"data": ["clip"]}
    assert timeouts == [12, 5]


def test_priority_restricts_automatic_candidates_but_not_explicit_inventory(monkeypatch):
    config = {"video_channels": [
        {"name": "a", "provider_type": "agnes", "model": "same", "models_cache": ["cache-only"]},
        {"name": "b", "provider_type": "agnes", "models": ["same", "custom/clip"], "enabled_models": ["same", "custom/clip"]},
    ], "enabled_video_model_priority": ["b:custom/clip", "a/same"]}
    assert [(target.channel_name, target.model) for target in select_video_targets(config)] == [("b", "custom/clip"), ("a", "same")]
    assert len(build_video_targets(config)) == 3
    config["video_model_call_mode"] = "fixed"
    assert [(target.channel_name, target.model) for target in select_video_targets(config)] == [("b", "custom/clip")]
    from astrbot_plugin_selfie_video.core import config as config_module
    monkeypatch.setattr(config_module.random, "choice", lambda rows: rows[-1])
    config["video_model_call_mode"] = "random"
    assert select_video_targets(config)[0].channel_name == "a"
    config["enabled_video_model_priority"] = ["missing", "cache-only"]
    assert select_video_targets(config) == []
    config["enabled_video_model_priority"] = []
    config["video_model_call_mode"] = "sequence"
    assert len(select_video_targets(config)) == 3


def test_explicit_priority_label_does_not_match_another_channels_slash_model():
    from astrbot_plugin_selfie_video.core.config import canonical_video_priority
    channels = [
        {"name": "a", "provider_type": "agnes", "models": ["b/clip"]},
        {"name": "b", "provider_type": "agnes", "models": ["clip"]},
    ]
    config = {"video_channels": channels, "enabled_video_model_priority": ["b/clip"]}
    assert [(target.channel_name, target.model) for target in select_video_targets(config)] == [("b", "clip")]
    assert canonical_video_priority(["b/clip"], channels, []) == ["b/clip"]

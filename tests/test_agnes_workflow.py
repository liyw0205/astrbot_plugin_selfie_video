import asyncio
import copy
import sys
from pathlib import Path

import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.generation.video import (
    VideoGenerateRequest,
    VideoGenerationError,
    VideoTarget,
    build_create_payload,
    generate_video,
)
from astrbot_plugin_selfie_video.webui.server import VideoWebServer
from astrbot_plugin_selfie_video.core.config import build_video_targets
from test_web_api import FakePlugin


def target(model="agnes-video-2.5", **kwargs):
    return VideoTarget("Agnes", "agnes", "https://example.test/v1", "fixture-key", model, **kwargs)


def test_agnes_channel_defaults_reach_payload_and_request_overrides_win():
    channel = target(extra={"model_extra": {"quality": "1080P", "seed": 3, "negative_prompt": "blur"}})
    before = copy.deepcopy(channel.extra)
    payload = build_create_payload(channel, VideoGenerateRequest("pan", extra={"seed": 8}))
    assert payload["size"] == "1080P"
    assert payload["seed"] == 8
    assert payload["negative_prompt"] == "blur"
    assert channel.extra == before


@pytest.mark.parametrize("model", ["agnes-video-2.5", "agnes-video-v2.5", "agnes_video_25"])
def test_agnes_v25_aliases_use_seconds_not_frame_count(model):
    payload = build_create_payload(target(model), VideoGenerateRequest("pan", duration=6))
    assert payload["seconds"] == "6"
    assert "num_frames" not in payload


def test_agnes_v20_first_and_last_frame_build_legacy_keyframes():
    payload = build_create_payload(
        target("agnes-video-v2.0"),
        VideoGenerateRequest("pan", first_frame="https://cdn.test/start.png", extra={"last_frame": "https://cdn.test/end.png"}),
    )
    assert payload["extra_body"] == {"image": ["https://cdn.test/start.png", "https://cdn.test/end.png"], "mode": "keyframes"}


@pytest.mark.parametrize("model,extra", [
    ("agnes-video-2.0", {"videos": ["https://cdn.test/ref.mp4"]}),
    ("agnes-video-2.0", {"audios": ["https://cdn.test/ref.mp3"]}),
    ("agnes-video-2.5", {"mode": "keyframe"}),
    ("agnes-video-2.5", {"mode": "reference"}),
    ("agnes-video-2.5", {"mode": "typo"}),
    ("agnes-video-2.5-flash", {"videos": ["https://cdn.test/ref.mp4"], "mode": "text"}),
])
def test_unsupported_or_incomplete_agnes_modes_fail_before_create(model, extra):
    with pytest.raises(VideoGenerationError) as raised:
        build_create_payload(target(model), VideoGenerateRequest("pan", extra=extra))
    assert raised.value.stage == "validate"


def test_web_generation_passes_agnes_options_to_job_and_rejects_invalid_media(tmp_path):
    plugin = FakePlugin(tmp_path)
    plugin.settings["video_channels"][0]["model"] = "agnes-video-2.5"
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    body = {
        "channel_name": "primary", "model": "agnes-video-2.5", "prompt": "pan", "duration": 7,
        "size": "9:16", "first_frame": "https://cdn.test/start.png",
        "extra": {"mode": "keyframe", "last_frame": "https://cdn.test/end.png", "quality": "1080P", "seed": 0},
    }
    response = client.post("/api/test", headers=headers, json=body)
    assert response.status_code == 202
    request = plugin.submitted[1]
    assert request.extra == body["extra"]
    assert request.first_frame == body["first_frame"]
    for bad in (["not-an-object"], {**body, "extra": []}, {**body, "first_frame": "file:///tmp/start.png"}):
        del plugin.submitted
        response = client.post("/api/test", headers=headers, json=bad)
        assert response.status_code == 400
        assert not hasattr(plugin, "submitted")
        plugin.submitted = None


def test_config_exposes_local_model_capabilities_without_upstream_probe(tmp_path, monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("must not contact upstream")

    from astrbot_plugin_selfie_video.webui import server
    monkeypatch.setattr(server, "probe_video_model", forbidden)
    plugin = FakePlugin(tmp_path)
    plugin.settings["video_channels"][0]["model"] = "agnes-video-2.5-flash"
    client = VideoWebServer(plugin).app.test_client()
    assert client.get("/api/capabilities").status_code == 401
    response = client.get("/api/capabilities", headers={"Authorization": "Bearer panel-secret"})
    assert response.status_code == 200
    capability = response.get_json()["targets"][0]
    assert capability["family"] == "v25_flash"
    assert capability["modes"] == ["text", "keyframe", "reference"]
    assert capability["qualities"] == ["720P"]
    assert capability["reference_video"] is False
    assert "test-api-key" not in response.get_data(as_text=True)


def test_disabling_all_models_does_not_fall_back_to_model_catalog(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    channel = {**plugin.settings["video_channels"][0], "models": ["agnes-video-2.0"], "enabled_models": []}
    response = client.put("/api/config", headers={"Authorization": "Bearer panel-secret"}, json={"video_channels": [channel]})
    assert response.status_code == 200
    assert build_video_targets(plugin.settings) == []
    assert plugin.settings["video_channels"][0]["models"] == ["agnes-video-2.0"]


def test_invalid_agnes_numeric_option_is_a_validation_error(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    response = client.post("/api/test", headers={"Authorization": "Bearer panel-secret"}, json={
        "channel_name": "primary", "prompt": "pan", "extra": {"frame_rate": "not-a-number"},
    })
    assert response.status_code == 400
    assert response.get_json()["stage"] == "validate"
    assert not hasattr(plugin, "submitted")


def test_legacy_channel_key_is_masked_and_preserved_on_update(tmp_path):
    plugin = FakePlugin(tmp_path)
    channel = plugin.settings["video_channels"][0]
    channel["apiKey"] = channel.pop("api_key")
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    response = client.get("/api/config", headers=headers)
    assert "test-api-key" not in response.get_data(as_text=True)
    response = client.put("/api/config", headers=headers, json={"video_channels": response.get_json()["video_channels"]})
    assert response.status_code == 200
    assert plugin.settings["video_channels"][0]["api_key"] == "test-api-key"


def test_agnes_pending_response_does_not_download_echoed_url_or_poll_legacy(tmp_path):
    calls = []

    async def create(request):
        calls.append("create")
        return web.json_response({"video_id": "official", "task_id": "legacy", "status": "queued", "url": "https://cdn.test/input.png"})

    async def poll(request):
        calls.append("poll")
        if calls.count("poll") == 1:
            return web.json_response({"status": "in_progress", "url": "https://cdn.test/input.png"})
        return web.json_response({"status": "completed", "metadata": {"url": f"http://{request.host}/clip.mp4"}})

    async def legacy(request):
        raise AssertionError("pending official response must not trigger legacy fallback")

    async def download(request):
        calls.append("download")
        return web.Response(body=b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 24, content_type="video/mp4")

    async def scenario():
        app = web.Application()
        app.router.add_post("/v1/videos", create)
        app.router.add_get("/agnesapi", poll)
        app.router.add_get("/v1/videos/{id}", legacy)
        app.router.add_get("/clip.mp4", download)
        runner = web.AppRunner(app)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        channel = target(timeout=10, poll_interval=1)
        channel.base_url = f"http://127.0.0.1:{port}/v1"
        try:
            result = await generate_video(channel, VideoGenerateRequest("pan"), output_dir=str(tmp_path))
            assert Path(result.video_path).is_file()
        finally:
            await runner.cleanup()

    asyncio.run(scenario())
    assert calls == ["create", "poll", "poll", "download"]

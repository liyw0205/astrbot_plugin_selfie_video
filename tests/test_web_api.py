import copy
import io
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.core.config import normalize_config
from astrbot_plugin_selfie_video import main as plugin_module
from astrbot_plugin_selfie_video.webui import server as server_module
from astrbot_plugin_selfie_video.webui.server import VideoWebServer
from astrbot_plugin_selfie_video.core.constants import PLUGIN_VERSION
from astrbot_plugin_selfie_video.core.store import VideoJobStore


class FakeStore:
    def status_counts(self):
        return {"queued": 0, "running": 0, "succeeded": 1, "failed": 0, "cancelled": 0, "total": 1}

    def list_all_recent(self, limit):
        return [{"id": "A1", "status": "succeeded", "video_path": "/private/video.mp4", "video_url": "https://cdn.invalid/private.mp4"}]

    def get(self, job_id):
        return None

    def list_jobs(self, **kwargs):
        rows = self.list_all_recent(kwargs.get("limit", 100))
        status = kwargs.get("status")
        search = kwargs.get("search", "").lower()
        return [
            row for row in rows
            if (not status or row.get("status") == status)
            and (not search or search in row.get("id", "").lower() or search in row.get("prompt", "").lower())
        ]

    def cancel_job(self, *args, **kwargs):
        return True


class FakePlugin:
    def __init__(self, tmp_path):
        self.plugin_root = str(Path(__file__).resolve().parents[1])
        self.video_dir = str(tmp_path)
        self.settings = normalize_config({
            "web": {"token": "panel-secret"},
            "video_channels": [{
                "name": "primary",
                "enabled": True,
                "provider_type": "agnes",
                "base_url": "https://api.example/v1",
                "api_key": "test-api-key",
                "model": "agnes-video-2.0",
            }],
        })
        self.store = FakeStore()
        self.video_backup = FakeVideoBackup()

    def get_settings_snapshot(self):
        return copy.deepcopy(self.settings)

    def replace_settings(self, settings):
        self.settings = normalize_config(settings)

    def cancel_job(self, job_id):
        return job_id == "A1"

    def retry_job(self, job_id, **kwargs):
        if job_id != "A1":
            raise ValueError("missing")
        return "B2"

    def submit_job(self, owner_id, request, targets):
        self.submitted = (owner_id, request, targets)
        return "C3"

    def prepare_video_backup_restore(self, *, backup_id="", upload=None):
        self.restore_request = (backup_id, upload)
        return {"restart_required": True, "media_count": 1}


class FakeVideoBackup:
    restore_pending = False

    def list_backups(self):
        return [{"id": "a" * 32, "size": 2048, "created_at": 1700000000}]

    def create_backup(self):
        return {"id": "b" * 32, "size": 2048, "created_at": 1700000001, "media_count": 1}

    def backup_path(self, backup_id):
        if backup_id != "a" * 32:
            raise ValueError("备份不存在")
        return Path(__file__)

    def delete_backup(self, backup_id):
        if backup_id != "a" * 32:
            raise ValueError("备份不存在")


def test_sdk_fallback_loads_without_creating_a_host_bridge(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    response = client.get("/api/plugin/page/bridge-sdk.js")
    assert response.status_code == 200
    assert response.mimetype == "application/javascript"
    assert "AstrBotPluginPage =" not in response.get_data(as_text=True)


def test_model_inventory_uses_saved_key_for_renamed_draft_without_writing_config(tmp_path, monkeypatch):
    plugin = FakePlugin(tmp_path)
    server = VideoWebServer(plugin)
    client = server.app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    channel = client.get("/api/config", headers=headers).get_json()["video_channels"][0]
    channel.update(name="renamed", models=[], enabled_models=[], models_cache=["old"])
    captured = []

    async def refresh(target):
        captured.append(target)
        return ["agnes-video-2.5", "vendor/custom-video", "chat-model"]

    monkeypatch.setattr(server_module, "refresh_video_models", refresh)
    assert client.post("/api/refresh-video-models", json={"channel": channel}).status_code == 401
    response = client.post("/api/refresh-video-models", headers=headers, json={"channel": channel})
    assert response.status_code == 200
    assert response.get_json()["models"] == ["agnes-video-2.5", "vendor/custom-video", "chat-model"]
    assert response.get_json()["updated_at"] > 0
    assert captured[0].api_key == "test-api-key"
    assert captured[0].model == ""
    assert plugin.settings["video_channels"][0]["name"] == "primary"
    assert "models_cache" not in plugin.settings["video_channels"][0]
    assert "test-api-key" not in response.get_data(as_text=True)
    channel.pop("channel_id")
    assert client.post("/api/refresh-video-models", headers=headers, json={"channel": channel}).status_code == 400
    assert len(captured) == 1


def test_cache_persistence_disabled_drafts_and_copy_keep_credentials_private(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    row = client.get("/api/config", headers=headers).get_json()["video_channels"][0]
    row.update(models_cache=["catalog-b", "catalog-a", "catalog-b"], models_cache_updated_at=1700000000)
    response = client.put("/api/config", headers=headers, json={"video_channels": [row]})
    assert response.status_code == 200
    assert plugin.settings["video_channels"][0]["models_cache"] == ["catalog-b", "catalog-a"]
    assert plugin.settings["video_channels"][0]["models_cache_updated_at"] == 1700000000
    assert "test-api-key" not in response.get_data(as_text=True)
    copy_row = {**response.get_json()["config"]["video_channels"][0], "name": "copy", "channel_id": "", "copy_from_channel_id": row["channel_id"]}
    response = client.put("/api/config", headers=headers, json={"video_channels": [row, copy_row]})
    assert response.status_code == 200
    assert plugin.settings["video_channels"][1]["api_key"] == "test-api-key"
    assert "copy_from_channel_id" not in plugin.settings["video_channels"][1]
    assert "test-api-key" not in response.get_data(as_text=True)
    row.update(models=[], enabled_models=[], enabled=True, models_cache=["catalog-only"])
    response = client.put("/api/config", headers=headers, json={"video_channels": [row]})
    assert response.status_code == 200
    assert plugin.settings["video_channels"][0]["enabled"] is False
    assert client.get("/api/capabilities", headers=headers).get_json()["targets"] == []


def test_priority_rename_model_removal_disabled_channel_and_mode_validation(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    row = client.get("/api/config", headers=headers).get_json()["video_channels"][0]
    row.update(models=["vendor/clip", "other"], enabled_models=["vendor/clip", "other"])
    response = client.put("/api/config", headers=headers, json={"video_channels": [row], "enabled_video_model_priority": ["primary:vendor/clip", "vendor/clip", "primary/other"], "video_model_call_mode": "fixed"})
    assert response.status_code == 200
    assert plugin.settings["enabled_video_model_priority"] == ["primary/vendor/clip", "primary/other"]
    row.update(name="renamed", enabled=False, enabled_models=["vendor/clip"])
    response = client.put("/api/config", headers=headers, json={"video_channels": [row]})
    assert response.status_code == 200
    assert plugin.settings["enabled_video_model_priority"] == ["renamed/vendor/clip"]
    assert client.get("/api/health", headers=headers).get_json()["candidate_models"] == 0
    previous = copy.deepcopy(plugin.settings)
    for patch in ({"video_model_call_mode": "invalid"}, {"enabled_video_model_priority": {}}, {"enabled_video_model_priority": ["unknown"]}, {"enabled_video_model_priority": [None]}, {"video_model_call_mode": []}):
        assert client.put("/api/config", headers=headers, json=patch).status_code == 400
        assert plugin.settings == previous


def test_cache_validation_rejects_invalid_payload_without_changing_config(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    row = client.get("/api/config", headers=headers).get_json()["video_channels"][0]
    previous = copy.deepcopy(plugin.settings)
    for patch in ({"models_cache": "not-list"}, {"models_cache": ["a\nb"]}, {"models_cache": [None]}, {"models_cache": ["a"] * 5001}, {"models_cache_updated_at": -1}, {"models_cache_updated_at": "tomorrow"}):
        response = client.put("/api/config", headers=headers, json={"video_channels": [{**row, **patch}]})
        assert response.status_code == 400
        assert plugin.settings == previous


def test_config_patches_are_atomic_across_standalone_and_bridge_servers(tmp_path):
    plugin = FakePlugin(tmp_path)
    plugin._config_lock = threading.RLock()
    servers = [VideoWebServer(plugin), VideoWebServer(plugin)]
    snapshot = plugin.get_settings_snapshot
    def slow_snapshot():
        result = snapshot()
        time.sleep(0.01)
        return result
    plugin.get_settings_snapshot = slow_snapshot
    results = []
    barrier = threading.Barrier(2)
    def update(server, patch):
        barrier.wait()
        results.append(server.dispatch_dashboard("PUT", "/api/config", payload=patch)[1])
    threads = [threading.Thread(target=update, args=(servers[0], {"video_model_call_mode": "fixed"})), threading.Thread(target=update, args=(servers[1], {"video": {"max_concurrent_tasks": 3}}))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=3)
        assert not thread.is_alive()
    assert results == [200, 200]
    assert plugin.settings["video_model_call_mode"] == "fixed"
    assert plugin.settings["video"]["max_concurrent_tasks"] == 3


def test_health_requires_auth_counts_all_jobs_and_excludes_private_data(tmp_path):
    plugin = FakePlugin(tmp_path)
    plugin.store = VideoJobStore(str(tmp_path / "jobs.sqlite3"))
    for index in range(205):
        plugin.store.create(f"Q{index}", "private-user", "private-prompt")
    plugin.store.update("Q0", status="running")
    client = VideoWebServer(plugin).app.test_client()
    assert client.get("/api/health").status_code == 401
    assert client.get("/api/health?token=panel-secret").status_code == 401
    health = client.get("/api/health", headers={"Authorization": "Bearer panel-secret"}).get_json()
    assert health["version"] == PLUGIN_VERSION
    assert health["enabled_channels"] == 1
    assert health["enabled_models"] == 1
    assert health["jobs"]["queued"] == 204
    assert health["jobs"]["running"] == 1
    assert health["jobs"]["total"] == 205
    for private in ("panel-secret", "test-api-key", "private-user", "private-prompt", str(tmp_path)):
        assert private not in str(health)
    plugin.settings["video"]["enable"] = False
    assert client.get("/api/health", headers={"Authorization": "Bearer panel-secret"}).get_json()["status"] == "disabled"
    plugin.video_backup.restore_pending = True
    assert client.get("/api/health", headers={"Authorization": "Bearer panel-secret"}).get_json()["status"] == "restore_pending"


def test_config_api_requires_token_and_masks_secrets(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    assert client.get("/api/config").status_code == 401
    assert client.get("/api/config?token=panel-secret").status_code == 401
    response = client.get("/api/config", headers={"Authorization": "Bearer panel-secret"})
    assert response.status_code == 200
    body = response.get_json()
    assert body["video"]["max_saved_videos"] == 100
    assert body["video_channels"][0]["has_api_key"] is True
    assert body["video_channels"][0]["api_key"] == ""
    assert "test-api-key" not in response.get_data(as_text=True)
    assert "panel-secret" not in response.get_data(as_text=True)


def test_dashboard_separates_model_probe_from_billable_generation_test(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    response = client.get("/")
    assert response.status_code == 200
    html = response.get_data(as_text=True)
    assert 'id="probe-button"' in html
    assert 'api("/api/probe"' in html
    assert 'id="test-button"' in html
    assert 'api("/api/test"' in html


def test_dashboard_cross_origin_preflight_allows_bearer_auth_headers(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    response = client.options(
        "/api/config",
        headers={
            "Origin": "https://dashboard.example",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,content-type",
        },
    )
    assert response.status_code == 204
    assert response.headers["Access-Control-Allow-Origin"] == "https://dashboard.example"
    assert "Authorization" in response.headers["Access-Control-Allow-Headers"]


def test_blank_key_update_preserves_secret_and_validates_protocol(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}
    body = {
        "video": {"default_duration": 7},
        "video_channels": [{
            "name": "primary",
            "enabled": True,
            "provider_type": "agnes",
            "base_url": "https://api.example/v1",
            "api_key": "",
            "api_keys": [],
            "enabled_models": ["agnes-video-2.0"],
        }],
    }
    response = client.put("/api/config", headers=headers, json=body)
    assert response.status_code == 200
    assert plugin.settings["video_channels"][0]["api_key"] == "test-api-key"
    assert plugin.settings["video"]["default_duration"] == 7

    channel_id = response.get_json()["config"]["video_channels"][0]["channel_id"]
    body["video_channels"][0]["channel_id"] = channel_id
    body["video_channels"][0]["name"] = "renamed"
    response = client.put("/api/config", headers=headers, json=body)
    assert response.status_code == 200
    assert plugin.settings["video_channels"][0]["api_key"] == "test-api-key"

    body["video_channels"][0]["provider_type"] = "unknown"
    response = client.put("/api/config", headers=headers, json=body)
    assert response.status_code == 400

    body["video_channels"][0]["provider_type"] = "agnes"
    body["video_channels"][0]["model_provider_types"] = {"missing-model": "openai_video"}
    response = client.put("/api/config", headers=headers, json=body)
    assert response.status_code == 400


def test_permission_settings_can_be_updated_without_replacing_channels(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    response = client.put(
        "/api/config",
        headers={"Authorization": "Bearer panel-secret"},
        json={"permission": {"usable_users": "user-1,user-2", "blocked_users": "user-3"}},
    )
    assert response.status_code == 200
    assert plugin.settings["permission"] == {
        "usable_users": "user-1,user-2",
        "blocked_users": "user-3",
    }
    assert plugin.settings["video_channels"][0]["api_key"] == "test-api-key"


def test_job_api_does_not_return_local_paths_or_source_urls(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    response = client.get("/api/jobs", headers={"Authorization": "Bearer panel-secret"})
    assert response.status_code == 200
    text = response.get_data(as_text=True)
    assert "/private/video.mp4" not in text
    assert "cdn.invalid" not in text
    assert "request_json" not in text
    assert response.get_json()["jobs"][0]["media_available"] is False


def test_job_actions_require_token_and_return_state(tmp_path):
    client = VideoWebServer(FakePlugin(tmp_path)).app.test_client()
    assert client.post("/api/jobs/A1/cancel").status_code == 401
    headers = {"Authorization": "Bearer panel-secret"}
    assert client.post("/api/jobs/A1/cancel", headers=headers).status_code == 200
    retry = client.post("/api/jobs/A1/retry", headers=headers)
    assert retry.status_code == 202
    assert retry.get_json()["job_id"] == "B2"
    assert client.get("/api/jobs?status=failed", headers=headers).get_json()["jobs"] == []


def test_web_test_endpoint_enqueues_instead_of_blocking_for_generation(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    response = client.post(
        "/api/test",
        headers={"Authorization": "Bearer panel-secret"},
        json={"channel_name": "primary", "model": "agnes-video-2.0", "prompt": "a short clip", "duration": 5},
    )
    assert response.status_code == 202
    assert response.get_json()["job_id"] == "C3"
    owner, request_data, targets = plugin.submitted
    assert owner == "web-admin"
    assert request_data.prompt == "a short clip"
    assert targets[0].provider_type == "agnes"


def test_model_probe_endpoint_is_authenticated_and_non_generating(monkeypatch, tmp_path):
    plugin = FakePlugin(tmp_path)
    calls = []

    async def probe(target):
        calls.append((target.channel_name, target.model, target.api_key))
        return {
            "channel_name": target.channel_name,
            "model": target.model,
            "listed": True,
            "supported_endpoint_types": ["openai"],
            "video_advertised": False,
            "message": "模型目录未声明视频端点；此检查没有创建任务。",
        }

    monkeypatch.setattr(server_module, "probe_video_model", probe)
    client = VideoWebServer(plugin).app.test_client()
    assert client.post(
        "/api/probe", json={"channel_name": "primary", "model": "agnes-video-2.0"}
    ).status_code == 401
    invalid = client.post(
        "/api/probe",
        headers={"Authorization": "Bearer panel-secret"},
        json=[],
    )
    assert invalid.status_code == 400
    response = client.post(
        "/api/probe",
        headers={"Authorization": "Bearer panel-secret"},
        json={"channel_name": "primary", "model": "agnes-video-2.0"},
    )
    assert response.status_code == 200
    assert response.get_json()["video_advertised"] is False
    assert "test-api-key" not in response.get_data(as_text=True)
    assert calls == [("primary", "agnes-video-2.0", "test-api-key")]
    assert not hasattr(plugin, "submitted")


def test_web_test_endpoint_respects_global_video_disable_setting(tmp_path):
    plugin = FakePlugin(tmp_path)
    plugin.settings["video"]["enable"] = False
    client = VideoWebServer(plugin).app.test_client()
    response = client.post(
        "/api/test",
        headers={"Authorization": "Bearer panel-secret"},
        json={"channel_name": "primary", "model": "agnes-video-2.0", "prompt": "a short clip", "duration": 5},
    )
    assert response.status_code == 409
    assert response.get_json()["error"] == "视频生成当前已关闭。"
    assert not hasattr(plugin, "submitted")


def test_media_download_mode_is_authenticated_and_confined(tmp_path):
    plugin = FakePlugin(tmp_path)
    video = Path(tmp_path) / "clip.mp4"
    video.write_bytes(b"\x00\x00\x00\x18ftypmp42")

    class MediaStore(FakeStore):
        def get(self, job_id):
            return {"status": "succeeded", "video_path": str(video)}

    plugin.store = MediaStore()
    client = VideoWebServer(plugin).app.test_client()
    url = "/api/media/A1?download=1"
    assert client.get(url).status_code == 401
    response = client.get(url, headers={"Authorization": "Bearer panel-secret"})
    assert response.status_code == 200
    assert response.headers["Content-Disposition"].startswith("attachment;")


def test_backup_api_authenticates_listing_create_download_delete_and_restore(tmp_path):
    plugin = FakePlugin(tmp_path)
    client = VideoWebServer(plugin).app.test_client()
    backup_id = "a" * 32
    assert client.get("/api/backups").status_code == 401
    assert client.post("/api/backups").status_code == 401
    assert client.post(f"/api/backups/{backup_id}/restore").status_code == 401

    headers = {"Authorization": "Bearer panel-secret"}
    listing = client.get("/api/backups", headers=headers)
    assert listing.get_json()["items"][0]["id"] == backup_id
    created = client.post("/api/backups", headers=headers, json={})
    assert created.status_code == 201
    assert created.get_json()["backup"]["media_count"] == 1
    downloaded = client.get(f"/api/backups/{backup_id}/download", headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.mimetype == "application/zip"
    restored = client.post(f"/api/backups/{backup_id}/restore", headers=headers)
    assert restored.status_code == 202
    assert restored.get_json()["restore"]["restart_required"] is True
    assert plugin.restore_request[0] == backup_id
    uploaded = client.post(
        "/api/backups/upload/restore",
        headers=headers,
        data={"file": (io.BytesIO(b"zip"), "backup.zip")},
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 202
    assert plugin.restore_request[1] is not None
    assert client.delete(f"/api/backups/{backup_id}", headers=headers).status_code == 200


def test_backup_upload_route_prepares_real_plugin_restore_for_startup(tmp_path, monkeypatch):
    monkeypatch.setattr(plugin_module, "get_astrbot_data_path", lambda: str(tmp_path))
    config = {"web": {"enable": False, "token": "panel-secret"}}
    plugin = plugin_module.SelfieVideoPlugin(context=None, config=config)
    client = VideoWebServer(plugin).app.test_client()
    headers = {"Authorization": "Bearer panel-secret"}

    created = client.post("/api/backups", headers=headers, json={})
    assert created.status_code == 201
    backup_id = created.get_json()["backup"]["id"]
    downloaded = client.get(f"/api/backups/{backup_id}/download", headers=headers)
    assert downloaded.status_code == 200
    upload = client.post(
        "/api/backups/upload/restore",
        headers=headers,
        data={"file": (io.BytesIO(downloaded.data), "video-backup.zip")},
        content_type="multipart/form-data",
    )
    assert upload.status_code == 202
    assert plugin.video_backup.restore_pending is True

    reloaded = plugin_module.SelfieVideoPlugin(context=None, config=config)

    assert reloaded.video_backup.restore_pending is False
    assert reloaded.store.list_all_recent() == []

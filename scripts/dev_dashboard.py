"""Run the real plugin dashboard against a loopback-only Agnes fixture."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import tempfile
import threading

from flask import Flask, jsonify, request, send_file
from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video import main as plugin_module
from astrbot_plugin_selfie_video.core.config import normalize_config
from astrbot_plugin_selfie_video.webui.server import VideoWebServer


def create_fixture(clip: Path):
    app = Flask("offline-agnes-fixture")
    jobs = {}
    lock = threading.Lock()

    @app.get("/v1/models")
    def models():
        return jsonify({"data": [{"id": model, "supported_endpoint_types": ["video"]} for model in (
            "agnes-video-v2.0", "agnes-video-2.5", "agnes-video-2.5-flash",
        )]})

    @app.post("/v1/videos")
    def create():
        identifier = secrets.token_hex(8)
        with lock:
            jobs[identifier] = {"polls": 0, "payload": request.get_json()}
        return jsonify({"video_id": identifier, "status": "queued"})

    @app.get("/agnesapi")
    def poll():
        with lock:
            job = jobs.get(request.args.get("video_id"))
            if not job:
                return jsonify({"error": "unknown fixture job"}), 404
            job["polls"] += 1
            if job["polls"] < 2:
                return jsonify({"status": "in_progress"})
        return jsonify({"status": "completed", "metadata": {"url": f"{request.host_url}clip.mp4"}})

    @app.get("/clip.mp4")
    def media():
        return send_file(clip, mimetype="video/mp4")

    return make_server("127.0.0.1", 0, app, threaded=True)


async def run(port: int, clip: Path, data: Path):
    fixture = create_fixture(clip)
    fixture_thread = threading.Thread(target=fixture.serve_forever, daemon=True)
    fixture_thread.start()
    plugin_module.get_astrbot_data_path = lambda: str(data)
    plugin = plugin_module.SelfieVideoPlugin(None)
    plugin.replace_settings(normalize_config({
        "web": {"host": "127.0.0.1", "port": port, "token": "offline-dashboard", "enable": port != 0},
        "video": {"poll_interval": 1, "user_cooldown_seconds": 0},
        "video_channels": [{
            "name": "Agnes Local", "provider_type": "agnes", "enabled": True,
            "base_url": f"http://127.0.0.1:{fixture.server_port}/v1", "api_key": "offline-fixture-key",
            "models": ["agnes-video-2.5", "agnes-video-v2.0", "agnes-video-2.5-flash"],
            "enabled_models": ["agnes-video-2.5", "agnes-video-v2.0", "agnes-video-2.5-flash"],
            "poll_interval": 1,
        }],
    }))
    stopped = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, stopped.set)
    try:
        await plugin.initialize()
        if port == 0:
            plugin._web_server = VideoWebServer(plugin)
            plugin._web_server.start("127.0.0.1", 0)
        actual_port = plugin._web_server._server.server_port
        print(f"Offline dashboard: http://127.0.0.1:{actual_port}", flush=True)
        print("Development-only login: offline-dashboard", flush=True)
        await stopped.wait()
    finally:
        await plugin.terminate()
        fixture.shutdown()
        fixture.server_close()
        fixture_thread.join(timeout=3)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=14516)
    parser.add_argument("--clip", type=Path, help="Use an existing playable MP4 instead of requiring ffmpeg")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="selfie-video-dev-") as directory:
        root = Path(directory)
        clip = args.clip.resolve() if args.clip else root / "fixture.mp4"
        if args.clip and not clip.is_file():
            parser.error("--clip must point to an existing MP4 file")
        if not args.clip:
            subprocess.run([
                "ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24",
                "-t", "2", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(clip),
            ], check=True)
        asyncio.run(run(args.port, clip, root))


if __name__ == "__main__":
    main()

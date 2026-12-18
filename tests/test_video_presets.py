import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.core.video_presets import VideoPresetStore


def test_video_preset_store_persists_prompt_duration_and_prefix_resolution(tmp_path):
    store = VideoPresetStore(str(tmp_path))
    success, message = store.add("慢镜头:镜头缓慢推进，保持人物身份 时长8秒")
    assert success is True
    assert "已保存" in message

    name, preset, tail = store.resolve("慢镜头 雨滴落在窗上")
    assert name == "慢镜头"
    assert preset.prompt == "镜头缓慢推进，保持人物身份"
    assert preset.duration == 8
    assert tail == "雨滴落在窗上"

    reloaded = VideoPresetStore(str(tmp_path))
    assert reloaded.resolve("慢镜头")[1].duration == 8
    assert Path(reloaded.path).exists()

    success, _ = reloaded.remove("慢镜头")
    assert success is True
    assert reloaded.list() == []

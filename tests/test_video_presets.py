import sys
from pathlib import Path

import pytest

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


def test_preset_rejects_duration_without_prompt(tmp_path):
    store = VideoPresetStore(str(tmp_path))
    assert store.add("empty:时长8秒")[0] is False
    assert store.list() == []


def test_corrupt_presets_cannot_be_overwritten(tmp_path):
    path = tmp_path / "video_presets.json"
    path.write_text("{broken", encoding="utf-8")
    store = VideoPresetStore(str(tmp_path))
    with pytest.raises(RuntimeError, match="读取失败"):
        store.add("new:prompt")
    assert path.read_text(encoding="utf-8") == "{broken"


def test_preset_save_failure_does_not_change_memory(tmp_path, monkeypatch):
    store = VideoPresetStore(str(tmp_path))
    store.add("old:original")

    def fail():
        raise OSError("disk full")

    monkeypatch.setattr(store, "_save_locked", fail)
    with pytest.raises(OSError):
        store.add("old:changed")
    assert store.resolve("old")[1].prompt == "original"
    with pytest.raises(OSError):
        store.remove("old")
    assert store.resolve("old")[1].prompt == "original"

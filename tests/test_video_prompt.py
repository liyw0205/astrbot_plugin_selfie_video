import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from astrbot_plugin_selfie_video.core.persona_reference import persona_image_source
from astrbot_plugin_selfie_video.core.video_prompt import (
    parse_video_storyboard,
    prompt_requests_persona,
    render_prompt_template,
    translate_video_prompt,
)


def test_template_variables_random_defaults_and_storyboard():
    rendered = render_prompt_template("{角色}走在{场景}", {"角色": "旅人"}, randomize=True)
    assert rendered["prompt"].startswith("旅人走在")
    assert "场景" in rendered["values"]
    assert rendered["unresolved"] == []

    storyboard = parse_video_storyboard("镜头1: 推近（时长2秒）\n镜头2: 转身", duration=8)
    assert storyboard["enabled"] is True
    assert [shot["duration"] for shot in storyboard["shots"]] == [2, 6]
    assert "镜头2（约6秒）" in storyboard["prompt"]


def test_persona_intent_respects_negation():
    assert prompt_requests_persona("我要本人出镜，走在雨中") is True
    assert prompt_requests_persona("不要使用当前形象，生成一只猫") is False


def test_persona_source_reads_active_image_slot_and_legacy_path(tmp_path):
    root = tmp_path / "plugin_data" / "astrbot_plugin_selfie_image"
    (root / "image-persona").mkdir(parents=True)
    image = root / "image-persona" / "slot-2.png"
    image.write_bytes(b"fixture")
    config = root / "image_persona.json"
    config.write_text(json.dumps({
        "identity_mode": "image",
        "active_image_slot": 2,
        "image_pool": [{"slot": 1, "path": "image-persona/slot-1.png"},
                       {"slot": 2, "path": "image-persona/slot-2.png"}],
    }), encoding="utf-8")
    assert persona_image_source({}, str(tmp_path)) == str(image)
    config.write_text(json.dumps({"identity_mode": "persona", "ref_image_path": str(image)}), encoding="utf-8")
    assert persona_image_source({}, str(tmp_path)) == ""
    assert persona_image_source({"persona_image": "/custom/ref.png"}, str(tmp_path)) == "/custom/ref.png"
    assert persona_image_source({"reuse_image_persona": False}, str(tmp_path)) == ""


def test_prompt_translation_uses_provider_and_fails_open():
    class Provider:
        async def text_chat(self, *, prompt, system_prompt):
            assert "旅人向前行走" in prompt
            return type("Response", (), {"completion_text": '{"ok":true,"en":"A traveler walks"}'})()

    class Context:
        async def get_using_provider_async(self, **kwargs):
            return Provider()

    prompt, meta = asyncio.run(translate_video_prompt(
        Context(), "旅人向前行走", {"prompt_en_enable": True},
    ))
    assert prompt == "A traveler walks"
    assert meta["applied"] is True

    prompt, meta = asyncio.run(translate_video_prompt(
        None, "旅人向前行走", {"prompt_en_enable": True},
    ))
    assert prompt == "旅人向前行走"
    assert meta["skipped"] == "no_model"

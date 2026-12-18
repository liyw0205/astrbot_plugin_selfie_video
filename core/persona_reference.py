"""Read the selected sibling image persona without loading or modifying it."""

from __future__ import annotations

import json
import os
from pathlib import PureWindowsPath
from typing import Any, Mapping


def persona_image_source(video: Mapping[str, Any], data_root: str) -> str:
    configured = str(video.get("persona_image") or "").strip()
    if configured or not video.get("reuse_image_persona", True):
        return configured
    root = os.path.join(data_root, "plugin_data", "astrbot_plugin_selfie_image")
    try:
        with open(os.path.join(root, "image_persona.json"), "r", encoding="utf-8") as handle:
            raw = handle.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            return ""
        value = json.loads(raw)
    except (OSError, ValueError):
        return ""
    if not isinstance(value, dict) or value.get("identity_mode", "image") != "image":
        return ""
    if "image_pool" in value:
        pool = value.get("image_pool")
        if not isinstance(pool, list):
            return ""
        slot = value.get("active_image_slot")
        selected = next((item for item in pool if isinstance(item, dict) and item.get("slot") == slot and slot), {})
        source = str(selected.get("path") or "").strip()
    else:
        source = str(value.get("ref_image_path") or "").strip()
    if not source:
        return ""
    parts = PureWindowsPath(source).parts
    if "image-persona" in parts:
        tail = parts[parts.index("image-persona") + 1:]
        if not tail or ".." in tail:
            return ""
        return os.path.join(root, "image-persona", *tail)
    return source if os.path.isabs(source) else os.path.join(root, source)

"""Persistent prompt presets for video commands."""

from __future__ import annotations

import json
import os
import re
import threading
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple


@dataclass
class VideoPreset:
    prompt: str
    duration: int = 0


class VideoPresetStore:
    def __init__(self, data_dir: str) -> None:
        self.path = os.path.join(data_dir, "video_presets.json")
        self._lock = threading.RLock()
        self.presets: Dict[str, VideoPreset] = {}
        self._storage_blocked = False
        self.load()

    @staticmethod
    def _duration(value: object) -> int:
        try:
            return max(0, min(60, int(value or 0)))
        except (TypeError, ValueError):
            return 0

    def load(self) -> None:
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                value = json.load(handle)
        except FileNotFoundError:
            value = {}
        except (OSError, ValueError):
            self._storage_blocked = True
            return
        if not isinstance(value, dict):
            self._storage_blocked = True
            return
        loaded: Dict[str, VideoPreset] = {}
        if isinstance(value, dict):
            for raw_name, raw_preset in value.items():
                name = str(raw_name or "").strip()[:80]
                if not name:
                    continue
                if isinstance(raw_preset, str):
                    prompt, duration = raw_preset.strip(), 0
                elif isinstance(raw_preset, dict):
                    prompt = str(raw_preset.get("prompt") or "").strip()
                    duration = self._duration(raw_preset.get("duration"))
                else:
                    continue
                if prompt:
                    loaded[name] = VideoPreset(prompt[:4000], duration)
        with self._lock:
            self.presets = loaded
            self._storage_blocked = False

    def _save_locked(self) -> None:
        if self._storage_blocked:
            raise RuntimeError("视频预设读取失败，已停止覆盖原文件；请修复预设文件后重启插件。")
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        temp = f"{self.path}.tmp"
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(
                {name: {"prompt": item.prompt, "duration": item.duration} for name, item in self.presets.items()},
                handle,
                ensure_ascii=False,
                indent=2,
            )
            handle.write("\n")
        os.replace(temp, self.path)
        os.chmod(self.path, 0o600)

    def list(self) -> List[Tuple[str, VideoPreset]]:
        with self._lock:
            return sorted(self.presets.items(), key=lambda item: item[0].casefold())

    def resolve(self, text: str) -> Tuple[str, Optional[VideoPreset], str]:
        value = str(text or "").strip()
        with self._lock:
            for name in sorted(self.presets, key=len, reverse=True):
                if value == name:
                    return name, self.presets[name], ""
                if value.startswith(name) and len(value) > len(name) and value[len(name)].isspace():
                    return name, self.presets[name], value[len(name):].strip()
        return "", None, value

    def add(self, payload: str) -> Tuple[bool, str]:
        raw = str(payload or "")
        delimiter = ":" if ":" in raw else ("：" if "：" in raw else "")
        if not delimiter:
            return False, "格式：/视频预设 添加 名称:提示词"
        name, prompt = (part.strip() for part in raw.split(delimiter, 1))
        if not name or not prompt:
            return False, "预设名称和提示词不能为空。"
        if len(name) > 80 or len(prompt) > 4000:
            return False, "预设名称最多 80 字，提示词最多 4000 字。"
        duration = 0
        match = re.search(r"(?:时长|长度)\s*(\d{1,2})\s*秒?\s*$", prompt)
        if match:
            duration = self._duration(match.group(1))
            prompt = prompt[:match.start()].strip()
        if not prompt:
            return False, "预设提示词不能为空。"
        with self._lock:
            previous = dict(self.presets)
            self.presets[name] = VideoPreset(prompt, duration)
            try:
                self._save_locked()
            except Exception:
                self.presets = previous
                raise
        return True, f"已保存视频预设：{name}。"

    def remove(self, name: str) -> Tuple[bool, str]:
        key = str(name or "").strip()
        with self._lock:
            if key not in self.presets:
                return False, f"预设不存在：{key}"
            previous = dict(self.presets)
            self.presets.pop(key)
            try:
                self._save_locked()
            except Exception:
                self.presets = previous
                raise
        return True, f"已删除视频预设：{key}。"

"""AstrBot video generation plugin."""

from __future__ import annotations

import asyncio
import base64
import copy
import json
import logging
import os
import re
import secrets
import sqlite3
import threading
import time
from contextlib import asynccontextmanager
from typing import Any, AsyncGenerator, Dict, Mapping, Optional, Tuple
from urllib.parse import unquote, urlparse

try:
    from astrbot.api.star import Context, Star, register
    from astrbot.api.event import AstrMessageEvent, filter
    from astrbot.api import logger
except ImportError:  # Keep provider logic importable in a standalone test environment.
    Context = Any
    AstrMessageEvent = Any
    logger = logging.getLogger("selfie_video")

    class Star:
        def __init__(self, context: Any = None) -> None:
            self.context = context

    def register(*args: Any, **kwargs: Any):
        return lambda cls: cls

    class _Filter:
        class PermissionType:
            ADMIN = "admin"

        @staticmethod
        def command(*args: Any, **kwargs: Any):
            return lambda fn: fn

        @staticmethod
        def permission_type(*args: Any, **kwargs: Any):
            return lambda fn: fn

    filter = _Filter()

try:
    from astrbot.core.utils.astrbot_path import get_astrbot_data_path
except Exception:
    def get_astrbot_data_path() -> str:
        return os.path.join(os.getcwd(), "data")

from .core.config import select_video_targets, config_to_dict, normalize_config
from .core.backup import VideoBackupError, VideoBackupManager
from .core.constants import (
    PLUGIN_AUTHOR,
    PLUGIN_CONFIG_FILENAME,
    PLUGIN_DISPLAY_NAME,
    PLUGIN_NAME,
    PLUGIN_VERSION,
)
from .core.store import VideoJobStore
from .core.video_presets import VideoPresetStore
from .core.persona_reference import persona_image_source
from .core.video_prompt import (
    RANDOM_OPTIONS,
    TEMPLATE_ALIASES,
    command_tokens,
    parse_video_storyboard,
    prompt_requests_persona,
    remove_spans,
    render_prompt_template,
    translate_video_prompt,
)
from .generation.video import (
    VideoGenerateRequest,
    VideoGenerationError,
    _redact,
    build_create_payload,
    generate_video_with_fallback,
    has_media_input,
)
from .webui.server import VideoWebServer
from .webui.dashboard_api import SelfieVideoDashboardAPI


def _load_json(path: str) -> Dict[str, Any]:
    def preserve_invalid_file() -> None:
        backup_path = f"{path}.corrupt.{time.time_ns()}.bak"
        os.replace(path, backup_path)
        os.chmod(backup_path, 0o600)

    try:
        with open(path, "r", encoding="utf-8") as handle:
            value = json.load(handle)
    except FileNotFoundError:
        return {}
    except json.JSONDecodeError:
        preserve_invalid_file()
        return {}
    if isinstance(value, dict):
        return value
    preserve_invalid_file()
    return {}


def _save_json(path: str, value: Dict[str, Any]) -> None:
    temp_path = f"{path}.tmp"
    fd = os.open(temp_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    os.replace(temp_path, path)
    os.chmod(path, 0o600)


def _split_values(value: Any) -> set[str]:
    if isinstance(value, (list, tuple, set)):
        items = value
    else:
        items = re.split(r"[\s,;]+", str(value or ""))
    return {str(item).strip() for item in items if str(item).strip()}


def _bounded_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = default
    return max(minimum, min(maximum, parsed))


def _owner_id(event: Any) -> str:
    for method_name in ("get_sender_id", "get_session_id", "get_unified_msg_origin"):
        method = getattr(event, method_name, None)
        if callable(method):
            try:
                value = method()
            except Exception:
                value = ""
            if value:
                return str(value)
    return "unknown"


def _message_text(event: Any, *args: str, command_name: str = "视频") -> str:
    method = getattr(event, "get_message_str", None)
    try:
        raw = str(method() if callable(method) else "")
    except Exception:
        raw = ""
    if not raw.strip():
        raw = " ".join(str(item or "").strip() for item in args if str(item or "").strip())
    prefix = re.escape(str(command_name or "视频"))
    return re.sub(rf"^\s*/?{prefix}(?:\s+|$)", "", raw, count=1).strip()


def _event_image_sources(event: Any) -> Tuple[list[str], bool]:
    sources: list[str] = []
    found_image = False
    visited: set[int] = set()
    nested_fields = {"message", "messages", "chain", "segments", "content", "data", "quote", "reply", "source", "raw_message"}

    def add_image(segment: Any) -> None:
        nonlocal found_image
        found_image = True
        if isinstance(segment, Mapping):
            data = segment.get("data") if isinstance(segment.get("data"), Mapping) else segment
        else:
            nested = getattr(segment, "data", None)
            data = nested if isinstance(nested, Mapping) else segment
        for key in ("url", "path", "file", "file_path"):
            value = data.get(key) if isinstance(data, Mapping) else getattr(data, key, None)
            text = str(value or "").strip()
            if text and text not in sources:
                sources.append(text)

    def walk(value: Any, depth: int = 0) -> None:
        if value is None or depth > 12 or id(value) in visited:
            return
        visited.add(id(value))
        if isinstance(value, Mapping):
            if str(value.get("type") or "").lower() == "image":
                add_image(value)
                return
            for key, child in value.items():
                if str(key).lower() in nested_fields:
                    walk(child, depth + 1)
            return
        if isinstance(value, (list, tuple, set)):
            for child in value:
                walk(child, depth + 1)
            return
        if type(value).__name__.lower() == "image" or str(getattr(value, "type", "")).lower() == "image":
            add_image(value)
            return
        for key in nested_fields:
            try:
                child = getattr(value, key, None)
            except Exception:
                continue
            if child is not None:
                walk(child, depth + 1)

    message_obj = getattr(event, "message_obj", None)
    for root in (
        getattr(message_obj, "message", None),
        getattr(message_obj, "quote", None),
        getattr(message_obj, "reply", None),
        getattr(message_obj, "raw_message", None),
        getattr(event, "message", None),
        getattr(event, "raw_message", None),
    ):
        walk(root)
    return sources, found_image


def _quoted_message_ids(event: Any) -> list[str]:
    found: list[str] = []
    visited: set[int] = set()
    nested_fields = {"message", "messages", "chain", "segments", "content", "data", "quote", "reply", "source", "raw_message"}

    def add(value: Any) -> None:
        text = str(value or "").strip()
        if text and text not in found:
            found.append(text)

    def walk(value: Any, depth: int = 0) -> None:
        if value is None or depth > 12 or id(value) in visited:
            return
        visited.add(id(value))
        if isinstance(value, Mapping):
            kind = str(value.get("type") or "").lower()
            if kind in {"reply", "quote"}:
                data = value.get("data") if isinstance(value.get("data"), Mapping) else value
                for key in ("id", "message_id", "msg_id"):
                    add(data.get(key))
            for key, child in value.items():
                if str(key).lower() in nested_fields:
                    walk(child, depth + 1)
            return
        if isinstance(value, (list, tuple, set)):
            for child in value:
                walk(child, depth + 1)
            return
        kind = type(value).__name__.lower()
        if "reply" in kind or "quote" in kind:
            for key in ("id", "message_id", "msg_id"):
                add(getattr(value, key, None))
        for key in nested_fields:
            try:
                child = getattr(value, key, None)
            except Exception:
                continue
            if child is not None:
                walk(child, depth + 1)

    message_obj = getattr(event, "message_obj", None)
    for root in (
        getattr(message_obj, "message", None),
        getattr(message_obj, "quote", None),
        getattr(message_obj, "reply", None),
        getattr(message_obj, "raw_message", None),
        getattr(event, "raw_message", None),
    ):
        walk(root)
    return found


def _local_image_data_url(source: str, *, max_bytes: int = 10 * 1024 * 1024) -> str:
    value = str(source or "").strip()
    if value.lower().startswith("file://"):
        parsed = urlparse(value)
        if parsed.netloc and parsed.netloc.lower() not in {"", "localhost"}:
            return ""
        value = unquote(parsed.path)
    if not value or value.lower().startswith(("http://", "https://", "data:", "base64://")):
        return ""
    try:
        if not os.path.isfile(value) or os.path.getsize(value) > max_bytes:
            return ""
        with open(value, "rb") as handle:
            data = handle.read(max_bytes + 1)
    except OSError:
        return ""
    if len(data) > max_bytes:
        return ""
    mime = ""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        mime = "image/png"
    elif data.startswith(b"\xff\xd8\xff"):
        mime = "image/jpeg"
    elif data[:6] in {b"GIF87a", b"GIF89a"}:
        mime = "image/gif"
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        mime = "image/webp"
    if not mime:
        return ""
    return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}"


async def _video_image_references(event: Any) -> Tuple[list[str], bool]:
    sources, found_image = _event_image_sources(event)
    bot = getattr(event, "bot", None)
    call_action = getattr(bot, "call_action", None)
    if not callable(call_action):
        call_action = getattr(getattr(bot, "api", None), "call_action", None)

    async def resolve(values: list[str]) -> list[str]:
        resolved: list[str] = []
        for source in values:
            value = str(source or "").strip()
            if re.match(r"^https?://", value, re.I) or value.lower().startswith("data:image/"):
                resolved.append(value)
                continue
            local = _local_image_data_url(value)
            if local:
                resolved.append(local)
                continue
            if not callable(call_action):
                continue
            payload = None
            for key in ("file", "file_id", "id", "image"):
                try:
                    payload = await asyncio.wait_for(call_action("get_image", **{key: value}), timeout=5)
                except Exception:
                    continue
                if isinstance(payload, Mapping) and isinstance(payload.get("data"), Mapping):
                    payload = payload["data"]
                if isinstance(payload, Mapping) and any(
                    str(payload.get(field) or "").strip()
                    for field in ("url", "file", "path", "file_path")
                ):
                    break
                payload = None
            if not isinstance(payload, Mapping):
                continue
            for key in ("url", "file", "path", "file_path"):
                candidate = str(payload.get(key) or "").strip()
                if not candidate:
                    continue
                if re.match(r"^https?://", candidate, re.I):
                    resolved.append(candidate)
                else:
                    local = _local_image_data_url(candidate)
                    if local:
                        resolved.append(local)
                if resolved and resolved[-1] != value:
                    break
        return list(dict.fromkeys(resolved))[:5]

    references = await resolve(sources)
    if references:
        return references, True

    if callable(call_action):
        message_obj = getattr(event, "message_obj", None)
        raw_message = getattr(message_obj, "raw_message", None)
        self_id = ""
        for owner in (raw_message, getattr(event, "raw_message", None), message_obj, event):
            if isinstance(owner, Mapping):
                self_id = str(owner.get("self_id") or "").strip()
            else:
                self_id = str(getattr(owner, "self_id", "") or "").strip()
            if self_id:
                break
        for message_id in _quoted_message_ids(event):
            try:
                numeric_id = int(message_id)
                payload = await asyncio.wait_for(
                    call_action("get_msg", message_id=numeric_id, **({"self_id": self_id} if self_id else {})),
                    timeout=5,
                )
            except Exception:
                continue
            if isinstance(payload, Mapping) and not payload.get("message") and isinstance(payload.get("data"), Mapping):
                payload = payload["data"]
            fetched, fetched_image = _event_image_sources(type("QuotedEvent", (), {"raw_message": payload})())
            found_image = found_image or fetched_image
            references = await resolve(fetched)
            if references:
                return references, True
    return [], found_image


def _request_data(request: VideoGenerateRequest) -> Dict[str, Any]:
    return {
        "duration": request.duration,
        "size": request.size,
        "first_frame": request.first_frame,
        "extra": request.extra,
        "media_mode": request.media_mode,
        "metadata": request.metadata,
    }


def _request_from_row(row: Dict[str, Any]) -> VideoGenerateRequest:
    try:
        saved = json.loads(str(row.get("request_json") or "{}"))
    except (TypeError, ValueError):
        saved = {}
    if not isinstance(saved, dict):
        saved = {}
    try:
        duration = max(1, min(60, int(saved.get("duration", 5))))
    except (TypeError, ValueError):
        duration = 5
    extra = saved.get("extra") if isinstance(saved.get("extra"), dict) else {}
    return VideoGenerateRequest(
        prompt=str(row.get("prompt") or ""),
        duration=duration,
        size=str(saved.get("size") or ""),
        first_frame=str(saved.get("first_frame") or ""),
        extra=extra,
        media_mode=str(saved.get("media_mode") or ""),
        metadata=saved.get("metadata") if isinstance(saved.get("metadata"), dict) else {},
    )


def _extract_batch_count(text: str) -> Tuple[str, int]:
    try:
        tokens = command_tokens(str(text or ""))
    except ValueError as exc:
        raise ValueError("指令中的引号未闭合，请补全引号。") from exc
    removed: list[tuple[int, int]] = []
    count = 1
    index = 0
    while index < len(tokens):
        token, start, end = tokens[index]
        key, separator, inline_value = token.partition("=")
        short_inline = re.fullmatch(r"-c(\d+)", token)
        if key in {"-c", "--count"}:
            if separator:
                raw_count = inline_value
            elif index + 1 < len(tokens):
                index += 1
                raw_count, _, end = tokens[index]
            else:
                raise ValueError("批量数量格式：-c 3（范围 1 到 5）。")
            try:
                count = int(raw_count)
            except ValueError as exc:
                raise ValueError("批量数量必须为 1 到 5 的整数。") from exc
            if not 1 <= count <= 5:
                raise ValueError("批量数量范围为 1 到 5。")
            removed.append((start, end))
        elif short_inline:
            count = int(short_inline.group(1))
            if not 1 <= count <= 5:
                raise ValueError("批量数量范围为 1 到 5。")
            removed.append((start, end))
        index += 1
    return remove_spans(str(text or ""), removed), count


def _has_explicit_duration(text: str) -> bool:
    value = str(text or "")
    return bool(
        re.search(r"(?:--duration|--dur|-d)(?:\s*=\s*|\s+)\d{1,2}\s*s?\b", value, flags=re.I)
        or re.search(r"(?:时长|长度)\s*\d{1,2}\s*秒?\b", value)
        or re.search(r"(?:^|\s)\d{1,2}\s*秒(?:\s|$)", value)
    )


def _parse_request(text: str, default_duration: int) -> Tuple[str, VideoGenerateRequest]:
    raw_text = str(text or "")
    natural_duration = None
    storyboard_annotated = bool(re.search(r"(?:^|\n)\s*(?:镜头|分镜|shot|scene)\s*\d+\s*[:：-]", raw_text, re.I))
    for pattern in (() if storyboard_annotated else (
        r"(?:^|\s)(?:时长|长度)\s*(\d{1,2})\s*秒?\b",
        r"(?:^|\s)(\d{1,2})\s*秒(?:\s|$)",
    )):
        match = re.search(pattern, raw_text)
        if match:
            natural_duration = max(1, min(60, int(match.group(1))))
            raw_text = (raw_text[:match.start()] + " " + raw_text[match.end():]).strip()
            break
    try:
        tokens = command_tokens(raw_text)
    except ValueError as exc:
        raise ValueError("指令中的引号未闭合，请补全引号。") from exc
    removed: list[tuple[int, int]] = []
    duration = default_duration
    if natural_duration is not None:
        duration = natural_duration
    size = ""
    first_frame = ""
    extra: Dict[str, Any] = {}
    template_values: Dict[str, str] = {}
    randomize = False
    index = 0
    while index < len(tokens):
        token, start, end = tokens[index]
        key, separator, inline_value = token.partition("=")
        if key.lower() in RANDOM_OPTIONS:
            randomize = True
            removed.append((start, end))
            index += 1
            continue
        if key in {"--duration", "--dur", "-d", "--size", "--image", "--first-frame"} or token.startswith("--"):
            if separator:
                value = inline_value
            elif index + 1 < len(tokens) and not tokens[index + 1][0].startswith("--"):
                index += 1
                value, _, end = tokens[index]
            else:
                value = True
            removed.append((start, end))
        else:
            index += 1
            continue
        if key in {"--duration", "--dur", "-d"}:
            try:
                duration = max(1, min(60, int(re.sub(r"s$", "", str(value), flags=re.I))))
            except ValueError as exc:
                raise ValueError("视频时长必须为整数，例如 --duration 5。") from exc
        elif key == "--size":
            size = str(value) if value is not True else ""
        elif key in {"--image", "--first-frame"}:
            if value is True or not value:
                raise ValueError("--image 需要图片 URL 或本地路径。")
            first_frame = str(value)
        elif key[2:].lower() in TEMPLATE_ALIASES:
            if value is True:
                raise ValueError(f"{key} 需要变量内容。")
            template_values[TEMPLATE_ALIASES[key[2:].lower()]] = str(value)
        else:
            if key[2:] in {"images", "audios", "videos", "keyframes", "extra_body"} and isinstance(value, str) and value.startswith(("[", "{")):
                try:
                    value = json.loads(value)
                except ValueError as exc:
                    raise ValueError(f"{key} 的 JSON 格式无效。") from exc
            extra[key[2:]] = value
        index += 1
    request_prompt = remove_spans(raw_text, removed)
    request_prompt = re.sub(r"[ \t]+", " ", request_prompt).strip()
    return request_prompt, VideoGenerateRequest(
        prompt=request_prompt,
        duration=duration,
        size=size,
        first_frame=first_frame,
        extra=extra,
        metadata={"template_values": template_values, "template_randomize": randomize,
                  "duration_explicit": _has_explicit_duration(text)},
    )


@register(PLUGIN_NAME, PLUGIN_AUTHOR, f"{PLUGIN_DISPLAY_NAME} v{PLUGIN_VERSION}", PLUGIN_VERSION)
class SelfieVideoPlugin(Star):
    def __init__(self, context: Context, config: Optional[dict] = None):
        super().__init__(context)
        native = config_to_dict(config)
        data_root = str(get_astrbot_data_path())
        self.data_dir = os.path.join(data_root, "plugin_data", PLUGIN_NAME)
        self.video_dir = os.path.join(self.data_dir, "videos")
        os.makedirs(self.video_dir, exist_ok=True)
        self.plugin_root = os.path.dirname(os.path.abspath(__file__))
        self.config_path = os.path.join(self.data_dir, PLUGIN_CONFIG_FILENAME)
        self._config_lock = threading.RLock()
        self._submit_lock = threading.Lock()
        self._video_prune_lock = threading.Lock()
        existing = _load_json(self.config_path)
        if not existing:
            existing = normalize_config({})
            _save_json(self.config_path, existing)
        native_web = native.get("web") if isinstance(native.get("web"), dict) else {}
        if native_web:
            saved_web = existing.get("web") if isinstance(existing.get("web"), dict) else {}
            existing["web"] = {**saved_web, **native_web}
            if (
                str(native_web.get("token") or "").strip().lower() == "changeme"
                and str(saved_web.get("token") or "").strip().lower() not in {"", "changeme"}
            ):
                existing["web"]["token"] = saved_web["token"]
        self.settings = normalize_config(existing)
        self.video_backup = VideoBackupManager(
            self.data_dir,
            self.video_dir,
            os.path.join(self.data_dir, "video_jobs.sqlite3"),
        )
        self.video_backup.apply_pending_restore()
        self.store = VideoJobStore(os.path.join(self.data_dir, "video_jobs.sqlite3"))
        self.video_presets = VideoPresetStore(self.data_dir)
        self.store.recover_interrupted()
        self._slot_condition = asyncio.Condition()
        self._active_job_count = 0
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running: Dict[str, asyncio.Task] = {}
        self._web_server: Optional[VideoWebServer] = None
        self.dashboard_api = SelfieVideoDashboardAPI(self)
        self.dashboard_api.register()

    def get_settings_snapshot(self) -> Dict[str, Any]:
        with self._config_lock:
            return json.loads(json.dumps(self.settings))

    def replace_settings(self, settings: Dict[str, Any]) -> None:
        normalized = normalize_config(settings)
        with self._config_lock:
            _save_json(self.config_path, normalized)
            self.settings = normalized
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._wake_slot_waiters)

    def _concurrency_limit(self) -> int:
        try:
            value = int(self.get_settings_snapshot()["video"].get("max_concurrent_tasks", 1))
        except (TypeError, ValueError):
            value = 1
        return max(1, min(5, value))

    async def _notify_slot_waiters(self) -> None:
        async with self._slot_condition:
            self._slot_condition.notify_all()

    def _wake_slot_waiters(self) -> None:
        if self._loop and self._loop.is_running():
            self._loop.create_task(self._notify_slot_waiters())

    @asynccontextmanager
    async def _job_slot(self):
        async with self._slot_condition:
            await self._slot_condition.wait_for(
                lambda: self._active_job_count < self._concurrency_limit()
            )
            self._active_job_count += 1
        try:
            yield
        finally:
            async with self._slot_condition:
                self._active_job_count -= 1
                self._slot_condition.notify_all()

    def submit_job(
        self,
        owner_id: str,
        request: VideoGenerateRequest,
        targets: list,
        event: Any = None,
    ) -> str:
        return self.submit_batch(owner_id, request, targets, 1, event)[0]

    def prepare_video_request(self, request: VideoGenerateRequest) -> VideoGenerateRequest:
        request = copy.deepcopy(request)
        if request.metadata.get("prepared"):
            return request
        metadata = request.metadata
        original = request.prompt
        name, preset, tail = self.video_presets.resolve(original)
        if preset:
            request.prompt = " ".join(part for part in (preset.prompt, tail) if part)
            if not metadata.get("duration_explicit", True) and preset.duration:
                request.duration = preset.duration
        values = {"duration": str(request.duration), **metadata.get("template_values", {})}
        rendered = render_prompt_template(request.prompt, values, bool(metadata.get("template_randomize")))
        storyboard = parse_video_storyboard(rendered["prompt"], request.duration)
        request.prompt = storyboard["prompt"]
        metadata.update({"prepared": True, "original_prompt": original, "preset_name": name,
                         "template": rendered, "storyboard": storyboard})
        return request

    def _persona_first_frame(self, settings: Dict[str, Any]) -> str:
        source = persona_image_source(settings.get("video", {}), str(get_astrbot_data_path()))
        if re.match(r"^https?://", source, re.I) or source.lower().startswith("data:image/"):
            return source
        return _local_image_data_url(source)

    def submit_batch(
        self,
        owner_id: str,
        request: VideoGenerateRequest,
        targets: list,
        count: int,
        event: Any = None,
    ) -> list[str]:
        batch_size = _bounded_int(count, 1, 1, 5)
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        if current_loop is not None and (self._loop is None or not self._loop.is_running()):
            self._loop = current_loop
        loop = current_loop if current_loop is self._loop else self._loop
        if loop is None or not loop.is_running():
            raise RuntimeError("视频任务调度器尚未就绪，请稍后重试。")
        if not targets:
            raise ValueError("没有可用视频渠道，请先配置 video_channels。")

        owner_id = str(owner_id)
        video_settings = self.get_settings_snapshot().get("video", {})
        if not video_settings.get("enable", True):
            raise RuntimeError("视频生成当前已关闭。")
        request = self.prepare_video_request(request)
        build_create_payload(targets[0], request)
        max_pending = _bounded_int(video_settings.get("max_pending_tasks", 20), 20, 1, 1000)
        cooldown = _bounded_int(video_settings.get("user_cooldown_seconds", 5), 5, 0, 86400)
        job_ids: list[str] = []
        with self._submit_lock:
            if self.video_backup.restore_pending:
                raise RuntimeError("视频数据恢复已准备，请重启插件后继续生成任务。")
            if self.store.active_count() + batch_size > max_pending:
                raise RuntimeError(f"视频任务队列已满（最多 {max_pending} 个待处理任务），请稍后重试。")
            last_created = self.store.latest_created_at(owner_id)
            remaining = cooldown - (time.time() - last_created) if last_created else 0
            if remaining > 0:
                raise RuntimeError(f"提交过于频繁，请在 {int(remaining) + 1} 秒后重试。")
            try:
                for _ in range(batch_size):
                    job_id = secrets.token_hex(6).upper()
                    self.store.create(job_id, owner_id, request.prompt, _request_data(request))
                    job_ids.append(job_id)
                    self.store.update(
                        job_id,
                        channel_name=targets[0].channel_name,
                        model=targets[0].model,
                    )
            except Exception:
                for job_id in job_ids:
                    self.store.update_if_status(
                        job_id, ["queued"], status="cancelled", error="批量任务提交失败"
                    )
                raise
        for job_id in job_ids:
            if current_loop is loop:
                self._start_job(job_id, owner_id, event, copy.deepcopy(request), targets)
            else:
                loop.call_soon_threadsafe(
                    self._start_job, job_id, owner_id, event, copy.deepcopy(request), targets
                )
        return job_ids

    def prepare_video_backup_restore(self, *, backup_id: str = "", upload: Any = None) -> Dict[str, Any]:
        with self._submit_lock:
            if self.video_backup.restore_pending:
                raise VideoBackupError("已有待应用的恢复，请重启插件")
            if self.store.active_count():
                raise VideoBackupError("请等待视频生成任务完成后再准备恢复")
            with self._video_prune_lock:
                if upload is not None:
                    return self.video_backup.prepare_restore_upload(upload)
                return self.video_backup.prepare_restore(backup_id)

    def _start_job(
        self,
        job_id: str,
        owner_id: str,
        event: Any,
        request: VideoGenerateRequest,
        targets: list,
    ) -> None:
        row = self.store.get(job_id)
        if not row or row.get("status") != "queued":
            return
        self._running[job_id] = asyncio.create_task(
            self._run_job(job_id, owner_id, event, request, targets)
        )

    def cancel_job(self, job_id: str, *, owner_id: Optional[str] = None) -> bool:
        row = self.store.get(job_id, owner_id=owner_id)
        if not row or row.get("status") not in {"queued", "running"}:
            return False
        if not self.store.update_if_status(
            job_id, ["queued", "running"], status="cancelled", error="用户取消"
        ):
            return False
        loop = self._loop
        if loop and loop.is_running():
            def cancel_running() -> None:
                task = self._running.get(job_id)
                if task and not task.done():
                    task.cancel()
            loop.call_soon_threadsafe(cancel_running)
        return True

    def retry_job(self, job_id: str, *, owner_id: Optional[str] = None, event: Any = None) -> str:
        row = self.store.get(job_id, owner_id=owner_id)
        if not row:
            raise ValueError("视频记录不存在或无权访问。")
        if row.get("status") in {"queued", "running"}:
            raise ValueError("任务仍在运行，不能重复提交。")
        targets = select_video_targets(self.get_settings_snapshot())
        if not targets:
            raise ValueError("没有可用视频渠道，请先配置 video_channels。")
        return self.submit_job(
            str(row.get("owner_id") or owner_id or "unknown"),
            _request_from_row(row),
            targets,
            event,
        )

    async def initialize(self) -> None:
        self._loop = asyncio.get_running_loop()
        await asyncio.to_thread(self._prune_video_assets)
        web = self.settings.get("web", {})
        if not web.get("enable", True):
            return
        token = str(web.get("token") or "").strip()
        if not token or token.lower() == "changeme":
            token = secrets.token_urlsafe(24)
            self.settings["web"] = {**web, "token": token}
            _save_json(self.config_path, self.settings)
            logger.info("Selfie Video 管理面板已生成随机 Token；可在插件配置文件中查看。")
        host = str(web.get("host") or "127.0.0.1").strip() or "127.0.0.1"
        try:
            port = max(1, min(65535, int(web.get("port", 14515))))
            self._web_server = VideoWebServer(self)
            self._web_server.start(host, port)
            logger.info("Selfie Video 管理面板已启动: http://%s:%s/", host, port)
        except Exception:
            logger.exception("Selfie Video 管理面板启动失败")

    def _authorized(self, event: Any) -> bool:
        sender = ""
        method = getattr(event, "get_sender_id", None)
        try:
            sender = str(method() if callable(method) else "")
        except Exception:
            pass
        permission = self.get_settings_snapshot().get("permission", {})
        blocked = _split_values(permission.get("blocked_users"))
        usable = _split_values(permission.get("usable_users"))
        if sender and sender in blocked:
            return False
        return not usable or sender in usable

    async def _send(self, event: Any, text: str) -> None:
        try:
            await event.send(event.plain_result(text))
        except Exception:
            logger.exception("视频任务通知发送失败")

    async def _send_video(self, event: Any, path: str, prompt: str) -> None:
        if event is None:
            return
        await self._send(event, f"视频生成完成：{prompt[:80]}")
        try:
            from astrbot.api.message_components import Video

            await event.send(event.chain_result([Video(file=path)]))
        except Exception as exc:
            logger.warning("视频消息段发送失败: %s", exc)
            await self._send(event, f"视频文件已保存：{path}")

    async def _run_job(
        self,
        job_id: str,
        owner_id: str,
        event: Any,
        request: VideoGenerateRequest,
        targets: list,
    ) -> None:
        try:
            async with self._job_slot():
                if not self.store.update_if_status(job_id, ["queued"], status="running"):
                    return
                generation_request = copy.deepcopy(request)
                generation_request.prompt, translation = await translate_video_prompt(
                    self.context, generation_request.prompt, self.get_settings_snapshot().get("video", {}), event,
                )
                if translation.get("error"):
                    logger.warning("视频任务 %s 英文提示词转换失败，使用原文：%s", job_id, translation["error"])
                result = await generate_video_with_fallback(
                    targets,
                    generation_request,
                    output_dir=self.video_dir,
                )
            completed = self.store.update_if_status(
                job_id,
                ["running"],
                status="succeeded",
                channel_name=result.channel_name,
                model=result.used_model,
                video_path=result.video_path,
                video_url=result.video_url,
            )
            if completed:
                await self._send_video(event, result.video_path, request.prompt)
                await asyncio.to_thread(self._prune_video_assets)
        except asyncio.CancelledError:
            self.store.update_if_status(
                job_id, ["queued", "running"], status="cancelled", error="用户取消"
            )
            raise
        except VideoGenerationError as exc:
            failed = self.store.update_if_status(
                job_id, ["queued", "running"], status="failed", error=str(exc)
            )
            if failed and event is not None:
                await self._send(event, f"视频生成失败（{exc.stage}）：{exc}")
        except Exception as exc:
            safe_error = f"{type(exc).__name__}: {exc}"
            for target in targets:
                safe_error = _redact(safe_error, target)
            safe_error = safe_error[:800]
            logger.error("视频任务异常，任务号 %s，错误类型 %s", job_id, type(exc).__name__)
            failed = self.store.update_if_status(
                job_id, ["queued", "running"], status="failed", error=safe_error
            )
            if failed and event is not None:
                await self._send(event, "视频生成失败，请查看任务记录。")
        finally:
            self._running.pop(job_id, None)

    async def _handle_video_command(
        self,
        event: AstrMessageEvent,
        command_name: str,
        mode: str,
        p1: str = "",
        p2: str = "",
        p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        if not self._authorized(event):
            yield event.plain_result("当前账号没有使用视频生成的权限。")
            return
        text = _message_text(event, p1, p2, p3, command_name=command_name)
        if not text or text in {"help", "帮助", "--help"}:
            yield event.plain_result(
                f"用法：/{command_name} 提示词 [--duration 5] [--size 16:9] [--image 图片URL] [-c 2]。"
            )
            return
        settings = self.get_settings_snapshot()
        if not settings.get("video", {}).get("enable", True):
            yield event.plain_result("视频生成当前已关闭。")
            return
        default_duration = _bounded_int(settings["video"].get("default_duration", 5), 5, 1, 60)
        try:
            request_text, batch_count = _extract_batch_count(text)
            _, request = _parse_request(request_text, default_duration)
            request = self.prepare_video_request(request)
        except ValueError as exc:
            yield event.plain_result(str(exc))
            return
        prompt = request.prompt
        if not prompt:
            yield event.plain_result("请提供视频提示词。")
            return

        explicit_image = request.first_frame
        explicit_media = has_media_input(request)
        used_persona = mode == "persona"
        if mode == "text" and explicit_media:
            yield event.plain_result("文生视频不能包含图片或其他参考媒体；需要图片时请使用 /图生视频。")
            return
        if mode == "text":
            request.media_mode = "text"
        elif mode == "persona":
            if explicit_media:
                yield event.plain_result("形象视频只使用当前形象图；需要指定其他图片时请使用 /图生视频。")
                return
            request.first_frame = self._persona_first_frame(settings)
            if not request.first_frame:
                yield event.plain_result("没有可用形象图；请在生成设置指定形象图片，或在生图插件中使用 /形象设置 选择形象图。")
                return
        else:
            if explicit_image:
                is_remote = re.match(r"^https?://", explicit_image, re.I)
                is_data_url = explicit_image.lower().startswith("data:image/")
                normalized = explicit_image if is_remote or is_data_url else _local_image_data_url(explicit_image)
                if not normalized:
                    yield event.plain_result("无法读取 --image 图片；请使用可访问的图片 URL 或有效的本地图片文件。")
                    return
                request.first_frame = normalized
            elif not explicit_media:
                image_references, found_image = await _video_image_references(event)
                if image_references:
                    request.first_frame = image_references[0]
                elif mode == "image" or found_image:
                    yield event.plain_result(
                        "图生视频需要附图或引用图片；支持公开图片 URL 和可读取的本地图片，请使用 /文生视频 生成纯文字视频。"
                    )
                    return
                elif mode == "auto" and prompt_requests_persona(prompt):
                    request.first_frame = self._persona_first_frame(settings)
                    if not request.first_frame:
                        yield event.plain_result("这段视频要求使用当前形象图，请先设置形象图片，或改用 /文生视频。")
                        return
                    used_persona = True
            if mode == "image" and not has_media_input(request, image_only=True):
                yield event.plain_result("图生视频需要图片；请附图、引用图片或使用 --image。")
                return

        if str(request.extra.get("mode") or "").strip().lower() == "text" and has_media_input(request):
            yield event.plain_result("当前请求指定了文生视频模式，但同时包含图片；请移除 --mode text。")
            return
        targets = select_video_targets(settings)
        if not targets:
            yield event.plain_result("没有可用视频渠道，请在插件配置中添加 video_channels。")
            return
        owner_id = _owner_id(event)
        self._loop = asyncio.get_running_loop()
        try:
            job_ids = (
                self.submit_batch(owner_id, request, targets, batch_count, event)
                if batch_count > 1
                else [self.submit_job(owner_id, request, targets, event)]
            )
        except (RuntimeError, ValueError, VideoGenerationError) as exc:
            yield event.plain_result(str(exc))
            return
        ids = "、".join(job_ids)
        mode_label = "形象图生视频" if used_persona else ("图生视频" if has_media_input(request, image_only=True) else ("参考生视频" if has_media_input(request) else "文生视频"))
        batch_label = f"（共 {len(job_ids)} 个）" if len(job_ids) > 1 else ""
        yield event.plain_result(f"{mode_label}任务已受理{batch_label}：{ids}。可用 /视频任务 查看状态。")

    @filter.command("视频")
    async def cmd_video(
        self,
        event: AstrMessageEvent,
        p1: str = "",
        p2: str = "",
        p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        async for item in self._handle_video_command(event, "视频", "auto", p1, p2, p3):
            yield item

    @filter.command("图生视频")
    async def cmd_i2v(
        self,
        event: AstrMessageEvent,
        p1: str = "",
        p2: str = "",
        p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        async for item in self._handle_video_command(event, "图生视频", "image", p1, p2, p3):
            yield item

    @filter.command("文生视频")
    async def cmd_t2v(
        self,
        event: AstrMessageEvent,
        p1: str = "",
        p2: str = "",
        p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        async for item in self._handle_video_command(event, "文生视频", "text", p1, p2, p3):
            yield item

    @filter.command("形象视频")
    async def cmd_persona_video(
        self, event: AstrMessageEvent, p1: str = "", p2: str = "", p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        async for item in self._handle_video_command(event, "形象视频", "persona", p1, p2, p3):
            yield item

    @filter.command("看看视频")
    async def cmd_look_video(
        self, event: AstrMessageEvent, p1: str = "", p2: str = "", p3: str = "",
    ) -> AsyncGenerator[Any, None]:
        async for item in self._handle_video_command(event, "看看视频", "persona", p1, p2, p3):
            yield item

    @filter.command("视频任务")
    async def cmd_video_tasks(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        if not self._authorized(event):
            yield event.plain_result("当前账号没有查看视频任务的权限。")
            return
        rows = self.store.list_active(owner_id=_owner_id(event))
        if not rows:
            yield event.plain_result("当前没有进行中的视频任务。")
            return
        lines = [f"{row['id']}  {row['status']}  {row['prompt'][:50]}" for row in rows]
        yield event.plain_result("\n".join(lines))

    @filter.command("视频取消")
    async def cmd_video_cancel(self, event: AstrMessageEvent, job_id: str = "") -> AsyncGenerator[Any, None]:
        if not self._authorized(event):
            yield event.plain_result("当前账号没有取消视频任务的权限。")
            return
        target_id = str(job_id or "").strip().upper()
        if not target_id:
            yield event.plain_result("用法：/视频取消 任务号")
            return
        if not self.cancel_job(target_id, owner_id=_owner_id(event)):
            yield event.plain_result("没有找到你正在运行的这个视频任务。")
            return
        yield event.plain_result(f"已请求取消任务 {target_id}。上游已受理的生成可能仍会继续计费。")

    @filter.command("视频重试")
    async def cmd_video_retry(self, event: AstrMessageEvent, job_id: str = "") -> AsyncGenerator[Any, None]:
        if not self._authorized(event):
            yield event.plain_result("当前账号没有重试视频任务的权限。")
            return
        target_id = str(job_id or "").strip().upper()
        if not target_id:
            yield event.plain_result("用法：/视频重试 任务号")
            return
        self._loop = asyncio.get_running_loop()
        try:
            new_id = self.retry_job(target_id, owner_id=_owner_id(event), event=event)
        except (RuntimeError, ValueError) as exc:
            yield event.plain_result(str(exc))
            return
        yield event.plain_result(f"已重新提交为新任务：{new_id}。")

    @filter.command("视频记录")
    async def cmd_video_records(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        if not self._authorized(event):
            yield event.plain_result("当前账号没有查看视频记录的权限。")
            return
        rows = self.store.list_recent(owner_id=_owner_id(event), limit=10)
        if not rows:
            yield event.plain_result("还没有视频生成记录。")
            return
        lines = []
        for row in rows:
            line = f"{row['id']}  {row['status']}  {row['prompt'][:45]}"
            if row["status"] == "succeeded" and not row.get("video_path"):
                line += "（视频文件已清理）"
            if row.get("error"):
                line += f"\n  错误：{row['error'][:120]}"
            lines.append(line)
        yield event.plain_result("\n".join(lines))

    def _is_admin_event(self, event: Any) -> bool:
        role = str(getattr(event, "role", "") or "").lower().strip()
        sender = getattr(event, "sender", None)
        sender_role = str(getattr(sender, "role", "") or "").lower().strip()
        return role in {"admin", "owner"} or sender_role in {"admin", "owner"}

    def _video_preset_list_text(self) -> str:
        presets = self.video_presets.list()
        lines = [f"视频预设（{len(presets)}）", "", "用法：/视频 预设名 额外描述"]
        if not presets:
            lines.append("暂无预设。管理员可用 /视频预设 添加 名称:提示词 添加预设。")
        else:
            lines.extend(
                f"{index}. {name}" + (f"（{preset.duration}s）" if preset.duration else "")
                for index, (name, preset) in enumerate(presets, start=1)
            )
        lines.append("管理员：/视频预设 查看 名称、/视频预设 删除 名称")
        return "\n".join(lines)

    @filter.command("视频预设", prefix_optional=True)
    async def cmd_video_presets(
        self,
        event: AstrMessageEvent,
        p1: str = "",
        p2: str = "",
        p3: str = "",
        p4: str = "",
        p5: str = "",
        p6: str = "",
        p7: str = "",
        p8: str = "",
        p9: str = "",
        p10: str = "",
    ) -> AsyncGenerator[Any, None]:
        text = _message_text(event, p1, p2, p3, p4, p5, p6, p7, p8, p9, p10, command_name="视频预设")
        if not text or text.lower() in {"list", "列表"}:
            yield event.plain_result(self._video_preset_list_text())
            return
        head, _, tail = text.partition(" ")
        head = head.strip().lower()
        tail = tail.strip()
        if head in {"添加", "新增", "add"}:
            if not self._is_admin_event(event):
                yield event.plain_result("仅管理员可以管理视频预设。")
                return
            try:
                _, message = self.video_presets.add(tail)
            except OSError:
                message = "视频预设保存失败，请检查数据目录权限与存储空间。"
            except RuntimeError as exc:
                message = str(exc)
            yield event.plain_result(message)
            return
        if head in {"删除", "移除", "delete", "remove"}:
            if not self._is_admin_event(event):
                yield event.plain_result("仅管理员可以管理视频预设。")
                return
            try:
                _, message = self.video_presets.remove(tail)
            except OSError:
                message = "视频预设保存失败，请检查数据目录权限与存储空间。"
            except RuntimeError as exc:
                message = str(exc)
            yield event.plain_result(message)
            return
        if head in {"查看", "详情", "view", "detail"}:
            if not self._is_admin_event(event):
                yield event.plain_result("仅管理员可以查看视频预设提示词。")
                return
            preset = dict(self.video_presets.list()).get(tail)
            if not preset:
                yield event.plain_result(f"预设不存在：{tail}")
                return
            duration = f"\n默认时长：{preset.duration}s" if preset.duration else ""
            yield event.plain_result(f"{tail}\n提示词：{preset.prompt}{duration}")
            return
        yield event.plain_result(self._video_preset_list_text())

    def _prune_video_assets(self) -> None:
        video = self.get_settings_snapshot().get("video", {})
        keep = _bounded_int(video.get("max_saved_videos", 100), 100, 1, 10000)
        root = os.path.realpath(self.video_dir)
        with self._video_prune_lock:
            try:
                stale_rows = self.store.list_video_paths_to_prune(keep)
            except sqlite3.Error:
                logger.warning("无法读取视频保留记录；本次跳过文件清理。")
                return
            for row in stale_rows:
                path = os.path.realpath(row["video_path"])
                try:
                    if os.path.commonpath([root, path]) != root:
                        continue
                except ValueError:
                    continue
                try:
                    if os.path.isfile(path):
                        os.remove(path)
                    self.store.clear_video_path(row["id"], row["video_path"])
                except (OSError, sqlite3.Error) as exc:
                    logger.warning("视频保留清理失败（%s）；记录仍保留。", type(exc).__name__)

    async def terminate(self) -> None:
        if self._web_server:
            self._web_server.stop()
            self._web_server = None
        for task in list(self._running.values()):
            task.cancel()
        if self._running:
            await asyncio.gather(*self._running.values(), return_exceptions=True)

    @filter.command("视频帮助")
    async def cmd_video_help(self, event: AstrMessageEvent) -> AsyncGenerator[Any, None]:
        yield event.plain_result(
            "用法：/视频 提示词 [--duration 5/时长8秒] [--size 16:9] [--image 图片URL] [-c 2]\n"
            "/图生视频 提示词（需要附图或引用图）；/文生视频 提示词（仅文字）；/形象视频 提示词；/看看视频 提示词。\n"
            "模板变量：{角色} {服饰} {场景} {动作} {镜头} {视角} {构图} {光线}；--随机变量填充缺省变量；多行分镜按行生成。\n"
            "/视频预设 查看和管理提示词预设。\n"
            "/视频任务 查看进行中任务；/视频取消 任务号；/视频重试 任务号；/视频记录 查看历史。"
        )

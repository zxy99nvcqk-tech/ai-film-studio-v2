"""Stdlib configuration loader and secret masking for ai-film-studio-v2."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "studio_v2.json"
DEFAULT_ENV_PATH = REPO_ROOT / ".env"

DEFAULT_SPATIAL_PRESETS: dict[str, str] = {
    "indoor_wooden": "highpass=f=90,lowpass=f=12000,aecho=0.8:0.88:18:0.18",
    "cave_echo": "highpass=f=110,lowpass=f=9500,aecho=0.8:0.85:55|95:0.35|0.22",
    "open_field": "highpass=f=100,lowpass=f=10500,aecho=0.8:0.9:12:0.06",
    "courtyard_night": "highpass=f=95,lowpass=f=10000,aecho=0.8:0.88:32:0.15",
    "studio_clean": "highpass=f=80,lowpass=f=16000",
}

DEFAULT_SIZE_PRESETS: dict[str, str] = {
    "16:9": "1280x720",
    "9:16": "768x1344",
    "3:4": "768x1024",
    "1:1": "1024x1024",
    "21:9": "1344x576",
}


def redact_secret(text: str, *secrets: str) -> str:
    """Replace any provided non-empty secret strings in text with '***'."""
    out = str(text or "")
    for secret in secrets:
        if secret:
            out = out.replace(secret, "***")
    return out


def parse_dotenv(env_path: Path | None = None) -> dict[str, str]:
    """Minimal stdlib .env parser (supports KEY=VAL and optional single/double quotes)."""
    target = env_path if env_path is not None else DEFAULT_ENV_PATH
    if not target.is_file():
        return {}
    result: dict[str, str] = {}
    for raw_line in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        if len(val) >= 2 and ((val[0] == val[-1] == '"') or (val[0] == val[-1] == "'")):
            val = val[1:-1]
        if key:
            result[key] = val
    return result


def _pick_str(
    env_key: str,
    dotenv_map: dict[str, str],
    cfg_val: Any,
    default: str,
) -> str:
    proc = (os.environ.get(env_key) or "").strip()
    if proc:
        return proc
    dot = (dotenv_map.get(env_key) or "").strip()
    if dot:
        return dot
    if cfg_val is not None and str(cfg_val).strip():
        return str(cfg_val).strip()
    return default


def _pick_int(
    env_key: str,
    dotenv_map: dict[str, str],
    cfg_val: Any,
    default: int,
) -> int:
    raw = _pick_str(env_key, dotenv_map, cfg_val, "")
    if raw:
        try:
            return int(raw)
        except ValueError:
            pass
    if isinstance(cfg_val, int):
        return cfg_val
    return default


@dataclass
class LocalLLMConfig:
    base_url: str = "http://127.0.0.1:8000/v1"
    api_key: str = ""
    default_model: str = "tenet"
    analysis_model: str = "qwen4-35b"
    routing_model: str = "qwen3.8-flash-next"
    timeout_sec: int = 180
    temperatures: dict[str, float] = field(
        default_factory=lambda: {"copywriting": 0.7, "analysis": 0.4, "routing": 0.2}
    )
    fallback_order: dict[str, list[str]] = field(
        default_factory=lambda: {
            "copywriting": ["tenet", "qwen4-35b"],
            "analysis": ["qwen4-35b", "tenet"],
            "routing": ["qwen3.8-flash-next", "tenet"],
        }
    )

    def __repr__(self) -> str:
        masked = "***" if self.api_key else ""
        return (
            f"LocalLLMConfig(base_url={self.base_url!r}, api_key={masked!r}, "
            f"default_model={self.default_model!r}, analysis_model={self.analysis_model!r}, "
            f"routing_model={self.routing_model!r}, timeout_sec={self.timeout_sec!r})"
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "default_model": self.default_model,
            "analysis_model": self.analysis_model,
            "routing_model": self.routing_model,
            "timeout_sec": self.timeout_sec,
            "temperatures": dict(self.temperatures),
            "fallback_order": {k: list(v) for k, v in self.fallback_order.items()},
        }


@dataclass
class LocalImageConfig:
    base_url: str = "http://127.0.0.1:8189/v1"
    api_key: str = ""
    endpoint: str = "/images/generations"
    fast_model: str = "z-image-turbo"
    hq_model: str = "qwen-image-2.1-uncensored"
    fast_attempts_limit: int = 4
    max_local_attempts: int = 10
    builtin_fallback_unlock_after: int = 10
    timeout_sec: int = 300
    size_presets: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_SIZE_PRESETS))

    def __repr__(self) -> str:
        masked = "***" if self.api_key else ""
        return (
            f"LocalImageConfig(base_url={self.base_url!r}, api_key={masked!r}, "
            f"endpoint={self.endpoint!r}, fast_model={self.fast_model!r}, "
            f"hq_model={self.hq_model!r}, max_local_attempts={self.max_local_attempts!r})"
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "endpoint": self.endpoint,
            "fast_model": self.fast_model,
            "hq_model": self.hq_model,
            "fast_attempts_limit": self.fast_attempts_limit,
            "max_local_attempts": self.max_local_attempts,
            "builtin_fallback_unlock_after": self.builtin_fallback_unlock_after,
            "timeout_sec": self.timeout_sec,
            "size_presets": dict(self.size_presets),
        }


@dataclass
class MiniMaxConfig:
    api_key: str = ""
    group_id: str = ""
    base_url: str = "https://api.minimax.chat/v1"
    default_model: str = "MiniMax-Hailuo-2.3"
    submit_endpoint: str = "/video_generation"
    query_endpoint: str = "/query/video_generation"
    file_retrieve_endpoint: str = "/files/retrieve"
    tts_endpoint: str = "/t2a_v2"
    tts_model: str = "speech-02-hd"
    default_voice_id: str = "male-qn-qingse"
    poll_interval_sec: int = 10
    poll_timeout_sec: int = 600

    def __repr__(self) -> str:
        masked = "***" if self.api_key else ""
        return (
            f"MiniMaxConfig(base_url={self.base_url!r}, api_key={masked!r}, "
            f"group_id={self.group_id!r}, default_model={self.default_model!r}, "
            f"tts_model={self.tts_model!r})"
        )

    def public_dict(self) -> dict[str, Any]:
        return {
            "base_url": self.base_url,
            "api_key_set": bool(self.api_key),
            "group_id_set": bool(self.group_id),
            "default_model": self.default_model,
            "tts_model": self.tts_model,
            "default_voice_id": self.default_voice_id,
        }


@dataclass
class StudioConfig:
    llm: LocalLLMConfig
    image: LocalImageConfig
    minimax: MiniMaxConfig
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def spatial_presets(self) -> dict[str, str]:
        audio = self.raw.get("audio") or {}
        presets = dict(DEFAULT_SPATIAL_PRESETS)
        for k, v in (audio.get("spatial_presets") or {}).items():
            if str(k).strip() and str(v).strip():
                presets[str(k).strip()] = str(v).strip()
        return presets

    def public_dict(self) -> dict[str, Any]:
        return {
            "llm": self.llm.public_dict(),
            "image": self.image.public_dict(),
            "minimax": self.minimax.public_dict(),
            "video_default_provider": (self.raw.get("video_providers") or {}).get("default", "chatcut_mcp"),
            "editor_default_adapter": (self.raw.get("editor_adapters") or {}).get("default", "chatcut_mcp"),
        }


def load_studio_config(
    config_path: Path | None = None,
    env_path: Path | None = None,
) -> StudioConfig:
    """Load StudioConfig with precedence: os.environ > .env > config/studio_v2.json > defaults."""
    cfg_file = config_path if config_path is not None else DEFAULT_CONFIG_PATH
    raw: dict[str, Any] = {}
    if cfg_file.is_file():
        raw = json.loads(cfg_file.read_text(encoding="utf-8"))
    dotenv_map = parse_dotenv(env_path)

    llm_raw = raw.get("local_llm") or {}
    roles = llm_raw.get("roles") or {}
    copy_r = roles.get("copywriting") or {}
    ana_r = roles.get("analysis") or {}
    route_r = roles.get("routing") or {}

    default_model = _pick_str("LOCAL_LLM_MODEL", dotenv_map, copy_r.get("model") or llm_raw.get("default_model"), "tenet")
    analysis_model = _pick_str("LOCAL_LLM_ANALYSIS_MODEL", dotenv_map, ana_r.get("model"), "qwen4-35b")
    routing_model = _pick_str("LOCAL_LLM_ROUTING_MODEL", dotenv_map, route_r.get("model"), "qwen3.8-flash-next")
    fb_raw = llm_raw.get("fallback_order") or {}
    llm_cfg = LocalLLMConfig(
        base_url=_pick_str("LOCAL_LLM_BASE_URL", dotenv_map, llm_raw.get("base_url"), "http://127.0.0.1:8000/v1").rstrip("/"),
        api_key=_pick_str("LOCAL_LLM_API_KEY", dotenv_map, llm_raw.get("api_key"), ""),
        default_model=default_model,
        analysis_model=analysis_model,
        routing_model=routing_model,
        timeout_sec=_pick_int("LOCAL_LLM_TIMEOUT_SEC", dotenv_map, llm_raw.get("timeout_sec"), 180),
        temperatures={
            "copywriting": float(copy_r.get("temperature", 0.7)),
            "analysis": float(ana_r.get("temperature", 0.4)),
            "routing": float(route_r.get("temperature", 0.2)),
        },
        fallback_order={
            "copywriting": [str(x) for x in (fb_raw.get("copywriting") or [default_model, analysis_model])],
            "analysis": [str(x) for x in (fb_raw.get("analysis") or [analysis_model, default_model])],
            "routing": [str(x) for x in (fb_raw.get("routing") or [routing_model, default_model])],
        },
    )

    img_raw = raw.get("local_image") or {}
    endpoint = str(img_raw.get("endpoint") or "/images/generations")
    if not endpoint.startswith("/"):
        endpoint = f"/{endpoint}"
    presets = dict(DEFAULT_SIZE_PRESETS)
    for k, v in (img_raw.get("size_presets") or {}).items():
        if str(k).strip() and str(v).strip():
            presets[str(k).strip().lower()] = str(v).strip()

    img_cfg = LocalImageConfig(
        base_url=_pick_str("LOCAL_IMAGE_BASE_URL", dotenv_map, img_raw.get("base_url"), "http://127.0.0.1:8189/v1").rstrip("/"),
        api_key=_pick_str("LOCAL_IMAGE_API_KEY", dotenv_map, img_raw.get("api_key"), ""),
        endpoint=endpoint,
        fast_model=_pick_str("LOCAL_IMAGE_FAST_MODEL", dotenv_map, img_raw.get("fast_model"), "z-image-turbo"),
        hq_model=_pick_str("LOCAL_IMAGE_HQ_MODEL", dotenv_map, img_raw.get("hq_model"), "qwen-image-2.1-uncensored"),
        fast_attempts_limit=int(img_raw.get("fast_attempts_limit", 4)),
        max_local_attempts=int(img_raw.get("max_local_attempts", 10)),
        builtin_fallback_unlock_after=int(img_raw.get("builtin_fallback_unlock_after", 10)),
        timeout_sec=_pick_int("LOCAL_IMAGE_TIMEOUT_SEC", dotenv_map, img_raw.get("timeout_sec"), 300),
        size_presets=presets,
    )

    mm_raw = (raw.get("video_providers") or {}).get("minimax_h3_api") or {}
    mm_cfg = MiniMaxConfig(
        api_key=_pick_str("MINIMAX_API_KEY", dotenv_map, "", ""),
        group_id=_pick_str("MINIMAX_GROUP_ID", dotenv_map, "", ""),
        base_url=_pick_str("MINIMAX_VIDEO_BASE_URL", dotenv_map, mm_raw.get("base_url"), "https://api.minimax.chat/v1").rstrip("/"),
        default_model=str(mm_raw.get("default_model") or "MiniMax-Hailuo-2.3"),
        submit_endpoint=str(mm_raw.get("submit_endpoint") or "/video_generation"),
        query_endpoint=str(mm_raw.get("query_endpoint") or "/query/video_generation"),
        file_retrieve_endpoint=str(mm_raw.get("file_retrieve_endpoint") or "/files/retrieve"),
        tts_endpoint=str(mm_raw.get("tts_endpoint") or "/t2a_v2"),
        tts_model=_pick_str("MINIMAX_TTS_MODEL", dotenv_map, mm_raw.get("tts_model"), "speech-02-hd"),
        default_voice_id=_pick_str("MINIMAX_DEFAULT_VOICE_ID", dotenv_map, mm_raw.get("default_voice_id"), "male-qn-qingse"),
        poll_interval_sec=_pick_int("MINIMAX_POLL_INTERVAL_SEC", dotenv_map, mm_raw.get("poll_interval_sec"), 10),
        poll_timeout_sec=_pick_int("MINIMAX_POLL_TIMEOUT_SEC", dotenv_map, mm_raw.get("poll_timeout_sec"), 600),
    )

    return StudioConfig(llm=llm_cfg, image=img_cfg, minimax=mm_cfg, raw=raw)

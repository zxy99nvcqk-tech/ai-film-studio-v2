"""Stdlib OpenAI-compatible local LLM client with role routing for ai-film-studio-v2."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import Any

from .config import StudioConfig, load_studio_config, redact_secret

_THINK_RE = re.compile(r"<think>.*?</think>", flags=re.DOTALL | re.IGNORECASE)


def strip_think_blocks(text: str) -> str:
    """Remove <think>...</think> reasoning blocks and trim surrounding whitespace."""
    if not text:
        return ""
    return _THINK_RE.sub("", text).strip()


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _role_primary_model(cfg: StudioConfig, role: str) -> str:
    norm = (role or "copywriting").strip().lower()
    if norm == "analysis":
        return cfg.llm.analysis_model
    if norm == "routing":
        return cfg.llm.routing_model
    return cfg.llm.default_model


def _candidate_models(
    cfg: StudioConfig,
    role: str,
    explicit_model: str | None = None,
) -> list[str]:
    norm = (role or "copywriting").strip().lower()
    ordered: list[str] = []
    if explicit_model and explicit_model.strip():
        ordered.append(explicit_model.strip())
    else:
        ordered.append(_role_primary_model(cfg, norm))
        for fb in cfg.llm.fallback_order.get(norm, []):
            if fb and fb.strip():
                ordered.append(fb.strip())

    deduped: list[str] = []
    for item in ordered:
        if item not in deduped:
            deduped.append(item)
    return deduped


def check_llm_health(
    cfg: StudioConfig | None = None,
    timeout: int = 5,
) -> dict[str, Any]:
    """Probe local OpenAI-compatible /models endpoint without leaking secrets."""
    conf = cfg if cfg is not None else load_studio_config()
    url = f"{conf.llm.base_url}/models"
    req = urllib.request.Request(url, headers=_headers(conf.llm.api_key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="replace")
            data = json.loads(body) if body else {}
            models: list[str] = []
            for entry in data.get("data") or []:
                if isinstance(entry, dict) and entry.get("id"):
                    models.append(str(entry["id"]))
            return {
                "reachable": True,
                "status_code": status_code,
                "models": models,
                "base_url": conf.llm.base_url,
                "error": "",
            }
    except urllib.error.HTTPError as exc:
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err_body = str(exc)
        return {
            "reachable": False,
            "status_code": exc.code,
            "models": [],
            "base_url": conf.llm.base_url,
            "error": redact_secret(f"HTTP {exc.code}: {err_body}", conf.llm.api_key),
        }
    except Exception as exc:
        return {
            "reachable": False,
            "status_code": None,
            "models": [],
            "base_url": conf.llm.base_url,
            "error": redact_secret(str(exc), conf.llm.api_key),
        }


def _extract_content(payload: dict[str, Any]) -> str:
    choices = payload.get("choices") or []
    if not choices or not isinstance(choices[0], dict):
        return ""
    msg = choices[0].get("message")
    if isinstance(msg, dict):
        return str(msg.get("content") or "")
    return str(choices[0].get("text") or "")


def chat(
    prompt: str,
    *,
    role: str = "copywriting",
    system_prompt: str = "",
    model: str | None = None,
    temperature: float | None = None,
    max_tokens: int | None = None,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Call local chat completions with role-based routing and ordered fallback."""
    conf = cfg if cfg is not None else load_studio_config()
    norm_role = (role or "copywriting").strip().lower()
    candidates = _candidate_models(conf, norm_role, explicit_model=model)
    temp = (
        float(temperature)
        if temperature is not None
        else float(conf.llm.temperatures.get(norm_role, 0.7))
    )

    messages: list[dict[str, str]] = []
    if system_prompt:
        messages.append({"role": "system", "content": system_prompt})
    messages.append({"role": "user", "content": prompt})

    url = f"{conf.llm.base_url}/chat/completions"
    attempts: list[dict[str, Any]] = []
    last_error = ""

    for cand in candidates:
        body: dict[str, Any] = {
            "model": cand,
            "messages": messages,
            "temperature": temp,
        }
        if max_tokens is not None:
            body["max_tokens"] = int(max_tokens)

        raw_bytes = json.dumps(body, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=raw_bytes,
            headers=_headers(conf.llm.api_key),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=conf.llm.timeout_sec) as resp:
                resp_text = resp.read().decode("utf-8", errors="replace")
                parsed = json.loads(resp_text)
                raw_content = _extract_content(parsed)
                cleaned = strip_think_blocks(raw_content)
                attempts.append({"model": cand, "ok": True})
                return {
                    "ok": True,
                    "model": cand,
                    "role": norm_role,
                    "content": cleaned,
                    "raw_content": raw_content,
                    "attempts": attempts,
                    "error": "",
                }
        except urllib.error.HTTPError as exc:
            err_detail = ""
            try:
                err_detail = exc.read().decode("utf-8", errors="replace")[:300]
            except Exception:
                err_detail = str(exc)
            last_error = redact_secret(f"HTTP {exc.code}: {err_detail}", conf.llm.api_key)
            attempts.append({"model": cand, "ok": False, "error": last_error})
        except Exception as exc:
            last_error = redact_secret(str(exc), conf.llm.api_key)
            attempts.append({"model": cand, "ok": False, "error": last_error})

    return {
        "ok": False,
        "model": candidates[0] if candidates else "",
        "role": norm_role,
        "content": "",
        "raw_content": "",
        "attempts": attempts,
        "error": last_error or "All candidate models failed",
    }


def expand_shot_prompts(
    shot_list: list[dict[str, Any]],
    visual_bible: str = "",
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Expand high-level shot descriptions into generation-ready prompts using local copywriting LLM."""
    system = (
        "你是电影视听执行助理。严格依据导演分镜和视觉规范扩写生图/视频提示词，"
        "不得擅自更改道具、人物服装、朝代与机位约束。直接输出 JSON 数组。"
    )
    prompt = (
        f"视觉规范摘要:\n{visual_bible or '（无额外补充）'}\n\n"
        f"分镜列表:\n{json.dumps(shot_list, ensure_ascii=False, indent=2)}\n\n"
        "请为每个 shot 输出包含 shot_id, image_prompt, video_motion_prompt 的 JSON 数组。"
    )
    return chat(prompt, role="copywriting", system_prompt=system, cfg=cfg)


def format_subtitles(
    dialogue_lines: list[dict[str, Any]],
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Format raw dialogue lines into clean SRT subtitle blocks using local routing/copywriting LLM."""
    system = "你是专业字幕排版员。将台词严格转为标准 SRT 字幕文本，禁止改动台词本意与时间码。"
    prompt = (
        f"台词列表:\n{json.dumps(dialogue_lines, ensure_ascii=False, indent=2)}\n\n"
        "请直接输出标准 SRT 格式文本。"
    )
    return chat(prompt, role="routing", system_prompt=system, cfg=cfg)

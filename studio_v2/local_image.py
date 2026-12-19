"""Stdlib OpenAI Images-compatible client with 10-attempt escalation & fallback gate."""

from __future__ import annotations

import base64
import json
import os
import shutil
import tempfile
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config, redact_secret

MIN_IMAGE_BYTES = 1024


class GateError(RuntimeError):
    """Raised when built-in image fallback is requested before 10 rejected local attempts."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=f".{target.name}.")
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise


def _atomic_write_json(target: Path, payload: dict[str, Any]) -> None:
    raw = (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _atomic_write_bytes(target, raw)


def _detect_image_format(data: bytes) -> str | None:
    if len(data) < MIN_IMAGE_BYTES:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


class ImageAttemptLedger:
    """Persistent per-asset attempt ledger at <project>/07_assets/attempts/<asset_id>.json."""

    def __init__(self, project_dir: Path, asset_id: str) -> None:
        self.project_dir = Path(project_dir)
        self.asset_id = str(asset_id).strip()
        if not self.asset_id:
            raise ValueError("asset_id must not be empty")
        self.attempts_dir = self.project_dir / "07_assets" / "attempts"
        self.ledger_path = self.attempts_dir / f"{self.asset_id}.json"

    def load(self) -> dict[str, Any]:
        if self.ledger_path.is_file():
            data = json.loads(self.ledger_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                data.setdefault("asset_id", self.asset_id)
                data.setdefault("attempts", [])
                data.setdefault("rejected_count", self._count_rejected(data["attempts"]))
                data.setdefault("builtin_fallback_unlocked", False)
                return data
        return {
            "asset_id": self.asset_id,
            "attempts": [],
            "rejected_count": 0,
            "builtin_fallback_unlocked": False,
            "accepted_attempt": None,
            "canonical_path": None,
        }

    @staticmethod
    def _count_rejected(attempts: list[dict[str, Any]]) -> int:
        return sum(1 for item in attempts if item.get("status") == "rejected")

    def save(self, data: dict[str, Any]) -> dict[str, Any]:
        data["rejected_count"] = self._count_rejected(data.get("attempts") or [])
        _atomic_write_json(self.ledger_path, data)
        return data


def select_model_for_attempt(
    attempt_no: int,
    *,
    force_hq: bool = False,
    cfg: StudioConfig | None = None,
) -> str:
    """Select fast_model (attempts 1..4) or hq_model (attempts 5..10 or force_hq)."""
    conf = cfg if cfg is not None else load_studio_config()
    if attempt_no < 1 or attempt_no > conf.image.max_local_attempts:
        raise ValueError(
            f"attempt_no {attempt_no} out of range 1..{conf.image.max_local_attempts}"
        )
    if force_hq or attempt_no > conf.image.fast_attempts_limit:
        return conf.image.hq_model
    return conf.image.fast_model


def _headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _fetch_url_bytes(url: str, timeout: int) -> bytes:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def _parse_image_response(
    resp_bytes: bytes,
    content_type: str,
    timeout: int,
) -> tuple[bytes, str]:
    ctype = (content_type or "").lower()
    if ctype.startswith("image/"):
        fmt = _detect_image_format(resp_bytes)
        if not fmt:
            raise ValueError("Raw image response failed magic-byte or min-size validation")
        return resp_bytes, fmt

    payload = json.loads(resp_bytes.decode("utf-8", errors="replace"))
    data_list = payload.get("data") or []
    if not data_list or not isinstance(data_list[0], dict):
        raise ValueError("Image API JSON missing non-empty 'data' array")

    first = data_list[0]
    if first.get("b64_json"):
        raw = base64.b64decode(str(first["b64_json"]), validate=False)
    elif first.get("url"):
        raw = _fetch_url_bytes(str(first["url"]), timeout=timeout)
    else:
        raise ValueError("Image API item missing both 'b64_json' and 'url'")

    fmt = _detect_image_format(raw)
    if not fmt:
        raise ValueError("Decoded image failed magic-byte or >=1024 bytes validation")
    return raw, fmt


def _post_image_request(
    url: str,
    api_key: str,
    payload: dict[str, Any],
    timeout: int,
) -> tuple[bytes, str]:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=_headers(api_key), method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        ctype = resp.headers.get("Content-Type", "")
        return resp.read(), ctype


def generate_asset_attempt(
    project_dir: Path,
    asset_id: str,
    prompt: str,
    *,
    ratio: str = "16:9",
    size: str | None = None,
    force_hq: bool = False,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Generate one local image attempt (1-4 fast, 5-10 HQ) and record it in the ledger."""
    conf = cfg if cfg is not None else load_studio_config()
    ledger = ImageAttemptLedger(project_dir, asset_id)
    state = ledger.load()

    next_attempt = len(state["attempts"]) + 1
    if next_attempt > conf.image.max_local_attempts:
        unlocked = bool(state.get("builtin_fallback_unlocked"))
        raise RuntimeError(
            f"Local attempt cap ({conf.image.max_local_attempts}) reached for '{asset_id}'. "
            f"builtin_fallback_unlocked={unlocked}. Inspect ledger or run img-gate."
        )

    model = select_model_for_attempt(next_attempt, force_hq=force_hq, cfg=conf)
    resolved_size = size or conf.image.size_presets.get(ratio.strip().lower(), "1280x720")
    url = f"{conf.image.base_url}{conf.image.endpoint}"

    payload: dict[str, Any] = {
        "model": model,
        "prompt": prompt,
        "size": resolved_size,
        "n": 1,
        "response_format": "b64_json",
    }

    try:
        try:
            resp_bytes, ctype = _post_image_request(
                url, conf.image.api_key, payload, conf.image.timeout_sec
            )
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 422) and "response_format" in payload:
                retry_payload = {k: v for k, v in payload.items() if k != "response_format"}
                resp_bytes, ctype = _post_image_request(
                    url, conf.image.api_key, retry_payload, conf.image.timeout_sec
                )
            else:
                raise
    except urllib.error.HTTPError as exc:
        err_text = ""
        try:
            err_text = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err_text = str(exc)
        raise RuntimeError(
            redact_secret(f"Local image HTTP {exc.code}: {err_text}", conf.image.api_key)
        ) from exc
    except Exception as exc:
        raise RuntimeError(
            redact_secret(f"Local image request failed: {exc}", conf.image.api_key)
        ) from exc

    img_bytes, fmt = _parse_image_response(resp_bytes, ctype, conf.image.timeout_sec)
    out_file = ledger.attempts_dir / f"{asset_id}_try{next_attempt:02d}.{fmt}"
    _atomic_write_bytes(out_file, img_bytes)

    record = {
        "attempt_no": next_attempt,
        "model": model,
        "ratio": ratio,
        "size": resolved_size,
        "prompt": prompt,
        "file_path": str(out_file),
        "format": fmt,
        "bytes": len(img_bytes),
        "status": "pending_review",
        "feedback": "",
        "created_at": _now_iso(),
    }
    state["attempts"].append(record)
    ledger.save(state)
    return record


def _resolve_candidate_path(project_dir: Path, raw_path: str) -> Path | None:
    text = str(raw_path or "").strip()
    if not text:
        return None
    cand = Path(text)
    if cand.is_file():
        return cand.resolve()
    if not cand.is_absolute():
        rel_cand = Path(project_dir) / cand
        if rel_cand.is_file():
            return rel_cand.resolve()
    return None


def resolve_asset_file(project_dir: Path, asset_id: str) -> Path | None:
    """Resolve the actual on-disk canonical file for an asset_id across manifest, ledger, and 07_assets."""
    pdir = Path(project_dir)
    aid = str(asset_id or "").strip()
    if not aid:
        return None

    manifest_path = pdir / "asset_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            manifest = {}
        if isinstance(manifest, dict):
            for section in ("characters", "props", "scenes"):
                entries = manifest.get(section)
                if isinstance(entries, dict) and isinstance(entries.get(aid), dict):
                    resolved = _resolve_candidate_path(pdir, str(entries[aid].get("canonical_path") or ""))
                    if resolved is not None:
                        return resolved

    ledger_path = pdir / "07_assets" / "attempts" / f"{aid}.json"
    if ledger_path.is_file():
        try:
            ledger_data = json.loads(ledger_path.read_text(encoding="utf-8"))
        except Exception:
            ledger_data = {}
        if isinstance(ledger_data, dict):
            resolved = _resolve_candidate_path(pdir, str(ledger_data.get("canonical_path") or ""))
            if resolved is not None:
                return resolved

    assets_dir = pdir / "07_assets"
    for ext in (".png", ".webp", ".jpg", ".jpeg"):
        cand = assets_dir / f"{aid}{ext}"
        if cand.is_file():
            return cand.resolve()
    return None


def resolve_asset_rel_path(project_dir: Path, asset_id: str) -> str:
    """Return POSIX relative path inside project_dir when found, absolute path if outside, or fallback .png."""
    pdir_resolved = Path(project_dir).resolve()
    found = resolve_asset_file(pdir_resolved, asset_id)
    if found is None:
        return f"07_assets/{str(asset_id).strip()}.png"
    try:
        return found.relative_to(pdir_resolved).as_posix()
    except ValueError:
        return str(found)


def _sync_asset_manifest(
    project_dir: Path,
    asset_id: str,
    dest_path: Path,
    attempt_no: int,
    model: str,
) -> None:
    manifest_path = Path(project_dir) / "asset_manifest.json"
    if not manifest_path.is_file():
        return
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception:
        return
    if not isinstance(manifest, dict):
        return

    for sec in ("characters", "props", "scenes"):
        if not isinstance(manifest.get(sec), dict):
            manifest[sec] = {}

    target_section = ""
    for sec in ("characters", "props", "scenes"):
        if asset_id in manifest[sec]:
            target_section = sec
            break
    if not target_section:
        low = asset_id.lower()
        if low.startswith("prop"):
            target_section = "props"
        elif low.startswith(("char", "hero")):
            target_section = "characters"
        else:
            target_section = "scenes"

    pdir_resolved = Path(project_dir).resolve()
    try:
        canonical_str = dest_path.resolve().relative_to(pdir_resolved).as_posix()
    except ValueError:
        canonical_str = str(dest_path)

    existing = manifest[target_section].get(asset_id)
    entry = dict(existing) if isinstance(existing, dict) else {}
    entry["status"] = "locked"
    entry["canonical_path"] = canonical_str
    entry["accepted_attempt"] = int(attempt_no)
    entry["model"] = str(model or "")
    manifest[target_section][asset_id] = entry
    _atomic_write_json(manifest_path, manifest)


def record_attempt_review(
    project_dir: Path,
    asset_id: str,
    attempt_no: int,
    accepted: bool,
    feedback: str = "",
    promote_to: Path | None = None,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Review an attempt as accepted/rejected; unlock built-in fallback only at >=10 rejections."""
    conf = cfg if cfg is not None else load_studio_config()
    ledger = ImageAttemptLedger(project_dir, asset_id)
    state = ledger.load()

    target_rec: dict[str, Any] | None = None
    for item in state["attempts"]:
        if int(item.get("attempt_no", -1)) == int(attempt_no):
            target_rec = item
            break
    if target_rec is None:
        raise ValueError(f"Attempt #{attempt_no} not found for asset '{asset_id}'")

    target_rec["status"] = "accepted" if accepted else "rejected"
    target_rec["feedback"] = feedback
    target_rec["reviewed_at"] = _now_iso()

    if accepted:
        src = Path(str(target_rec["file_path"]))
        dest = (
            Path(promote_to)
            if promote_to is not None
            else (Path(project_dir) / "07_assets" / f"{asset_id}{src.suffix or '.png'}")
        )
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
        state["accepted_attempt"] = int(attempt_no)
        state["canonical_path"] = str(dest)
        _sync_asset_manifest(
            Path(project_dir),
            asset_id,
            dest,
            int(attempt_no),
            str(target_rec.get("model") or ""),
        )

    rejected_count = ledger._count_rejected(state["attempts"])
    state["rejected_count"] = rejected_count
    state["builtin_fallback_unlocked"] = (
        rejected_count >= conf.image.builtin_fallback_unlock_after
    )
    return ledger.save(state)


def check_builtin_fallback_gate(
    project_dir: Path,
    asset_id: str,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Enforce >=10 rejected local attempts before allowing built-in fallback generation."""
    conf = cfg if cfg is not None else load_studio_config()
    ledger = ImageAttemptLedger(project_dir, asset_id)
    state = ledger.load()
    rejected_count = int(state.get("rejected_count", 0))
    threshold = int(conf.image.builtin_fallback_unlock_after)
    if rejected_count < threshold:
        raise GateError(
            f"Built-in image fallback locked for '{asset_id}': "
            f"{rejected_count}/{threshold} rejected local attempts."
        )
    return {
        "unlocked": True,
        "rejected_count": rejected_count,
        "threshold": threshold,
        "asset_id": asset_id,
    }


def check_image_health(
    cfg: StudioConfig | None = None,
    timeout: int = 5,
) -> dict[str, Any]:
    """Probe local image server /models (tolerating 404/405 as reachable), redacting secrets."""
    conf = cfg if cfg is not None else load_studio_config()
    url = f"{conf.image.base_url}/models"
    req = urllib.request.Request(url, headers=_headers(conf.image.api_key), method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status_code = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="replace")
            models: list[str] = []
            try:
                data = json.loads(body) if body else {}
                for entry in data.get("data") or []:
                    if isinstance(entry, dict) and entry.get("id"):
                        models.append(str(entry["id"]))
            except Exception:
                pass
            return {
                "reachable": True,
                "status_code": status_code,
                "models": models,
                "base_url": conf.image.base_url,
                "note": "OK",
                "error": "",
            }
    except urllib.error.HTTPError as exc:
        if exc.code in (404, 405):
            return {
                "reachable": True,
                "status_code": exc.code,
                "models": [],
                "base_url": conf.image.base_url,
                "note": f"/models returned HTTP {exc.code}; server reachable",
                "error": "",
            }
        err_body = ""
        try:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
        except Exception:
            err_body = str(exc)
        return {
            "reachable": False,
            "status_code": exc.code,
            "models": [],
            "base_url": conf.image.base_url,
            "note": "",
            "error": redact_secret(f"HTTP {exc.code}: {err_body}", conf.image.api_key),
        }
    except Exception as exc:
        return {
            "reachable": False,
            "status_code": None,
            "models": [],
            "base_url": conf.image.base_url,
            "note": "",
            "error": redact_secret(str(exc), conf.image.api_key),
        }

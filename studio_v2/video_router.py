"""Pluggable Stage 13 video generation router with cost-estimate gates."""

from __future__ import annotations

import base64
import json
import os
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config, redact_secret
from .local_image import resolve_asset_file, resolve_asset_rel_path

MIN_SHOT_DURATION_SEC = 3.0
MAX_SHOT_DURATION_SEC = 6.0

MODEL_DURATION_BOUNDS: dict[str, tuple[int, int]] = {
    "minimax-h3": (4, 15),
    "minimax-h3-max": (5, 15),
    "seedance-2-5": (4, 30),
    "seedance-2-5-flash": (4, 30),
    "seedance2": (4, 15),
    "seedance2fast": (4, 15),
    "seedance2mini": (4, 15),
    "kling-4": (3, 30),
    "kling-4-flash": (3, 20),
    "kling": (3, 15),
    "omni": (3, 10),
    "happywan": (2, 45),
    "magi-2": (4, 30),
}


def _default_resolution_for_model(model: str) -> str:
    if (model or "").strip().lower() in ("minimax-h3", "minimax-h3-max"):
        return "768p"
    return "720p"


def _mime_for_image(path: Path) -> str:
    suf = path.suffix.lower()
    if suf in (".jpg", ".jpeg"):
        return "image/jpeg"
    if suf == ".webp":
        return "image/webp"
    return "image/png"


def load_shot_list(project_dir: Path) -> list[dict[str, Any]]:
    """Load shots from <project_dir>/shot_list.json (supports list or {'shots': [...]})."""
    path = Path(project_dir) / "shot_list.json"
    if not path.is_file():
        raise FileNotFoundError(f"shot_list.json not found at {path}")
    raw = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [dict(item) for item in raw]
    if isinstance(raw, dict) and isinstance(raw.get("shots"), list):
        return [dict(item) for item in raw["shots"]]
    raise ValueError(f"Invalid shot_list.json format at {path}")


def validate_shots(shots: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate shot_id, prompt, 3-6s duration bounds, and locked asset_refs."""
    if not isinstance(shots, list) or not shots:
        raise ValueError("shots must be a non-empty list")
    validated: list[dict[str, Any]] = []
    for idx, shot in enumerate(shots):
        if not isinstance(shot, dict):
            raise ValueError(f"Shot at index {idx} must be a dict")
        shot_id = str(shot.get("shot_id") or "").strip()
        if not shot_id:
            raise ValueError(f"Shot at index {idx} missing non-empty 'shot_id'")
        prompt = str(shot.get("prompt") or shot.get("video_motion_prompt") or "").strip()
        if not prompt:
            raise ValueError(f"Shot '{shot_id}' missing non-empty 'prompt'")
        raw_dur = shot.get("duration_sec", shot.get("duration"))
        try:
            duration = float(raw_dur)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Shot '{shot_id}' has invalid duration: {raw_dur!r}") from exc
        if duration < MIN_SHOT_DURATION_SEC or duration > MAX_SHOT_DURATION_SEC:
            raise ValueError(
                f"Shot '{shot_id}' duration {duration}s outside {MIN_SHOT_DURATION_SEC}-{MAX_SHOT_DURATION_SEC}s"
            )
        refs = shot.get("asset_refs")
        if not isinstance(refs, list) or not [r for r in refs if str(r).strip()]:
            raise ValueError(f"Shot '{shot_id}' must declare at least one locked asset_ref")
        norm_shot = dict(shot)
        norm_shot["shot_id"] = shot_id
        norm_shot["prompt"] = prompt
        norm_shot["duration_sec"] = duration
        norm_shot["asset_refs"] = [str(r).strip() for r in refs if str(r).strip()]
        validated.append(norm_shot)
    return validated


class VideoProvider(ABC):
    """Abstract base class for Stage 13 video providers."""

    name: str

    @abstractmethod
    def build_plan(
        self,
        project_dir: Path,
        *,
        shots: list[dict[str, Any]] | None = None,
        model: str | None = None,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        dry_run: bool = True,
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        """Generate a Stage 13 plan or execute a gated submission."""


class ChatCutVideoAdapter(VideoProvider):
    """Generates ChatCut MCP Stage 13 plan: push_asset -> estimate_generation -> user gate -> submit_video."""

    name = "chatcut_mcp"

    def build_plan(
        self,
        project_dir: Path,
        *,
        shots: list[dict[str, Any]] | None = None,
        model: str | None = None,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        dry_run: bool = True,
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        conf = cfg if cfg is not None else load_studio_config()
        pdir = Path(project_dir).resolve()
        raw_shots = shots if shots is not None else load_shot_list(pdir)
        valid_shots = validate_shots(raw_shots)

        chatcut_cfg = (conf.raw.get("video_providers") or {}).get("chatcut_mcp") or {}
        chosen_model = str(model or chatcut_cfg.get("default_model") or "minimax-h3").strip()
        allowed_models = list(
            chatcut_cfg.get("models") or ["minimax-h3", "minimax-h3-max", "seedance-2-5", "kling-4"]
        )
        bounds = MODEL_DURATION_BOUNDS.get(chosen_model.lower())

        asset_ref_mapping: dict[str, dict[str, Any]] = {}
        push_paths: list[str] = []
        seen_push_paths: set[str] = set()
        missing_ref_assets: list[str] = []

        steps: list[dict[str, Any]] = []
        batch_entries: list[dict[str, Any]] = []

        for s in valid_shots:
            duration_sec = int(round(s["duration_sec"]))
            if bounds is not None:
                min_d, max_d = bounds
                if duration_sec < min_d or duration_sec > max_d:
                    raise ValueError(
                        f"Shot '{s['shot_id']}' duration {duration_sec}s is unsupported by "
                        f"ChatCut model '{chosen_model}' (allowed: {min_d}-{max_d}s). "
                        f"Adjust duration_sec in shot_list.json or switch model."
                    )

            ratio = str(s.get("ratio") or "16:9")
            resolution = str(s.get("resolution") or _default_resolution_for_model(chosen_model)).lower()
            placeholders: list[str] = []

            for ref in s["asset_refs"]:
                placeholder = f"<ASSET_ID:{ref}>"
                placeholders.append(placeholder)
                if ref not in asset_ref_mapping:
                    found = resolve_asset_file(pdir, ref)
                    rel_path = resolve_asset_rel_path(pdir, ref)
                    abs_path = str(found) if found is not None else str((pdir / rel_path).resolve())
                    exists = found is not None
                    asset_ref_mapping[ref] = {
                        "placeholder": placeholder,
                        "local_path": abs_path,
                        "rel_path": rel_path,
                        "exists": exists,
                    }
                    if exists:
                        if abs_path not in seen_push_paths:
                            seen_push_paths.add(abs_path)
                            push_paths.append(abs_path)
                    else:
                        missing_ref_assets.append(ref)

            submit_input: dict[str, Any] = {
                "projectId": project_id,
                "model": chosen_model,
                "prompt": s["prompt"],
                "durationSeconds": duration_sec,
                "ratio": ratio,
                "resolution": resolution,
                "folder": "V2_Video",
                "name": s["shot_id"],
            }
            if s.get("use_first_frame"):
                submit_input["firstFrame"] = placeholders[0]
            else:
                submit_input["refImages"] = placeholders

            batch_entries.append(
                {
                    "id": s["shot_id"],
                    "tool": "submit_video",
                    "input": submit_input,
                }
            )
            steps.append(
                {
                    "shot_id": s["shot_id"],
                    "step_1_estimate": {
                        "tool": "estimate_generation",
                        "args": {
                            "projectId": project_id,
                            "tool": "submit_video",
                            "input": submit_input,
                        },
                    },
                    "step_2_user_confirmation_gate": True,
                    "step_3_submit": {
                        "tool": "submit_video",
                        "args": submit_input,
                    },
                    "step_4_track_progress": {
                        "tool": "track_progress",
                        "args": {
                            "projectId": project_id,
                        },
                    },
                }
            )

        plan = {
            "provider": self.name,
            "project_id": project_id,
            "default_model": chosen_model,
            "allowed_models": allowed_models,
            "require_cost_estimate": bool(chatcut_cfg.get("require_cost_estimate", True)),
            "require_user_confirmation": bool(chatcut_cfg.get("require_user_confirmation", True)),
            "shot_count": len(steps),
            "missing_ref_assets": missing_ref_assets,
            "step_0_push_assets": {
                "tool": "push_asset",
                "args": {
                    "projectId": project_id,
                    "filePath": push_paths,
                    "folder": "V2_Refs",
                    "mediaPoolVisibility": "hidden",
                },
                "asset_ref_mapping": asset_ref_mapping,
            },
            "batch_estimate": {
                "tool": "estimate_generation",
                "args": {
                    "projectId": project_id,
                    "entries": batch_entries,
                },
            },
            "steps": steps,
        }
        out_path = pdir / "07_assets" / "stage13_chatcut_video_plan.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        plan["plan_path"] = str(out_path)
        return plan


class MiniMaxH3ApiAdapter(VideoProvider):
    """Builds MiniMax H3 video generation payloads with dry-run contract verification & live submit."""

    name = "minimax_h3_api"

    def _build_payload(
        self,
        shot: dict[str, Any],
        model: str,
        project_dir: Path,
    ) -> tuple[dict[str, Any], bool]:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": shot["prompt"],
            "duration": int(round(shot["duration_sec"])),
            "resolution": str(shot.get("resolution") or "768P"),
        }
        explicit_first = shot.get("first_frame")
        if explicit_first:
            raw_ff = str(explicit_first)
            if raw_ff.startswith(("http://", "https://", "data:")):
                payload["first_frame_image"] = raw_ff
                return payload, True
            cand = Path(raw_ff)
            if not cand.is_absolute():
                cand = project_dir / cand
            payload["first_frame_image"] = raw_ff
            return payload, cand.is_file()

        ref_id = shot["asset_refs"][0]
        found = resolve_asset_file(project_dir, ref_id)
        rel_path = resolve_asset_rel_path(project_dir, ref_id)
        payload["first_frame_image"] = rel_path
        return payload, (found is not None)

    def _prepare_live_payload(self, payload: dict[str, Any], project_dir: Path) -> dict[str, Any]:
        live_payload = dict(payload)
        first_frame = str(live_payload.get("first_frame_image") or "").strip()
        if first_frame and not first_frame.startswith(("http://", "https://", "data:")):
            img_path = Path(first_frame)
            if not img_path.is_absolute():
                img_path = project_dir / img_path
            if not img_path.is_file():
                raise FileNotFoundError(
                    f"first_frame_image not found on disk for live MiniMax submit: {img_path}"
                )
            mime = _mime_for_image(img_path)
            b64 = base64.b64encode(img_path.read_bytes()).decode("ascii")
            live_payload["first_frame_image"] = f"data:{mime};base64,{b64}"
        return live_payload

    def _headers(self, conf: StudioConfig) -> dict[str, str]:
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {conf.minimax.api_key}",
        }
        if conf.minimax.group_id:
            headers["GroupId"] = conf.minimax.group_id
        return headers

    def _check_base_resp(self, data: dict[str, Any], conf: StudioConfig, context: str) -> None:
        base_resp = data.get("base_resp")
        if isinstance(base_resp, dict) and "status_code" in base_resp:
            code = base_resp.get("status_code")
            if code not in (0, "0", None):
                msg = str(base_resp.get("status_msg") or "unknown error")
                raise RuntimeError(
                    redact_secret(f"MiniMax {context} failed (status_code={code}): {msg}", conf.minimax.api_key)
                )

    def _submit_live(
        self,
        payload: dict[str, Any],
        conf: StudioConfig,
        project_dir: Path | None = None,
    ) -> dict[str, Any]:
        if not conf.minimax.api_key:
            raise RuntimeError("MINIMAX_API_KEY is not configured; use dry_run=True or set MINIMAX_API_KEY in .env")
        live_payload = (
            self._prepare_live_payload(payload, project_dir.resolve())
            if project_dir is not None
            else dict(payload)
        )
        endpoint = conf.minimax.submit_endpoint
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        url = f"{conf.minimax.base_url}{endpoint}"
        req = urllib.request.Request(
            url,
            data=json.dumps(live_payload, ensure_ascii=False).encode("utf-8"),
            headers=self._headers(conf),
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                redact_secret(f"MiniMax HTTP {exc.code}: {err_body}", conf.minimax.api_key)
            ) from exc
        except Exception as exc:
            raise RuntimeError(redact_secret(str(exc), conf.minimax.api_key)) from exc
        if isinstance(data, dict):
            self._check_base_resp(data, conf, "video_generation")
        return data

    def query_task(self, task_id: str, conf: StudioConfig) -> dict[str, Any]:
        """Query MiniMax asynchronous video generation task status."""
        if not conf.minimax.api_key:
            raise RuntimeError("MINIMAX_API_KEY is not configured; cannot query MiniMax task")
        tid = str(task_id or "").strip()
        if not tid:
            raise ValueError("task_id must be non-empty")
        endpoint = conf.minimax.query_endpoint
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        qs = urllib.parse.urlencode({"task_id": tid})
        url = f"{conf.minimax.base_url}{endpoint}?{qs}"
        req = urllib.request.Request(url, headers=self._headers(conf), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                redact_secret(f"MiniMax query HTTP {exc.code}: {err_body}", conf.minimax.api_key)
            ) from exc
        except Exception as exc:
            raise RuntimeError(redact_secret(str(exc), conf.minimax.api_key)) from exc
        if isinstance(data, dict):
            self._check_base_resp(data, conf, "query_video_generation")
        return data

    def retrieve_file_url(self, file_id: str, conf: StudioConfig) -> str:
        """Call MiniMax /files/retrieve to resolve a file_id into a temporary download_url."""
        if not conf.minimax.api_key:
            raise RuntimeError("MINIMAX_API_KEY is not configured; cannot retrieve MiniMax file")
        fid = str(file_id or "").strip()
        if not fid:
            raise ValueError("file_id must be non-empty")
        endpoint = conf.minimax.file_retrieve_endpoint
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        qs = urllib.parse.urlencode({"file_id": fid})
        url = f"{conf.minimax.base_url}{endpoint}?{qs}"
        req = urllib.request.Request(url, headers=self._headers(conf), method="GET")
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                redact_secret(f"MiniMax file retrieve HTTP {exc.code}: {err_body}", conf.minimax.api_key)
            ) from exc
        except Exception as exc:
            raise RuntimeError(redact_secret(str(exc), conf.minimax.api_key)) from exc
        if isinstance(data, dict):
            self._check_base_resp(data, conf, "files/retrieve")
        file_obj = data.get("file") if isinstance(data, dict) else None
        download_url = str((file_obj or {}).get("download_url") or "").strip()
        if not download_url.startswith(("http://", "https://")):
            raise RuntimeError(
                redact_secret(
                    f"MiniMax files/retrieve did not return a valid http(s) download_url for file_id={fid}",
                    conf.minimax.api_key,
                )
            )
        return download_url

    def _extract_status_and_media(self, resp_data: dict[str, Any]) -> tuple[str, str, str]:
        """Extract (status_lower, direct_url, file_id) from MiniMax query response variants."""
        task_obj = resp_data.get("task") if isinstance(resp_data.get("task"), dict) else {}
        status = str(resp_data.get("status") or task_obj.get("status") or "").strip().lower()
        content_obj = task_obj.get("content") if isinstance(task_obj.get("content"), dict) else {}
        direct_url = str(
            content_obj.get("url")
            or resp_data.get("download_url")
            or resp_data.get("video_url")
            or task_obj.get("download_url")
            or task_obj.get("video_url")
            or ""
        ).strip()
        if direct_url and not direct_url.startswith(("http://", "https://")):
            direct_url = ""
        file_id = str(resp_data.get("file_id") or task_obj.get("file_id") or "").strip()
        return status, direct_url, file_id

    def _download_binary_atomic(self, url: str, dest: Path, conf: StudioConfig) -> int:
        dest.parent.mkdir(parents=True, exist_ok=True)
        req = urllib.request.Request(url, method="GET")
        try:
            with urllib.request.urlopen(req, timeout=180) as resp:
                data = resp.read()
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                redact_secret(f"Video download HTTP {exc.code}: {err_body}", conf.minimax.api_key)
            ) from exc
        except Exception as exc:
            raise RuntimeError(redact_secret(str(exc), conf.minimax.api_key)) from exc
        if not data:
            raise RuntimeError(f"Downloaded video for {dest.name} is empty")
        fd, tmp_name = tempfile.mkstemp(prefix=f".{dest.stem}_", suffix=".tmp", dir=str(dest.parent))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
            os.replace(tmp_name, dest)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
        return len(data)

    def poll_and_download(
        self,
        project_dir: Path,
        *,
        shot_id: str,
        task_id: str,
        conf: StudioConfig,
        poll_interval_sec: float | None = None,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        """Poll MiniMax task until completion and download MP4 atomically to 07_assets/video/<shot_id>.mp4."""
        pdir = Path(project_dir).resolve()
        interval = float(conf.minimax.poll_interval_sec if poll_interval_sec is None else poll_interval_sec)
        max_wait = float(conf.minimax.poll_timeout_sec if timeout_sec is None else timeout_sec)
        deadline = time.monotonic() + max(0.0, max_wait)

        last_status = ""
        polls = 0
        while True:
            polls += 1
            data = self.query_task(task_id, conf)
            status, direct_url, file_id = self._extract_status_and_media(data)
            last_status = status or last_status
            if status in ("success", "succeeded"):
                media_url = direct_url or (self.retrieve_file_url(file_id, conf) if file_id else "")
                if not media_url:
                    raise RuntimeError(
                        redact_secret(
                            f"MiniMax task {task_id} succeeded without download_url or file_id",
                            conf.minimax.api_key,
                        )
                    )
                dest = pdir / "07_assets" / "video" / f"{shot_id}.mp4"
                byte_len = self._download_binary_atomic(media_url, dest, conf)
                return {
                    "shot_id": shot_id,
                    "task_id": task_id,
                    "status": "success",
                    "polls": polls,
                    "file_id": file_id,
                    "downloaded_path": str(dest),
                    "bytes": byte_len,
                }
            if status in ("fail", "failed", "error"):
                raise RuntimeError(
                    redact_secret(
                        f"MiniMax task {task_id} for shot '{shot_id}' failed with status={status}",
                        conf.minimax.api_key,
                    )
                )
            if time.monotonic() >= deadline:
                raise TimeoutError(
                    f"Timed out waiting for MiniMax task {task_id} (shot '{shot_id}', last_status={last_status})"
                )
            if interval > 0:
                time.sleep(interval)

    def build_plan(
        self,
        project_dir: Path,
        *,
        shots: list[dict[str, Any]] | None = None,
        model: str | None = None,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        dry_run: bool = True,
        wait: bool = False,
        poll_interval_sec: float | None = None,
        timeout_sec: float | None = None,
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        conf = cfg if cfg is not None else load_studio_config()
        pdir = Path(project_dir).resolve()
        raw_shots = shots if shots is not None else load_shot_list(pdir)
        valid_shots = validate_shots(raw_shots)
        chosen_model = model or conf.minimax.default_model

        items: list[dict[str, Any]] = []
        ready_first_frames = 0
        missing_first_frames: list[str] = []
        total_duration_sec = 0.0

        for s in valid_shots:
            total_duration_sec += float(s["duration_sec"])
            payload, exists = self._build_payload(s, chosen_model, pdir)
            if exists:
                ready_first_frames += 1
            else:
                missing_first_frames.append(s["shot_id"])
            entry: dict[str, Any] = {
                "shot_id": s["shot_id"],
                "dry_run": dry_run,
                "first_frame_exists": exists,
                "payload": payload,
            }
            if not dry_run:
                resp = self._submit_live(payload, conf, project_dir=pdir)
                entry["response"] = resp
                task_id = str(resp.get("task_id") or "").strip() if isinstance(resp, dict) else ""
                if wait and task_id:
                    dl_info = self.poll_and_download(
                        pdir,
                        shot_id=s["shot_id"],
                        task_id=task_id,
                        conf=conf,
                        poll_interval_sec=poll_interval_sec,
                        timeout_sec=timeout_sec,
                    )
                    entry["download"] = dl_info
                    entry["downloaded_path"] = dl_info["downloaded_path"]
            items.append(entry)

        result: dict[str, Any] = {
            "provider": self.name,
            "base_url": conf.minimax.base_url,
            "model": chosen_model,
            "dry_run": dry_run,
            "shot_count": len(items),
            "cost_gate_summary": {
                "shot_count": len(items),
                "total_duration_sec": round(total_duration_sec, 3),
                "model": chosen_model,
                "ready_first_frames": ready_first_frames,
                "missing_first_frames": missing_first_frames,
                "require_user_confirmation": True,
            },
            "items": items,
        }
        out_path = pdir / "07_assets" / "stage13_minimax_h3_payloads.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["plan_path"] = str(out_path)
        return result


def fetch_minimax_videos(
    project_dir: Path,
    *,
    force: bool = False,
    poll_interval_sec: float | None = None,
    timeout_sec: float | None = None,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Poll and download all submitted MiniMax video tasks from stage13_minimax_h3_payloads.json."""
    conf = cfg if cfg is not None else load_studio_config()
    pdir = Path(project_dir).resolve()
    payloads_path = pdir / "07_assets" / "stage13_minimax_h3_payloads.json"
    if not payloads_path.is_file():
        raise FileNotFoundError(f"stage13_minimax_h3_payloads.json not found at {payloads_path}")
    raw = json.loads(payloads_path.read_text(encoding="utf-8"))
    adapter = MiniMaxH3ApiAdapter()

    results: list[dict[str, Any]] = []
    downloaded_count = 0
    skipped_existing = 0
    skipped_no_task = 0

    for item in raw.get("items") or []:
        shot_id = str(item.get("shot_id") or "").strip()
        resp = item.get("response") if isinstance(item.get("response"), dict) else {}
        task_id = str(resp.get("task_id") or item.get("task_id") or "").strip()
        if not shot_id or not task_id:
            skipped_no_task += 1
            results.append({"shot_id": shot_id, "status": "skipped_no_task"})
            continue
        dest = pdir / "07_assets" / "video" / f"{shot_id}.mp4"
        if dest.is_file() and dest.stat().st_size > 0 and not force:
            skipped_existing += 1
            results.append(
                {
                    "shot_id": shot_id,
                    "task_id": task_id,
                    "status": "skipped_existing",
                    "downloaded_path": str(dest),
                    "bytes": dest.stat().st_size,
                }
            )
            continue
        dl_info = adapter.poll_and_download(
            pdir,
            shot_id=shot_id,
            task_id=task_id,
            conf=conf,
            poll_interval_sec=poll_interval_sec,
            timeout_sec=timeout_sec,
        )
        downloaded_count += 1
        results.append(dl_info)

    summary = {
        "ok": True,
        "provider": adapter.name,
        "downloaded_count": downloaded_count,
        "skipped_existing": skipped_existing,
        "skipped_no_task": skipped_no_task,
        "results": results,
    }
    out_path = pdir / "07_assets" / "stage13_minimax_downloads.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary["output_path"] = str(out_path)
    return summary


class ManualBatchAdapter(VideoProvider):
    """Exports batch prompts and reference lists for external Seedance/Kling/Veo web platforms."""

    name = "manual_batch_export"

    def build_plan(
        self,
        project_dir: Path,
        *,
        shots: list[dict[str, Any]] | None = None,
        model: str | None = None,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        dry_run: bool = True,
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        conf = cfg if cfg is not None else load_studio_config()
        pdir = Path(project_dir).resolve()
        raw_shots = shots if shots is not None else load_shot_list(pdir)
        valid_shots = validate_shots(raw_shots)
        batch_cfg = (conf.raw.get("video_providers") or {}).get("manual_batch_export") or {}
        targets = list(batch_cfg.get("supported_targets") or ["seedance", "kling", "veo", "minimax_h3"])

        md_lines = [
            "# Stage 13 外部视频平台批量投喂清单",
            "",
            f"- 兼容目标平台: {', '.join(targets)}",
            f"- 指定模型偏好: {model or '按镜头自选'}",
            "",
        ]
        records: list[dict[str, Any]] = []
        for s in valid_shots:
            ref_items: list[dict[str, Any]] = []
            ref_labels: list[str] = []
            for ref in s["asset_refs"]:
                found = resolve_asset_file(pdir, ref)
                rel_path = resolve_asset_rel_path(pdir, ref)
                ready = found is not None
                ref_items.append({"asset_id": ref, "path": rel_path, "ready": ready})
                ref_labels.append(f"{rel_path}（{'已就绪' if ready else '待生图'}）")
            refs = [item["path"] for item in ref_items]
            md_lines.extend(
                [
                    f"## {s['shot_id']} ({s['duration_sec']}s)",
                    f"- **参考锚点图**: {', '.join(ref_labels)}",
                    f"- **动态提示词**: {s['prompt']}",
                    "",
                ]
            )
            records.append(
                {
                    "shot_id": s["shot_id"],
                    "duration_sec": s["duration_sec"],
                    "reference_images": refs,
                    "reference_status": ref_items,
                    "prompt": s["prompt"],
                }
            )

        out_md = pdir / "07_assets" / "stage13_video_batch.md"
        out_json = pdir / "07_assets" / "stage13_video_batch.json"
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text("\n".join(md_lines), encoding="utf-8")

        bundle = {
            "provider": self.name,
            "supported_targets": targets,
            "shot_count": len(records),
            "shots": records,
            "markdown_path": str(out_md),
            "json_path": str(out_json),
        }
        out_json.write_text(json.dumps(bundle, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return bundle


VIDEO_PROVIDERS: dict[str, VideoProvider] = {
    "chatcut_mcp": ChatCutVideoAdapter(),
    "minimax_h3_api": MiniMaxH3ApiAdapter(),
    "manual_batch_export": ManualBatchAdapter(),
}


def get_video_provider(name: str) -> VideoProvider:
    key = (name or "").strip().lower()
    if key not in VIDEO_PROVIDERS:
        raise ValueError(f"Unknown video provider '{name}'. Available: {sorted(VIDEO_PROVIDERS)}")
    return VIDEO_PROVIDERS[key]

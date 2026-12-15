"""Pluggable Stage 13 video generation router with cost-estimate gates."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config, redact_secret

MIN_SHOT_DURATION_SEC = 3.0
MAX_SHOT_DURATION_SEC = 6.0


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
    """Generates ChatCut MCP Stage 13 plan: estimate_generation -> user gate -> submit_video."""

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
        pdir = Path(project_dir)
        raw_shots = shots if shots is not None else load_shot_list(pdir)
        valid_shots = validate_shots(raw_shots)

        chatcut_cfg = (conf.raw.get("video_providers") or {}).get("chatcut_mcp") or {}
        chosen_model = model or str(chatcut_cfg.get("default_model") or "minimax-h3")
        allowed_models = list(chatcut_cfg.get("models") or ["minimax-h3", "minimax-h3-max", "seedance-2-5", "kling-4"])

        steps: list[dict[str, Any]] = []
        for s in valid_shots:
            duration_sec = int(round(s["duration_sec"]))
            ratio = str(s.get("ratio") or "16:9")
            ref_images = [f"07_assets/{ref}.png" for ref in s["asset_refs"]]
            steps.append(
                {
                    "shot_id": s["shot_id"],
                    "step_1_estimate": {
                        "tool": "estimate_generation",
                        "args": {
                            "type": "video",
                            "model": chosen_model,
                            "duration": duration_sec,
                            "aspectRatio": ratio,
                        },
                    },
                    "step_2_user_confirmation_gate": True,
                    "step_3_submit": {
                        "tool": "submit_video",
                        "args": {
                            "projectId": project_id,
                            "model": chosen_model,
                            "prompt": s["prompt"],
                            "duration": duration_sec,
                            "aspectRatio": ratio,
                            "referenceImages": ref_images,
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
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": model,
            "prompt": shot["prompt"],
            "duration": int(round(shot["duration_sec"])),
            "resolution": str(shot.get("resolution") or "768P"),
        }
        first_frame = shot.get("first_frame") or f"07_assets/{shot['asset_refs'][0]}.png"
        if first_frame:
            payload["first_frame_image"] = str(first_frame)
        return payload

    def _submit_live(self, payload: dict[str, Any], conf: StudioConfig) -> dict[str, Any]:
        if not conf.minimax.api_key:
            raise RuntimeError("MINIMAX_API_KEY is not configured; use dry_run=True or set MINIMAX_API_KEY in .env")
        endpoint = conf.minimax.submit_endpoint
        if not endpoint.startswith("/"):
            endpoint = f"/{endpoint}"
        url = f"{conf.minimax.base_url}{endpoint}"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {conf.minimax.api_key}",
        }
        if conf.minimax.group_id:
            headers["GroupId"] = conf.minimax.group_id
        req = urllib.request.Request(
            url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8", errors="replace"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")[:300]
            raise RuntimeError(
                redact_secret(f"MiniMax HTTP {exc.code}: {err_body}", conf.minimax.api_key)
            ) from exc
        except Exception as exc:
            raise RuntimeError(redact_secret(str(exc), conf.minimax.api_key)) from exc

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
        pdir = Path(project_dir)
        raw_shots = shots if shots is not None else load_shot_list(pdir)
        valid_shots = validate_shots(raw_shots)
        chosen_model = model or conf.minimax.default_model

        items: list[dict[str, Any]] = []
        for s in valid_shots:
            payload = self._build_payload(s, chosen_model)
            entry: dict[str, Any] = {
                "shot_id": s["shot_id"],
                "dry_run": dry_run,
                "payload": payload,
            }
            if not dry_run:
                entry["response"] = self._submit_live(payload, conf)
            items.append(entry)

        result = {
            "provider": self.name,
            "base_url": conf.minimax.base_url,
            "model": chosen_model,
            "dry_run": dry_run,
            "shot_count": len(items),
            "items": items,
        }
        out_path = pdir / "07_assets" / "stage13_minimax_h3_payloads.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        result["plan_path"] = str(out_path)
        return result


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
        pdir = Path(project_dir)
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
            refs = [f"07_assets/{ref}.png" for ref in s["asset_refs"]]
            md_lines.extend(
                [
                    f"## {s['shot_id']} ({s['duration_sec']}s)",
                    f"- **参考锚点图**: {', '.join(refs)}",
                    f"- **动态提示词**: {s['prompt']}",
                    "",
                ]
            )
            records.append(
                {
                    "shot_id": s["shot_id"],
                    "duration_sec": s["duration_sec"],
                    "reference_images": refs,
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

"""Project initializer creating V1-compatible canonical files + V2 dynamic directories."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audio_pipeline import init_cast_voices, init_foley_cues

V2_SUBDIRS = (
    "07_assets",
    "07_assets/attempts",
    "07_assets/video",
    "08_audio",
    "08_audio/raw_lines",
    "08_audio/spatial_wav",
    "09_edit",
    "10_quality-control",
    "11_output",
)


def _safe_slug(slug: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (slug or "").strip()).strip("_")
    if not cleaned:
        raise ValueError("slug must contain alphanumeric characters")
    return cleaned


def _write_if_needed(path: Path, text: str, overwrite: bool) -> None:
    if overwrite or not path.exists():
        path.write_text(text, encoding="utf-8")


def init_v2_project(
    slug: str,
    root_dir: Path | str,
    *,
    overwrite: bool = False,
) -> Path:
    """Create a V2 short-drama project with V1-compatible canonical files and V2 subdirectories."""
    safe = _safe_slug(slug)
    project_dir = Path(root_dir) / safe
    project_dir.mkdir(parents=True, exist_ok=True)
    for sub in V2_SUBDIRS:
        (project_dir / sub).mkdir(parents=True, exist_ok=True)

    now_iso = datetime.now(timezone.utc).isoformat()
    manifest: dict[str, Any] = {
        "schema_version": "2.0.0",
        "slug": safe,
        "route": "route_a_v2",
        "created_at": now_iso,
        "local_llm_enabled": True,
        "local_image_max_attempts": 10,
        "default_video_provider": "chatcut_mcp",
        "default_editor_adapter": "chatcut_mcp",
    }
    _write_if_needed(
        project_dir / "project_manifest.json",
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        overwrite,
    )
    _write_if_needed(
        project_dir / "story_bible.md",
        f"# {safe} · Story Bible (V2)\n\n- **核心冲突**：待填写\n- **主角弧光**：待填写\n",
        overwrite,
    )
    _write_if_needed(
        project_dir / "visual_bible.md",
        f"# {safe} · Visual Bible (V2)\n\n- **时代与美术基调**：待填写\n- **禁区与防穿帮锚点**：禁止现代元素与油腻磨皮\n",
        overwrite,
    )
    starter_shots = {
        "shots": [
            {
                "shot_id": "S01",
                "duration_sec": 5.0,
                "ratio": "16:9",
                "spatial_preset": "indoor_wooden",
                "prompt": "Candlelit Tang dynasty wooden study, subtle camera push-in, crisp period props.",
                "asset_refs": ["scene_s01_ref"],
                "dialogue": "夜风起时，灯影忽然摇了一下。",
            }
        ]
    }
    _write_if_needed(
        project_dir / "shot_list.json",
        json.dumps(starter_shots, ensure_ascii=False, indent=2) + "\n",
        overwrite,
    )
    starter_assets = {
        "characters": {},
        "props": {},
        "scenes": {
            "scene_s01_ref": {
                "status": "pending",
                "canonical_path": "07_assets/scene_s01_ref.png",
            }
        },
    }
    _write_if_needed(
        project_dir / "asset_manifest.json",
        json.dumps(starter_assets, ensure_ascii=False, indent=2) + "\n",
        overwrite,
    )
    _write_if_needed(
        project_dir / "continuity_report.md",
        f"# {safe} · Continuity Report (V2)\n\n- 道具/角色锁检验记录：待运行\n",
        overwrite,
    )

    cast_path = project_dir / "08_audio" / "cast_voices.json"
    foley_path = project_dir / "08_audio" / "foley_cues.json"
    if overwrite or not cast_path.exists():
        init_cast_voices(project_dir)
    if overwrite or not foley_path.exists():
        init_foley_cues(project_dir)

    return project_dir

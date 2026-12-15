"""Stage 15 open editor adapters (ChatCut MCP, FCPXML 1.10, Jianying manifest)."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config


def _read_shots_for_timeline(project_dir: Path) -> list[dict[str, Any]]:
    shot_file = Path(project_dir) / "shot_list.json"
    if not shot_file.is_file():
        return []
    raw = json.loads(shot_file.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [dict(item) for item in raw]
    if isinstance(raw, dict) and isinstance(raw.get("shots"), list):
        return [dict(item) for item in raw["shots"]]
    return []


def _read_foley_cues(project_dir: Path) -> list[dict[str, Any]]:
    foley_file = Path(project_dir) / "08_audio" / "foley_cues.json"
    if not foley_file.is_file():
        return []
    raw = json.loads(foley_file.read_text(encoding="utf-8"))
    return [dict(item) for item in (raw.get("cues") or [])]


class EditorAdapter(ABC):
    """Abstract base class for Stage 15 timeline exporters."""

    name: str

    @abstractmethod
    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        """Export timeline assembly plan or interchange file into 09_edit/."""


class ChatCutEditorAdapter(EditorAdapter):
    """Produces 09_edit/chatcut_assembly_plan.json with ordered ChatCut MCP assembly steps."""

    name = "chatcut_mcp"

    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        pdir = Path(project_dir)
        shots = _read_shots_for_timeline(pdir)
        cues = _read_foley_cues(pdir)

        cursor = 0.0
        v1_clips: list[dict[str, Any]] = []
        a1_dialogue: list[dict[str, Any]] = []
        lj_markers: list[dict[str, Any]] = []
        for idx, shot in enumerate(shots):
            sid = str(shot.get("shot_id") or f"S{idx + 1:02d}")
            dur = float(shot.get("duration_sec", shot.get("duration", 4.0)))
            v1_clips.append(
                {
                    "shot_id": sid,
                    "media": f"07_assets/video/{sid}.mp4",
                    "start_sec": round(cursor, 3),
                    "duration_sec": dur,
                    "track": "V1",
                }
            )
            if shot.get("dialogue") or shot.get("narration"):
                a1_dialogue.append(
                    {
                        "shot_id": sid,
                        "media": f"08_audio/spatial_wav/{sid}.wav",
                        "start_sec": round(max(0.0, cursor - 0.25 if idx > 0 else cursor), 3),
                        "duration_sec": dur,
                        "track": "A1",
                        "cut_style": "J-cut" if idx > 0 else "straight",
                    }
                )
                if idx > 0:
                    lj_markers.append(
                        {
                            "at_sec": round(cursor, 3),
                            "type": "J-cut",
                            "note": f"{sid} audio leads picture by 0.25s",
                        }
                    )
            cursor += dur

        a2_foley = [
            {
                "cue_id": str(c.get("cue_id") or f"foley_{i + 1:03d}"),
                "shot_id": str(c.get("shot_id") or ""),
                "media": f"08_audio/spatial_wav/{c.get('cue_id', f'foley_{i + 1:03d}')}_{c.get('spatial_preset', 'indoor_wooden')}.wav",
                "at_sec": float(c.get("at_sec", 0.0)),
                "track": "A2",
            }
            for i, c in enumerate(cues)
        ]

        plan = {
            "adapter": self.name,
            "project_id": project_id,
            "total_duration_sec": round(cursor, 3),
            "tracks": {
                "V1_video": v1_clips,
                "A1_dialogue": a1_dialogue,
                "A2_foley": a2_foley,
                "A3_score": [{"media": "08_audio/score_theme.wav", "start_sec": 0.0, "track": "A3"}],
            },
            "lj_cut_markers": lj_markers,
            "ordered_mcp_calls": [
                {"tool": "manage_timelines", "args": {"projectId": project_id, "action": "create_or_select"}},
                {"tool": "edit_track", "args": {"projectId": project_id, "track": "V1", "clips": v1_clips}},
                {"tool": "edit_track", "args": {"projectId": project_id, "track": "A1", "clips": a1_dialogue}},
                {"tool": "isolate_voice", "args": {"projectId": project_id, "track": "A1"}},
                {"tool": "smooth_audio", "args": {"projectId": project_id, "track": "A1"}},
                {"tool": "edit_track", "args": {"projectId": project_id, "track": "A2", "clips": a2_foley}},
                {"tool": "manage_markers", "args": {"projectId": project_id, "markers": lj_markers}},
                {"tool": "edit_captions", "args": {"projectId": project_id, "action": "sync_srt", "path": "08_audio/subtitles.srt"}},
                {"tool": "export", "args": {"projectId": project_id, "format": "mp4", "outputDir": "11_output"}},
            ],
        }
        out_path = pdir / "09_edit" / "chatcut_assembly_plan.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        plan["output_path"] = str(out_path)
        return plan


class FcpXmlAdapter(EditorAdapter):
    """Generates well-formed FCPXML 1.10 at 09_edit/timeline.fcpxml."""

    name = "fcpxml"

    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        pdir = Path(project_dir)
        shots = _read_shots_for_timeline(pdir)
        fps = 24

        root = ET.Element("fcpxml", {"version": "1.10"})
        resources = ET.SubElement(root, "resources")
        ET.SubElement(
            resources,
            "format",
            {
                "id": "r1",
                "name": "FFVideoFormat1080p24",
                "frameDuration": f"1/{fps}s",
                "width": "1920",
                "height": "1080",
            },
        )

        total_frames = 0
        asset_entries: list[tuple[str, str, int, int]] = []
        for idx, shot in enumerate(shots, start=1):
            sid = str(shot.get("shot_id") or f"S{idx:02d}")
            dur_sec = float(shot.get("duration_sec", shot.get("duration", 4.0)))
            frames = max(1, int(round(dur_sec * fps)))
            rid = f"r_vid_{idx}"
            media_uri = (pdir / "07_assets" / "video" / f"{sid}.mp4").as_uri()
            asset = ET.SubElement(
                resources,
                "asset",
                {
                    "id": rid,
                    "name": sid,
                    "start": "0s",
                    "duration": f"{frames}/{fps}s",
                    "hasVideo": "1",
                    "hasAudio": "1",
                    "format": "r1",
                },
            )
            ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": media_uri})
            asset_entries.append((sid, rid, total_frames, frames))
            total_frames += frames

        library = ET.SubElement(root, "library")
        event = ET.SubElement(library, "event", {"name": pdir.name or "ai_film_v2"})
        proj = ET.SubElement(event, "project", {"name": f"{pdir.name or 'short_drama'}_v2"})
        sequence = ET.SubElement(
            proj,
            "sequence",
            {
                "format": "r1",
                "duration": f"{total_frames}/{fps}s",
                "tcStart": "0s",
                "tcFormat": "NDF",
            },
        )
        spine = ET.SubElement(sequence, "spine")
        for sid, rid, offset_frames, frames in asset_entries:
            ET.SubElement(
                spine,
                "asset-clip",
                {
                    "ref": rid,
                    "name": sid,
                    "offset": f"{offset_frames}/{fps}s",
                    "start": "0s",
                    "duration": f"{frames}/{fps}s",
                },
            )

        xml_str = ET.tostring(root, encoding="unicode")
        out_path = pdir / "09_edit" / "timeline.fcpxml"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + xml_str + "\n", encoding="utf-8")
        return {
            "adapter": self.name,
            "version": "1.10",
            "shot_count": len(asset_entries),
            "total_duration_sec": round(total_frames / fps, 3),
            "output_path": str(out_path),
        }


class JianyingManifestAdapter(EditorAdapter):
    """Generates CapCut / Jianying-compatible track & media manifest at 09_edit/jianying_pack.json."""

    name = "jianying_manifest"

    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        pdir = Path(project_dir)
        shots = _read_shots_for_timeline(pdir)
        cues = _read_foley_cues(pdir)

        cursor_us = 0
        video_segments: list[dict[str, Any]] = []
        text_segments: list[dict[str, Any]] = []
        for idx, shot in enumerate(shots, start=1):
            sid = str(shot.get("shot_id") or f"S{idx:02d}")
            dur_us = int(round(float(shot.get("duration_sec", shot.get("duration", 4.0))) * 1_000_000))
            video_segments.append(
                {
                    "id": f"seg_{idx:03d}",
                    "shot_id": sid,
                    "path": f"07_assets/video/{sid}.mp4",
                    "target_timerange": {"start": cursor_us, "duration": dur_us},
                }
            )
            if shot.get("dialogue") or shot.get("narration"):
                text_segments.append(
                    {
                        "id": f"sub_{idx:03d}",
                        "content": str(shot.get("dialogue") or shot.get("narration")),
                        "target_timerange": {"start": cursor_us, "duration": dur_us},
                    }
                )
            cursor_us += dur_us

        audio_segments = [
            {
                "id": str(c.get("cue_id") or f"aud_{i + 1:03d}"),
                "path": f"08_audio/spatial_wav/{c.get('cue_id', f'aud_{i + 1:03d}')}_{c.get('spatial_preset', 'indoor_wooden')}.wav",
                "target_timerange": {
                    "start": int(round(float(c.get("at_sec", 0.0)) * 1_000_000)),
                    "duration": 2_000_000,
                },
            }
            for i, c in enumerate(cues)
        ]

        pack = {
            "adapter": self.name,
            "canvas": {"width": 1920, "height": 1080, "fps": 24},
            "duration_us": cursor_us,
            "tracks": [
                {"type": "video", "segments": video_segments},
                {"type": "audio", "segments": audio_segments},
                {"type": "text", "segments": text_segments},
            ],
        }
        out_path = pdir / "09_edit" / "jianying_pack.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(pack, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        pack["output_path"] = str(out_path)
        return pack


EDITOR_ADAPTERS: dict[str, EditorAdapter] = {
    "chatcut_mcp": ChatCutEditorAdapter(),
    "fcpxml": FcpXmlAdapter(),
    "jianying_manifest": JianyingManifestAdapter(),
}


def get_editor_adapter(name: str) -> EditorAdapter:
    key = (name or "").strip().lower()
    if key not in EDITOR_ADAPTERS:
        raise ValueError(f"Unknown editor adapter '{name}'. Available: {sorted(EDITOR_ADAPTERS)}")
    return EDITOR_ADAPTERS[key]


def export_timeline(
    project_dir: Path,
    adapter: str = "chatcut_mcp",
    *,
    project_id: str = "<CHATCUT_PROJECT_ID>",
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Export project timeline using the selected Stage 15 editor adapter."""
    conf = cfg if cfg is not None else load_studio_config()
    chosen = adapter or (conf.raw.get("editor_adapters") or {}).get("default", "chatcut_mcp")
    return get_editor_adapter(chosen).export(Path(project_dir), project_id=project_id, cfg=conf)

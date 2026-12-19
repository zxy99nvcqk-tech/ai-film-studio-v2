"""Stage 15 open editor adapters (ChatCut MCP, FCPXML 1.10, Jianying manifest)."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config


def _canvas_for_ratio(ratio: str) -> tuple[int, int, str]:
    key = (ratio or "16:9").strip()
    mapping: dict[str, tuple[int, int, str]] = {
        "16:9": (1920, 1080, "FFVideoFormat1080p24"),
        "9:16": (1080, 1920, "FFVideoFormatRateUndefined"),
        "1:1": (1080, 1080, "FFVideoFormatRateUndefined"),
        "3:4": (1080, 1440, "FFVideoFormatRateUndefined"),
        "21:9": (2560, 1080, "FFVideoFormatRateUndefined"),
    }
    return mapping.get(key, (1920, 1080, "FFVideoFormat1080p24"))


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
    """Produces 09_edit/chatcut_assembly_plan.json with schema-valid ChatCut MCP assembly steps."""

    name = "chatcut_mcp"

    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        pdir = Path(project_dir).resolve()
        shots = _read_shots_for_timeline(pdir)
        cues = _read_foley_cues(pdir)
        fps = 24
        ratio = str(shots[0].get("ratio") or "16:9") if shots else "16:9"

        cursor = 0.0
        v1_clips: list[dict[str, Any]] = []
        a1_dialogue: list[dict[str, Any]] = []
        lj_markers: list[dict[str, Any]] = []
        push_paths: list[str] = []
        seen_paths: set[str] = set()
        edit_adds: list[dict[str, Any]] = []

        def _register_media(rel_path: str) -> str:
            abs_path = str((pdir / rel_path).resolve())
            if abs_path not in seen_paths:
                seen_paths.add(abs_path)
                push_paths.append(abs_path)
            return abs_path

        for idx, shot in enumerate(shots):
            sid = str(shot.get("shot_id") or f"S{idx + 1:02d}")
            dur = float(shot.get("duration_sec", shot.get("duration", 4.0)))
            start_frame = int(round(cursor * fps))
            dur_frames = max(1, int(round(dur * fps)))

            vid_rel = f"07_assets/video/{sid}.mp4"
            _register_media(vid_rel)
            v1_clips.append(
                {
                    "shot_id": sid,
                    "media": vid_rel,
                    "start_sec": round(cursor, 3),
                    "duration_sec": dur,
                    "start_frame": start_frame,
                    "duration_frames": dur_frames,
                    "track": "V1",
                }
            )
            edit_adds.append(
                {
                    "type": "video",
                    "assetId": f"<ASSET_ID:{sid}.mp4>",
                    "trackId": "V1",
                    "startFrame": start_frame,
                    "durationFrames": dur_frames,
                }
            )

            if shot.get("dialogue") or shot.get("narration"):
                a1_start_sec = max(0.0, cursor - 0.25 if idx > 0 else cursor)
                a1_start_frame = int(round(a1_start_sec * fps))
                aud_rel = f"08_audio/spatial_wav/{sid}.wav"
                _register_media(aud_rel)
                a1_dialogue.append(
                    {
                        "shot_id": sid,
                        "media": aud_rel,
                        "start_sec": round(a1_start_sec, 3),
                        "duration_sec": dur,
                        "start_frame": a1_start_frame,
                        "duration_frames": dur_frames,
                        "track": "A1",
                        "cut_style": "J-cut" if idx > 0 else "straight",
                    }
                )
                edit_adds.append(
                    {
                        "type": "audio",
                        "assetId": f"<ASSET_ID:{sid}.wav>",
                        "trackId": "A1",
                        "startFrame": a1_start_frame,
                        "durationFrames": dur_frames,
                    }
                )
                if idx > 0:
                    lj_markers.append(
                        {
                            "at_sec": round(cursor, 3),
                            "startFrame": start_frame,
                            "type": "J-cut",
                            "note": f"{sid} audio leads picture by 0.25s",
                        }
                    )
            cursor += dur

        a2_foley: list[dict[str, Any]] = []
        for i, c in enumerate(cues):
            cue_id = str(c.get("cue_id") or f"foley_{i + 1:03d}")
            preset = str(c.get("spatial_preset") or "indoor_wooden")
            at_sec = float(c.get("at_sec", 0.0))
            foley_dur = float(c.get("duration_sec", 2.0))
            foley_rel = f"08_audio/spatial_wav/{cue_id}_{preset}.wav"
            _register_media(foley_rel)
            start_frame = int(round(at_sec * fps))
            dur_frames = max(1, int(round(foley_dur * fps)))
            a2_foley.append(
                {
                    "cue_id": cue_id,
                    "shot_id": str(c.get("shot_id") or ""),
                    "media": foley_rel,
                    "at_sec": at_sec,
                    "duration_sec": foley_dur,
                    "start_frame": start_frame,
                    "duration_frames": dur_frames,
                    "track": "A2",
                }
            )
            edit_adds.append(
                {
                    "type": "audio",
                    "assetId": f"<ASSET_ID:{cue_id}_{preset}.wav>",
                    "trackId": "A2",
                    "startFrame": start_frame,
                    "durationFrames": dur_frames,
                }
            )

        srt_abs = str((pdir / "08_audio" / "subtitles.srt").resolve())
        mp4_abs = str((pdir / "11_output" / f"{pdir.name}_final.mp4").resolve())

        ordered_calls: list[dict[str, Any]] = [
            {
                "tool": "push_asset",
                "args": {
                    "projectId": project_id,
                    "filePath": push_paths,
                    "folder": "V2_Timeline_Media",
                },
            },
            {
                "tool": "manage_timelines",
                "args": {
                    "action": "create",
                    "projectId": project_id,
                    "name": f"{pdir.name}_v2",
                    "ratio": ratio,
                    "fps": fps,
                },
            },
            {
                "tool": "edit_track",
                "args": {
                    "action": "create",
                    "projectId": project_id,
                    "type": "audio",
                    "count": 3,
                },
            },
            {
                "tool": "edit_item",
                "args": {
                    "projectId": project_id,
                    "adds": edit_adds,
                },
            },
            {
                "tool": "isolate_voice",
                "args": {
                    "projectId": project_id,
                    "trackId": "A1",
                    "action": "apply",
                },
            },
            {
                "tool": "smooth_audio",
                "args": {
                    "projectId": project_id,
                    "trackIds": ["A1", "A2"],
                },
            },
        ]
        if lj_markers:
            ordered_calls.append(
                {
                    "tool": "manage_markers",
                    "args": {
                        "projectId": project_id,
                        "action": "batch_create",
                        "markers": [
                            {"startFrame": m["startFrame"], "note": m["note"]}
                            for m in lj_markers
                        ],
                    },
                }
            )
        ordered_calls.extend(
            [
                {
                    "tool": "edit_captions",
                    "args": {
                        "projectId": project_id,
                        "action": "import_subtitles",
                        "subtitleContent": f"@{srt_abs}",
                    },
                },
                {
                    "tool": "export",
                    "args": {
                        "projectId": project_id,
                        "format": "video",
                        "codec": "h264",
                        "resolution": "1080p",
                        "fps": fps,
                        "outputPath": mp4_abs,
                    },
                },
            ]
        )

        plan = {
            "adapter": self.name,
            "project_id": project_id,
            "fps": fps,
            "ratio": ratio,
            "total_duration_sec": round(cursor, 3),
            "tracks": {
                "V1_video": v1_clips,
                "A1_dialogue": a1_dialogue,
                "A2_foley": a2_foley,
                "A3_score": [{"media": "08_audio/score_theme.wav", "start_sec": 0.0, "track": "A3"}],
            },
            "lj_cut_markers": lj_markers,
            "ordered_mcp_calls": ordered_calls,
            "optional_jianying_draft_export": {
                "tool": "export",
                "args": {
                    "projectId": project_id,
                    "format": "jianying",
                },
            },
        }
        out_path = pdir / "09_edit" / "chatcut_assembly_plan.json"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        plan["output_path"] = str(out_path)
        return plan


class FcpXmlAdapter(EditorAdapter):
    """Generates well-formed FCPXML 1.10 at 09_edit/timeline.fcpxml with picture + audio lanes."""

    name = "fcpxml"

    def export(
        self,
        project_dir: Path,
        *,
        project_id: str = "<CHATCUT_PROJECT_ID>",
        cfg: StudioConfig | None = None,
    ) -> dict[str, Any]:
        pdir = Path(project_dir).resolve()
        shots = _read_shots_for_timeline(pdir)
        cues = _read_foley_cues(pdir)
        fps = 24
        ratio = str(shots[0].get("ratio") or "16:9") if shots else "16:9"
        width, height, fmt_name = _canvas_for_ratio(ratio)

        root = ET.Element("fcpxml", {"version": "1.10"})
        resources = ET.SubElement(root, "resources")
        ET.SubElement(
            resources,
            "format",
            {
                "id": "r1",
                "name": fmt_name,
                "frameDuration": f"1/{fps}s",
                "width": str(width),
                "height": str(height),
            },
        )

        cues_by_shot: dict[str, list[tuple[int, dict[str, Any]]]] = {}
        for c_idx, cue in enumerate(cues, start=1):
            c_sid = str(cue.get("shot_id") or "").strip()
            cues_by_shot.setdefault(c_sid, []).append((c_idx, cue))

        total_frames = 0
        shot_nodes: list[dict[str, Any]] = []
        for idx, shot in enumerate(shots, start=1):
            sid = str(shot.get("shot_id") or f"S{idx:02d}")
            dur_sec = float(shot.get("duration_sec", shot.get("duration", 4.0)))
            frames = max(1, int(round(dur_sec * fps)))
            vid_rid = f"r_vid_{idx}"
            vid_uri = (pdir / "07_assets" / "video" / f"{sid}.mp4").resolve().as_uri()
            asset = ET.SubElement(
                resources,
                "asset",
                {
                    "id": vid_rid,
                    "name": sid,
                    "start": "0s",
                    "duration": f"{frames}/{fps}s",
                    "hasVideo": "1",
                    "hasAudio": "1",
                    "format": "r1",
                },
            )
            ET.SubElement(asset, "media-rep", {"kind": "original-media", "src": vid_uri})

            dialogue_entry: tuple[str, str, int] | None = None
            if shot.get("dialogue") or shot.get("narration"):
                aud_rid = f"r_aud_{idx}"
                aud_uri = (pdir / "08_audio" / "spatial_wav" / f"{sid}.wav").resolve().as_uri()
                aud_asset = ET.SubElement(
                    resources,
                    "asset",
                    {
                        "id": aud_rid,
                        "name": f"{sid}_dialogue",
                        "start": "0s",
                        "duration": f"{frames}/{fps}s",
                        "hasVideo": "0",
                        "hasAudio": "1",
                    },
                )
                ET.SubElement(aud_asset, "media-rep", {"kind": "original-media", "src": aud_uri})
                dialogue_entry = (aud_rid, f"{sid}_dialogue", frames)

            foley_entries: list[tuple[str, str, int, int]] = []
            for c_idx, cue in cues_by_shot.get(sid, []):
                cue_id = str(cue.get("cue_id") or f"foley_{c_idx:03d}")
                preset = str(cue.get("spatial_preset") or "indoor_wooden")
                c_dur = float(cue.get("duration_sec", 2.0))
                c_frames = max(1, int(round(c_dur * fps)))
                c_at_sec = float(cue.get("at_sec", 0.0))
                c_offset = max(0, int(round(c_at_sec * fps)) - total_frames)
                f_rid = f"r_foley_{c_idx}"
                f_uri = (pdir / "08_audio" / "spatial_wav" / f"{cue_id}_{preset}.wav").resolve().as_uri()
                f_asset = ET.SubElement(
                    resources,
                    "asset",
                    {
                        "id": f_rid,
                        "name": cue_id,
                        "start": "0s",
                        "duration": f"{c_frames}/{fps}s",
                        "hasVideo": "0",
                        "hasAudio": "1",
                    },
                )
                ET.SubElement(f_asset, "media-rep", {"kind": "original-media", "src": f_uri})
                foley_entries.append((f_rid, cue_id, c_offset, c_frames))

            shot_nodes.append(
                {
                    "sid": sid,
                    "vid_rid": vid_rid,
                    "offset": total_frames,
                    "frames": frames,
                    "dialogue": dialogue_entry,
                    "foleys": foley_entries,
                }
            )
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
        for node in shot_nodes:
            v_clip = ET.SubElement(
                spine,
                "asset-clip",
                {
                    "ref": node["vid_rid"],
                    "name": node["sid"],
                    "offset": f"{node['offset']}/{fps}s",
                    "start": "0s",
                    "duration": f"{node['frames']}/{fps}s",
                },
            )
            if node["dialogue"] is not None:
                a_rid, a_name, a_frames = node["dialogue"]
                ET.SubElement(
                    v_clip,
                    "asset-clip",
                    {
                        "ref": a_rid,
                        "name": a_name,
                        "lane": "-1",
                        "offset": "0s",
                        "start": "0s",
                        "duration": f"{a_frames}/{fps}s",
                    },
                )
            for f_rid, f_name, f_offset, f_frames in node["foleys"]:
                ET.SubElement(
                    v_clip,
                    "asset-clip",
                    {
                        "ref": f_rid,
                        "name": f_name,
                        "lane": "-2",
                        "offset": f"{f_offset}/{fps}s",
                        "start": "0s",
                        "duration": f"{f_frames}/{fps}s",
                    },
                )

        xml_str = ET.tostring(root, encoding="unicode")
        out_path = pdir / "09_edit" / "timeline.fcpxml"
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text('<?xml version="1.0" encoding="UTF-8"?>\n' + xml_str + "\n", encoding="utf-8")
        return {
            "adapter": self.name,
            "version": "1.10",
            "ratio": ratio,
            "canvas": {"width": width, "height": height, "fps": fps},
            "shot_count": len(shot_nodes),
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
        pdir = Path(project_dir).resolve()
        shots = _read_shots_for_timeline(pdir)
        cues = _read_foley_cues(pdir)
        ratio = str(shots[0].get("ratio") or "16:9") if shots else "16:9"
        width, height, _fmt = _canvas_for_ratio(ratio)

        cursor_us = 0
        video_segments: list[dict[str, Any]] = []
        dialogue_segments: list[dict[str, Any]] = []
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
                dialogue_segments.append(
                    {
                        "id": f"dlg_{idx:03d}",
                        "shot_id": sid,
                        "path": f"08_audio/spatial_wav/{sid}.wav",
                        "target_timerange": {"start": cursor_us, "duration": dur_us},
                    }
                )
                text_segments.append(
                    {
                        "id": f"sub_{idx:03d}",
                        "content": str(shot.get("dialogue") or shot.get("narration")),
                        "target_timerange": {"start": cursor_us, "duration": dur_us},
                    }
                )
            cursor_us += dur_us

        foley_segments = [
            {
                "id": str(c.get("cue_id") or f"aud_{i + 1:03d}"),
                "path": f"08_audio/spatial_wav/{c.get('cue_id', f'aud_{i + 1:03d}')}_{c.get('spatial_preset', 'indoor_wooden')}.wav",
                "target_timerange": {
                    "start": int(round(float(c.get("at_sec", 0.0)) * 1_000_000)),
                    "duration": int(round(float(c.get("duration_sec", 2.0)) * 1_000_000)),
                },
            }
            for i, c in enumerate(cues)
        ]

        pack = {
            "adapter": self.name,
            "ratio": ratio,
            "canvas": {"width": width, "height": height, "fps": 24},
            "duration_us": cursor_us,
            "native_draft_note": (
                "本文件为轻量化轨道清单（便于二次脚本处理）。如需剪映/CapCut 可直接双击打开的原生草稿，"
                "请在 ChatCut 中执行 export(projectId, format='jianying')。"
            ),
            "tracks": [
                {"type": "video", "role": "V1_video", "segments": video_segments},
                {"type": "audio", "role": "A1_dialogue", "segments": dialogue_segments},
                {"type": "audio", "role": "A2_foley", "segments": foley_segments},
                {"type": "text", "role": "subtitles", "segments": text_segments},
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

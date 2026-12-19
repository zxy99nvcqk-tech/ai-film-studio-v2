"""Stage 14 multi-character voice casting, lossless FFmpeg spatial audio, SRT & Foley planning."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config
from .local_llm import format_subtitles

DEFAULT_CAST_VOICES: list[dict[str, Any]] = [
    {
        "character_id": "narrator",
        "display_name": "说书人/旁白",
        "voice_id": "zh_narrator_warm_01",
        "speed": 1.0,
        "emotion": "restrained_literary",
        "backend": "chatcut_seed_audio",
    },
    {
        "character_id": "protagonist",
        "display_name": "主角",
        "voice_id": "zh_male_lead_01",
        "speed": 1.0,
        "emotion": "steady",
        "backend": "chatcut_seed_audio",
    },
]

DEFAULT_FOLEY_CUES: list[dict[str, Any]] = [
    {
        "cue_id": "foley_001",
        "shot_id": "S01",
        "at_sec": 0.0,
        "duration_sec": 3.0,
        "category": "ambience",
        "description": "夜风拂过木窗与远檐细响",
        "prompt_en": "gentle night wind brushing old wooden lattice window with faint creaking eaves",
        "spatial_preset": "indoor_wooden",
    }
]


def _read_shots(project_dir: Path) -> list[dict[str, Any]]:
    shot_file = Path(project_dir) / "shot_list.json"
    if not shot_file.is_file():
        return []
    raw = json.loads(shot_file.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [dict(item) for item in raw]
    if isinstance(raw, dict) and isinstance(raw.get("shots"), list):
        return [dict(item) for item in raw["shots"]]
    return []


def _format_srt_timestamp(seconds: float) -> str:
    total_ms = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(total_ms, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_subtitles_srt(
    project_dir: Path,
    *,
    use_llm: bool = False,
    cfg: StudioConfig | None = None,
) -> dict[str, Any]:
    """Generate 08_audio/subtitles.srt from shot_list.json (deterministic or local LLM formatted)."""
    pdir = Path(project_dir).resolve()
    shots = _read_shots(pdir)
    audio_dir = pdir / "08_audio"
    audio_dir.mkdir(parents=True, exist_ok=True)
    srt_path = audio_dir / "subtitles.srt"

    cursor = 0.0
    dialogue_lines: list[dict[str, Any]] = []
    blocks: list[str] = []

    for idx, shot in enumerate(shots, start=1):
        dur = float(shot.get("duration_sec", shot.get("duration", 4.0)))
        text = str(shot.get("dialogue") or shot.get("narration") or "").strip()
        start_sec = cursor
        end_sec = cursor + max(0.2, dur)
        cursor += max(0.0, dur)
        if not text:
            continue
        seq = len(blocks) + 1
        start_ts = _format_srt_timestamp(start_sec)
        end_ts = _format_srt_timestamp(end_sec)
        dialogue_lines.append(
            {
                "index": seq,
                "shot_id": str(shot.get("shot_id") or f"S{idx:02d}"),
                "start": start_ts,
                "end": end_ts,
                "text": text,
            }
        )
        blocks.append(f"{seq}\n{start_ts} --> {end_ts}\n{text}\n")

    deterministic_srt = "\n".join(blocks).rstrip() + ("\n" if blocks else "")
    used_llm = False
    final_srt = deterministic_srt

    if use_llm and dialogue_lines:
        llm_res = format_subtitles(dialogue_lines, cfg=cfg)
        if llm_res.get("ok") and str(llm_res.get("content") or "").strip():
            final_srt = str(llm_res["content"]).strip() + "\n"
            used_llm = True

    srt_path.write_text(final_srt, encoding="utf-8")
    return {
        "ok": True,
        "line_count": len(dialogue_lines),
        "srt_path": str(srt_path),
        "used_llm": used_llm,
    }


def init_cast_voices(
    project_dir: Path,
    cast: list[dict[str, Any]] | None = None,
) -> Path:
    """Write or initialize 08_audio/cast_voices.json."""
    out_path = Path(project_dir) / "08_audio" / "cast_voices.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"cast": cast if cast is not None else list(DEFAULT_CAST_VOICES)}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def init_foley_cues(
    project_dir: Path,
    cues: list[dict[str, Any]] | None = None,
) -> Path:
    """Write or initialize 08_audio/foley_cues.json."""
    out_path = Path(project_dir) / "08_audio" / "foley_cues.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    payload = {"cues": cues if cues is not None else list(DEFAULT_FOLEY_CUES)}
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out_path


def build_spatial_ffmpeg_cmd(
    input_wav: Path | str,
    output_wav: Path | str,
    preset: str = "indoor_wooden",
    cfg: StudioConfig | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> list[str]:
    """Build lossless 44.1kHz stereo PCM WAV FFmpeg command with spatial room filter (never atempo)."""
    conf = cfg if cfg is not None else load_studio_config()
    presets = conf.spatial_presets
    key = (preset or "indoor_wooden").strip()
    if key not in presets:
        raise ValueError(f"Unknown spatial preset '{preset}'. Available: {sorted(presets)}")

    audio_cfg = conf.raw.get("audio") or {}
    sample_rate = int(audio_cfg.get("sample_rate", 44100))
    channels = int(audio_cfg.get("channels", 2))
    filterchain = presets[key]

    return [
        ffmpeg_bin,
        "-y",
        "-i",
        str(input_wav),
        "-af",
        filterchain,
        "-ar",
        str(sample_rate),
        "-ac",
        str(channels),
        "-c:a",
        "pcm_s16le",
        str(output_wav),
    ]


def build_audio_plan(
    project_dir: Path,
    *,
    project_id: str = "<CHATCUT_PROJECT_ID>",
    cfg: StudioConfig | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> dict[str, Any]:
    """Generate 08_audio/chatcut_audio_unification_plan.json from shot_list, cast_voices & foley_cues."""
    conf = cfg if cfg is not None else load_studio_config()
    pdir = Path(project_dir).resolve()
    audio_dir = pdir / "08_audio"
    cast_path = audio_dir / "cast_voices.json"
    foley_path = audio_dir / "foley_cues.json"

    if not cast_path.is_file():
        init_cast_voices(pdir)
    if not foley_path.is_file():
        init_foley_cues(pdir)

    cast_data = json.loads(cast_path.read_text(encoding="utf-8"))
    foley_data = json.loads(foley_path.read_text(encoding="utf-8"))
    shots = _read_shots(pdir)
    cues = foley_data.get("cues") or []

    spatial_commands: list[dict[str, Any]] = []
    dialogue_tts_calls: list[dict[str, Any]] = []
    dialogue_estimate_entries: list[dict[str, Any]] = []

    for idx, shot in enumerate(shots, start=1):
        sid = str(shot.get("shot_id") or f"S{idx:02d}")
        text = str(shot.get("dialogue") or shot.get("narration") or "").strip()
        if not text:
            continue
        preset = str(shot.get("spatial_preset") or "indoor_wooden")
        in_wav = audio_dir / "raw_lines" / f"{sid}.wav"
        out_wav = audio_dir / "spatial_wav" / f"{sid}.wav"
        cmd = build_spatial_ffmpeg_cmd(
            in_wav,
            out_wav,
            preset=preset,
            cfg=conf,
            ffmpeg_bin=ffmpeg_bin,
        )
        spatial_commands.append(
            {
                "kind": "dialogue",
                "shot_id": sid,
                "preset": preset,
                "input_wav": str(in_wav),
                "output_wav": str(out_wav),
                "command": cmd,
            }
        )
        voice_input: dict[str, Any] = {
            "projectId": project_id,
            "provider": "seed-audio",
            "modelId": "seed-audio-1.5",
            "text": text,
            "includeSfx": False,
            "includeBgm": False,
            "outputFormat": "wav",
            "sampleRate": int((conf.raw.get("audio") or {}).get("sample_rate", 44100)),
            "name": f"{sid}_dialogue",
            "folder": "V2_Audio/Dialogue",
        }
        if shot.get("voice_ref"):
            voice_input["voiceRef"] = str(shot["voice_ref"])
        dialogue_tts_calls.append(
            {
                "shot_id": sid,
                "tool": "submit_voice",
                "args": voice_input,
            }
        )
        dialogue_estimate_entries.append(
            {
                "id": f"{sid}_voice",
                "tool": "submit_voice",
                "input": voice_input,
            }
        )

    foley_alt_calls: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues, start=1):
        cue_id = str(cue.get("cue_id") or f"foley_{idx:03d}")
        preset = str(cue.get("spatial_preset") or "indoor_wooden")
        in_wav = audio_dir / "raw_lines" / f"{cue_id}.wav"
        out_wav = audio_dir / "spatial_wav" / f"{cue_id}_{preset}.wav"
        cmd = build_spatial_ffmpeg_cmd(
            in_wav,
            out_wav,
            preset=preset,
            cfg=conf,
            ffmpeg_bin=ffmpeg_bin,
        )
        spatial_commands.append(
            {
                "kind": "foley",
                "cue_id": cue_id,
                "shot_id": str(cue.get("shot_id") or ""),
                "preset": preset,
                "input_wav": str(in_wav),
                "output_wav": str(out_wav),
                "command": cmd,
            }
        )
        prompt_en = str(cue.get("prompt_en") or "").strip()
        foley_alt_calls.append(
            {
                "cue_id": cue_id,
                "shot_id": str(cue.get("shot_id") or ""),
                "tool": "submit_sound",
                "note": "submit_sound requires English prompt only (<=450 chars);中文描述请走 Seed Audio 1.5 的 submit_voice",
                "args": {
                    "projectId": project_id,
                    "prompt": prompt_en or f"<ENGLISH_SFX_PROMPT_FOR:{cue_id}>",
                    "durationSeconds": float(cue.get("duration_sec", 3.0)),
                    "name": cue_id,
                    "folder": "V2_Audio/Foley",
                },
            }
        )

    first_shot_id = str(shots[0].get("shot_id") or "S01") if shots else "S01"
    plan = {
        "project_id": project_id,
        "cast_count": len(cast_data.get("cast") or []),
        "dialogue_count": len(dialogue_tts_calls),
        "foley_count": len(cues),
        "spatial_ffmpeg_commands": spatial_commands,
        "chatcut_audio_unification": {
            "step_0_dialogue_estimate": {
                "tool": "estimate_generation",
                "args": {
                    "projectId": project_id,
                    "entries": dialogue_estimate_entries,
                },
            },
            "step_0_dialogue_tts_calls": dialogue_tts_calls,
            "step_1_isolate_voice": {
                "tool": "isolate_voice",
                "args": {
                    "projectId": project_id,
                    "trackId": "A1",
                    "action": "apply",
                },
            },
            "step_2_smooth_audio": {
                "tool": "smooth_audio",
                "args": {
                    "projectId": project_id,
                    "trackIds": ["A1", "A2"],
                },
            },
            "step_3_seed_audio_1_5_foley": {
                "tool": "submit_voice",
                "args": {
                    "projectId": project_id,
                    "provider": "seed-audio",
                    "modelId": "seed-audio-1.5",
                    "videoAssetId": f"<VIDEO_ASSET_ID:{first_shot_id}>",
                    "includeSfx": True,
                    "includeBgm": False,
                    "outputFormat": "wav",
                    "sampleRate": int((conf.raw.get("audio") or {}).get("sample_rate", 44100)),
                },
                "per_cue_options": foley_alt_calls,
            },
        },
    }
    plan_path = audio_dir / "chatcut_audio_unification_plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan["plan_path"] = str(plan_path)
    return plan


def run_spatial_audio(
    project_dir: Path,
    *,
    cfg: StudioConfig | None = None,
    ffmpeg_bin: str = "ffmpeg",
    strict: bool = False,
) -> dict[str, Any]:
    """Execute FFmpeg spatial room processing for every raw WAV present in 08_audio/raw_lines/."""
    pdir = Path(project_dir).resolve()
    plan = build_audio_plan(pdir, cfg=cfg, ffmpeg_bin=ffmpeg_bin)
    spatial_dir = pdir / "08_audio" / "spatial_wav"
    spatial_dir.mkdir(parents=True, exist_ok=True)

    rendered: list[dict[str, str]] = []
    skipped_missing: list[dict[str, str]] = []

    for entry in plan.get("spatial_ffmpeg_commands") or []:
        in_wav = Path(str(entry["input_wav"]))
        out_wav = Path(str(entry["output_wav"]))
        label = str(entry.get("cue_id") or entry.get("shot_id") or in_wav.name)
        if not in_wav.is_file():
            if strict:
                raise FileNotFoundError(f"Missing raw audio WAV for '{label}': {in_wav}")
            skipped_missing.append({"id": label, "kind": str(entry.get("kind") or ""), "input_wav": str(in_wav)})
            continue

        out_wav.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(entry["command"], capture_output=True, text=True, check=True)
        rendered.append(
            {
                "id": label,
                "kind": str(entry.get("kind") or ""),
                "input_wav": str(in_wav),
                "output_wav": str(out_wav),
            }
        )

    return {
        "ok": True,
        "rendered": rendered,
        "skipped_missing": skipped_missing,
        "total_commands": len(plan.get("spatial_ffmpeg_commands") or []),
    }

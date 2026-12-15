"""Stage 14 multi-character voice casting, lossless FFmpeg spatial audio & Foley planning."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .config import StudioConfig, load_studio_config

DEFAULT_CAST_VOICES: list[dict[str, Any]] = [
    {
        "character_id": "narrator",
        "display_name": "说书人/旁白",
        "voice_id": "zh_narrator_warm_01",
        "speed": 1.0,
        "emotion": "restrained_literary",
        "backend": "local_voicestudio",
    },
    {
        "character_id": "protagonist",
        "display_name": "主角",
        "voice_id": "zh_male_lead_01",
        "speed": 1.0,
        "emotion": "steady",
        "backend": "local_voicestudio",
    },
]

DEFAULT_FOLEY_CUES: list[dict[str, Any]] = [
    {
        "cue_id": "foley_001",
        "shot_id": "S01",
        "at_sec": 0.0,
        "category": "ambience",
        "description": "夜风拂过木窗与远檐细响",
        "spatial_preset": "indoor_wooden",
    }
]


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
    cfg: StudioConfig | None = None,
    ffmpeg_bin: str = "ffmpeg",
) -> dict[str, Any]:
    """Generate 08_audio/chatcut_audio_unification_plan.json from cast_voices & foley_cues."""
    conf = cfg if cfg is not None else load_studio_config()
    pdir = Path(project_dir)
    audio_dir = pdir / "08_audio"
    cast_path = audio_dir / "cast_voices.json"
    foley_path = audio_dir / "foley_cues.json"

    if not cast_path.is_file():
        init_cast_voices(pdir)
    if not foley_path.is_file():
        init_foley_cues(pdir)

    cast_data = json.loads(cast_path.read_text(encoding="utf-8"))
    foley_data = json.loads(foley_path.read_text(encoding="utf-8"))
    cues = foley_data.get("cues") or []

    spatial_commands: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues, start=1):
        cue_id = str(cue.get("cue_id") or f"cue_{idx:03d}")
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
                "cue_id": cue_id,
                "shot_id": cue.get("shot_id", ""),
                "preset": preset,
                "command": cmd,
            }
        )

    plan = {
        "cast_count": len(cast_data.get("cast") or []),
        "foley_count": len(cues),
        "spatial_ffmpeg_commands": spatial_commands,
        "chatcut_audio_unification": {
            "step_1_isolate_voice": {"tool": "isolate_voice", "target": "A1_dialogue"},
            "step_2_smooth_audio": {"tool": "smooth_audio", "target": "A1_dialogue"},
            "step_3_seed_audio_1_5_foley": {
                "tool": "submit_sound",
                "mode": "seed_audio_1_5",
                "includeSfx": True,
                "includeBgm": False,
                "cues": cues,
            },
        },
    }
    plan_path = audio_dir / "chatcut_audio_unification_plan.json"
    plan_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    plan["plan_path"] = str(plan_path)
    return plan

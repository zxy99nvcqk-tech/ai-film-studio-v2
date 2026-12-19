"""Unified CLI for AI Film Studio V2 (`python3 -m studio_v2.cli`)."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Any

from .audio_pipeline import (
    build_audio_plan,
    build_minimax_tts_plan,
    build_subtitles_srt,
    run_spatial_audio,
)
from .config import load_studio_config
from .editor_bridge import export_timeline
from .local_image import (
    GateError,
    check_builtin_fallback_gate,
    check_image_health,
    generate_asset_attempt,
    record_attempt_review,
)
from .local_llm import chat, check_llm_health, expand_shot_prompts
from .project import init_v2_project
from .video_router import MiniMaxH3ApiAdapter, fetch_minimax_videos, get_video_provider, load_shot_list


def _find_binary(name: str) -> str | None:
    found = shutil.which(name)
    if found:
        return found
    for prefix in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        cand = Path(prefix) / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return None


def _cmd_health(_args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    llm_info = check_llm_health(cfg=cfg)
    img_info = check_image_health(cfg=cfg)
    ffmpeg_path = _find_binary("ffmpeg")
    ffprobe_path = _find_binary("ffprobe")
    report: dict[str, Any] = {
        "ok": bool(llm_info.get("reachable") and img_info.get("reachable") and ffmpeg_path),
        "config": cfg.public_dict(),
        "local_llm": llm_info,
        "local_image": img_info,
        "binaries": {
            "ffmpeg": {"found": bool(ffmpeg_path), "path": ffmpeg_path or ""},
            "ffprobe": {"found": bool(ffprobe_path), "path": ffprobe_path or ""},
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["ok"] else 1


def _cmd_init(args: argparse.Namespace) -> int:
    pdir = init_v2_project(args.slug, args.root_dir, overwrite=args.overwrite)
    print(json.dumps({"ok": True, "project_dir": str(pdir)}, ensure_ascii=False, indent=2))
    return 0


def _cmd_llm(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    res = chat(
        args.prompt,
        role=args.role,
        system_prompt=args.system,
        model=args.model,
        cfg=cfg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_img_gen(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    res = generate_asset_attempt(
        Path(args.project_dir),
        args.asset_id,
        args.prompt,
        ratio=args.ratio,
        size=args.size,
        force_hq=args.force_hq,
        cfg=cfg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_img_review(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    promote = Path(args.promote_to) if args.promote_to else None
    res = record_attempt_review(
        Path(args.project_dir),
        args.asset_id,
        args.attempt,
        accepted=args.accept,
        feedback=args.feedback,
        promote_to=promote,
        cfg=cfg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_img_gate(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    try:
        res = check_builtin_fallback_gate(Path(args.project_dir), args.asset_id, cfg=cfg)
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return 0
    except GateError as exc:
        print(json.dumps({"unlocked": False, "error": str(exc)}, ensure_ascii=False, indent=2))
        return 2


def _cmd_video_plan(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    provider = get_video_provider(args.provider)
    if isinstance(provider, MiniMaxH3ApiAdapter):
        res = provider.build_plan(
            Path(args.project_dir),
            model=args.model,
            project_id=args.project_id,
            dry_run=not args.live,
            wait=args.wait,
            cfg=cfg,
        )
    else:
        res = provider.build_plan(
            Path(args.project_dir),
            model=args.model,
            project_id=args.project_id,
            dry_run=not args.live,
            cfg=cfg,
        )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_video_fetch(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    res = fetch_minimax_videos(
        Path(args.project_dir),
        force=args.force,
        poll_interval_sec=args.poll_interval,
        timeout_sec=args.timeout,
        cfg=cfg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_tts_plan(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    if args.provider != "minimax_tts":
        raise ValueError(f"Unsupported tts provider '{args.provider}'. Available: ['minimax_tts']")
    res = build_minimax_tts_plan(
        Path(args.project_dir),
        model=args.model,
        dry_run=not args.live,
        cfg=cfg,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_audio_plan(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    ffmpeg_bin = _find_binary("ffmpeg") or "ffmpeg"
    res = build_audio_plan(
        Path(args.project_dir),
        project_id=args.project_id,
        cfg=cfg,
        ffmpeg_bin=ffmpeg_bin,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_audio_render(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    ffmpeg_bin = _find_binary("ffmpeg") or "ffmpeg"
    res = run_spatial_audio(
        Path(args.project_dir),
        cfg=cfg,
        ffmpeg_bin=ffmpeg_bin,
        strict=args.strict,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_build_srt(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    res = build_subtitles_srt(Path(args.project_dir), use_llm=args.use_llm, cfg=cfg)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def _cmd_expand_shots(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    pdir = Path(args.project_dir).resolve()
    shots = load_shot_list(pdir)
    vb_path = pdir / "visual_bible.md"
    visual_bible = vb_path.read_text(encoding="utf-8") if vb_path.is_file() else ""
    res = expand_shot_prompts(shots, visual_bible=visual_bible, cfg=cfg)

    out_dir = pdir / "07_assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    raw_path = out_dir / "expanded_shots_raw.txt"
    content = str(res.get("content") or "")
    raw_path.write_text(content, encoding="utf-8")
    res["raw_output_path"] = str(raw_path)

    stripped = content.strip()
    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            stripped = "\n".join(lines[1:-1]).strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, (list, dict)):
            json_path = out_dir / "expanded_shots.json"
            json_path.write_text(json.dumps(parsed, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            res["json_output_path"] = str(json_path)
    except Exception:
        pass

    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0 if res.get("ok") else 1


def _cmd_export_timeline(args: argparse.Namespace) -> int:
    cfg = load_studio_config()
    ffmpeg_bin = _find_binary("ffmpeg") or "ffmpeg"
    res = export_timeline(
        Path(args.project_dir),
        adapter=args.adapter,
        project_id=args.project_id,
        cfg=cfg,
        render=args.render,
        ffmpeg_bin=ffmpeg_bin,
    )
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="studio_v2.cli", description="AI Film Studio V2 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("health", help="Probe local 8000/8189 services and ffmpeg/ffprobe")

    p_init = sub.add_parser("init", help="Initialize a V2 short-drama project")
    p_init.add_argument("--slug", required=True)
    p_init.add_argument("--root-dir", default="01_PROJECTS")
    p_init.add_argument("--overwrite", action="store_true")

    p_llm = sub.add_parser("llm", help="Call local LLM with role routing")
    p_llm.add_argument("--role", default="copywriting", choices=["copywriting", "analysis", "routing"])
    p_llm.add_argument("--prompt", required=True)
    p_llm.add_argument("--system", default="")
    p_llm.add_argument("--model", default=None)

    p_ig = sub.add_parser("img-gen", help="Generate next local image attempt (1-4 turbo, 5-10 HQ)")
    p_ig.add_argument("--project-dir", required=True)
    p_ig.add_argument("--asset-id", required=True)
    p_ig.add_argument("--prompt", required=True)
    p_ig.add_argument("--ratio", default="16:9")
    p_ig.add_argument("--size", default=None)
    p_ig.add_argument("--force-hq", action="store_true")

    p_ir = sub.add_parser("img-review", help="Accept or reject a generated local image attempt")
    p_ir.add_argument("--project-dir", required=True)
    p_ir.add_argument("--asset-id", required=True)
    p_ir.add_argument("--attempt", type=int, required=True)
    grp = p_ir.add_mutually_exclusive_group(required=True)
    grp.add_argument("--accept", action="store_true")
    grp.add_argument("--reject", action="store_true")
    p_ir.add_argument("--feedback", default="")
    p_ir.add_argument("--promote-to", default=None)

    p_gate = sub.add_parser("img-gate", help="Verify >=10 rejected local attempts before fallback")
    p_gate.add_argument("--project-dir", required=True)
    p_gate.add_argument("--asset-id", required=True)

    p_vp = sub.add_parser("video-plan", help="Generate Stage 13 video plan or dry-run payloads")
    p_vp.add_argument("--project-dir", required=True)
    p_vp.add_argument("--provider", default="chatcut_mcp")
    p_vp.add_argument("--model", default=None)
    p_vp.add_argument("--project-id", default="<CHATCUT_PROJECT_ID>")
    p_vp.add_argument("--live", action="store_true", help="Submit live HTTP request (MiniMax API)")
    p_vp.add_argument("--wait", action="store_true", help="Poll and download finished MP4s after live MiniMax submit")

    p_vf = sub.add_parser("video-fetch", help="Poll and download previously submitted MiniMax video tasks")
    p_vf.add_argument("--project-dir", required=True)
    p_vf.add_argument("--force", action="store_true", help="Re-download even if local MP4 already exists")
    p_vf.add_argument("--poll-interval", type=float, default=None)
    p_vf.add_argument("--timeout", type=float, default=None)

    p_tp = sub.add_parser("tts-plan", help="Generate optional Stage 14 MiniMax TTS plan or submit live")
    p_tp.add_argument("--project-dir", required=True)
    p_tp.add_argument("--provider", default="minimax_tts", choices=["minimax_tts"])
    p_tp.add_argument("--model", default=None)
    p_tp.add_argument("--live", action="store_true", help="Submit live HTTP request (MiniMax TTS API)")

    p_ap = sub.add_parser("audio-plan", help="Generate Stage 14 spatial FFmpeg & ChatCut audio plan")
    p_ap.add_argument("--project-dir", required=True)
    p_ap.add_argument("--project-id", default="<CHATCUT_PROJECT_ID>")

    p_ar = sub.add_parser("audio-render", help="Run FFmpeg spatial room processing on existing raw WAVs")
    p_ar.add_argument("--project-dir", required=True)
    p_ar.add_argument("--strict", action="store_true", help="Fail if any raw WAV is missing")

    p_srt = sub.add_parser("build-srt", help="Generate 08_audio/subtitles.srt from shot_list.json")
    p_srt.add_argument("--project-dir", required=True)
    p_srt.add_argument("--use-llm", action="store_true", help="Refine SRT formatting with local LLM")

    p_es = sub.add_parser("expand-shots", help="Expand shot prompts using local copywriting LLM")
    p_es.add_argument("--project-dir", required=True)

    p_et = sub.add_parser("export-timeline", help="Export Stage 15 timeline (chatcut_mcp/fcpxml/jianying_manifest/direct_mp4)")
    p_et.add_argument("--project-dir", required=True)
    p_et.add_argument("--adapter", default="chatcut_mcp")
    p_et.add_argument("--project-id", default="<CHATCUT_PROJECT_ID>")
    p_et.add_argument("--render", action="store_true", help="Run FFmpeg to render final MP4 (direct_mp4 only)")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    dispatch = {
        "health": _cmd_health,
        "init": _cmd_init,
        "llm": _cmd_llm,
        "img-gen": _cmd_img_gen,
        "img-review": _cmd_img_review,
        "img-gate": _cmd_img_gate,
        "video-plan": _cmd_video_plan,
        "video-fetch": _cmd_video_fetch,
        "tts-plan": _cmd_tts_plan,
        "audio-plan": _cmd_audio_plan,
        "audio-render": _cmd_audio_render,
        "build-srt": _cmd_build_srt,
        "expand-shots": _cmd_expand_shots,
        "export-timeline": _cmd_export_timeline,
    }
    return dispatch[args.command](args)


if __name__ == "__main__":
    sys.exit(main())

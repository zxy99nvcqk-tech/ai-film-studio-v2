"""Stdlib unittest suite for ai-film-studio-v2."""

from __future__ import annotations

import base64
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from studio_v2.audio_pipeline import (
    build_audio_plan,
    build_minimax_tts_plan,
    build_spatial_ffmpeg_cmd,
    build_subtitles_srt,
    run_spatial_audio,
)
from studio_v2.config import load_studio_config, redact_secret
from studio_v2.editor_bridge import export_timeline
from studio_v2.local_image import (
    GateError,
    check_builtin_fallback_gate,
    check_image_health,
    generate_asset_attempt,
    record_attempt_review,
    resolve_asset_rel_path,
    select_model_for_attempt,
)
from studio_v2.local_llm import chat, check_llm_health, strip_think_blocks
from studio_v2.project import init_v2_project
from studio_v2.video_router import fetch_minimax_videos, get_video_provider, validate_shots

FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 1200
FAKE_WEBP = b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 1200


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200, content_type: str = "application/json") -> None:
        self._body = body
        self.status = status
        self.headers = {"Content-Type": content_type}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, *_args: object) -> None:
        return None


def _make_cfg(tmp: Path, env_overrides: dict[str, str] | None = None):
    cfg_path = tmp / "studio_v2.json"
    cfg_path.write_text(
        json.dumps(
            {
                "local_llm": {
                    "base_url": "http://127.0.0.1:8000/v1",
                    "default_model": "tenet",
                    "roles": {
                        "copywriting": {"model": "tenet", "temperature": 0.7},
                        "analysis": {"model": "qwen4-35b", "temperature": 0.4},
                        "routing": {"model": "qwen3.8-flash-next", "temperature": 0.2},
                    },
                    "fallback_order": {
                        "copywriting": ["tenet", "qwen4-35b"],
                        "analysis": ["qwen4-35b", "tenet"],
                        "routing": ["qwen3.8-flash-next", "tenet"],
                    },
                },
                "local_image": {
                    "base_url": "http://127.0.0.1:8189/v1",
                    "endpoint": "/images/generations",
                    "fast_model": "z-image-turbo",
                    "hq_model": "qwen-image-2.1-uncensored",
                    "fast_attempts_limit": 4,
                    "max_local_attempts": 10,
                    "builtin_fallback_unlock_after": 10,
                },
            }
        ),
        encoding="utf-8",
    )
    env_path = tmp / ".env"
    env_path.write_text(
        "LOCAL_LLM_API_KEY=dummy-llm-key\n"
        "LOCAL_IMAGE_API_KEY=dummy-img-key\n"
        "MINIMAX_API_KEY=dummy-mm-key\n",
        encoding="utf-8",
    )
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith(("LOCAL_LLM_", "LOCAL_IMAGE_", "MINIMAX_"))}
    if env_overrides:
        clean_env.update(env_overrides)
    with patch.dict(os.environ, clean_env, clear=True):
        return load_studio_config(config_path=cfg_path, env_path=env_path)


class TestConfigAndRedaction(unittest.TestCase):
    def test_precedence_and_secret_masking(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(
                Path(td),
                env_overrides={"LOCAL_LLM_MODEL": "custom-tenet-override"},
            )
            self.assertEqual(cfg.llm.default_model, "custom-tenet-override")
            self.assertEqual(cfg.llm.api_key, "dummy-llm-key")
            self.assertNotIn("dummy-llm-key", repr(cfg.llm))
            self.assertNotIn("dummy-img-key", repr(cfg.image))
            self.assertNotIn("dummy-mm-key", repr(cfg.minimax))
            pub = json.dumps(cfg.public_dict())
            self.assertNotIn("dummy-llm-key", pub)
            self.assertNotIn("dummy-img-key", pub)
            self.assertEqual(redact_secret("err dummy-llm-key here", "dummy-llm-key"), "err *** here")


class TestLocalLLM(unittest.TestCase):
    def test_strip_think_blocks(self) -> None:
        raw = "<think>internal thoughts</think>\n最终台词输出。"
        self.assertEqual(strip_think_blocks(raw), "最终台词输出。")

    def test_role_override_precedence_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td), env_overrides={"LOCAL_LLM_MODEL": "env-tenet"})
            seen_models: list[str] = []

            def fake_urlopen(req, timeout=None):
                payload = json.loads(req.data.decode("utf-8"))
                seen_models.append(payload["model"])
                if payload["model"] == "env-tenet":
                    raise urllib.error.HTTPError(req.full_url, 503, "busy", {}, io.BytesIO(b"busy dummy-llm-key"))
                resp_obj = {"choices": [{"message": {"content": "<think>x</think>成稿内容"}}]}
                return _FakeHTTPResponse(json.dumps(resp_obj).encode("utf-8"))

            with patch("studio_v2.local_llm.urllib.request.urlopen", side_effect=fake_urlopen):
                res = chat("写一段旁白", role="copywriting", cfg=cfg)
            self.assertTrue(res["ok"])
            self.assertEqual(seen_models[:2], ["env-tenet", "tenet"])
            self.assertEqual(res["content"], "成稿内容")
            self.assertNotIn("dummy-llm-key", json.dumps(res))

    def test_llm_health_redacts_error(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            with patch(
                "studio_v2.local_llm.urllib.request.urlopen",
                side_effect=RuntimeError("conn failed with dummy-llm-key"),
            ):
                info = check_llm_health(cfg=cfg)
            self.assertFalse(info["reachable"])
            self.assertNotIn("dummy-llm-key", info["error"])


class TestLocalImageAndGate(unittest.TestCase):
    def test_escalation_and_10_attempt_gate(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            pdir = Path(td) / "proj"
            cfg = _make_cfg(Path(td))

            for idx in range(1, 5):
                self.assertEqual(select_model_for_attempt(idx, cfg=cfg), "z-image-turbo")
            for idx in range(5, 11):
                self.assertEqual(select_model_for_attempt(idx, cfg=cfg), "qwen-image-2.1-uncensored")
            self.assertEqual(select_model_for_attempt(1, force_hq=True, cfg=cfg), "qwen-image-2.1-uncensored")

            seen_payloads: list[dict] = []

            def fake_urlopen(req, timeout=None):
                payload = json.loads(req.data.decode("utf-8"))
                seen_payloads.append(payload)
                if len(seen_payloads) == 1 and "response_format" in payload:
                    raise urllib.error.HTTPError(
                        req.full_url, 422, "Unprocessable", {}, io.BytesIO(b"no response_format")
                    )
                if len(seen_payloads) == 6:
                    return _FakeHTTPResponse(FAKE_WEBP, content_type="image/webp")
                return _FakeHTTPResponse(
                    json.dumps({"data": [{"b64_json": base64.b64encode(FAKE_PNG).decode("ascii")}]}).encode("utf-8")
                )

            with patch("studio_v2.local_image.urllib.request.urlopen", side_effect=fake_urlopen):
                for attempt in range(1, 11):
                    rec = generate_asset_attempt(pdir, "hero_ref", "ancient scholar", cfg=cfg)
                    self.assertEqual(rec["attempt_no"], attempt)
                    expected_model = "z-image-turbo" if attempt <= 4 else "qwen-image-2.1-uncensored"
                    self.assertEqual(rec["model"], expected_model)
                    self.assertTrue(Path(rec["file_path"]).is_file())
                    record_attempt_review(pdir, "hero_ref", attempt, accepted=False, feedback="try again", cfg=cfg)
                    if attempt < 10:
                        with self.assertRaises(GateError):
                            check_builtin_fallback_gate(pdir, "hero_ref", cfg=cfg)

                with self.assertRaises(RuntimeError):
                    generate_asset_attempt(pdir, "hero_ref", "one too many", cfg=cfg)

            gate = check_builtin_fallback_gate(pdir, "hero_ref", cfg=cfg)
            self.assertTrue(gate["unlocked"])
            self.assertEqual(gate["rejected_count"], 10)

            # Verify canonical promotion and asset_manifest.json sync with real .webp suffix
            pdir2 = init_v2_project("manifest_sync_demo", Path(td) / "01_PROJECTS")

            def fake_webp_urlopen(_req, timeout=None):
                return _FakeHTTPResponse(FAKE_WEBP, content_type="image/webp")

            with patch("studio_v2.local_image.urllib.request.urlopen", side_effect=fake_webp_urlopen):
                generate_asset_attempt(pdir2, "scene_s01_ref", "wooden study", cfg=cfg)
            reviewed = record_attempt_review(pdir2, "scene_s01_ref", 1, accepted=True, feedback="ok", cfg=cfg)
            self.assertEqual(reviewed["accepted_attempt"], 1)
            self.assertTrue(Path(reviewed["canonical_path"]).is_file())
            self.assertTrue(str(reviewed["canonical_path"]).endswith(".webp"))

            manifest = json.loads((pdir2 / "asset_manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["scenes"]["scene_s01_ref"]["status"], "locked")
            self.assertEqual(manifest["scenes"]["scene_s01_ref"]["canonical_path"], "07_assets/scene_s01_ref.webp")
            self.assertEqual(resolve_asset_rel_path(pdir2, "scene_s01_ref"), "07_assets/scene_s01_ref.webp")

            # Confirm ChatCutVideoAdapter picks up the real .webp file for push_asset
            cc_plan = get_video_provider("chatcut_mcp").build_plan(pdir2, project_id="proj_webp", cfg=cfg)
            self.assertEqual(cc_plan["missing_ref_assets"], [])
            push_files = cc_plan["step_0_push_assets"]["args"]["filePath"]
            self.assertEqual(len(push_files), 1)
            self.assertTrue(push_files[0].endswith("07_assets/scene_s01_ref.webp"))

    def test_image_health_tolerates_404(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = _make_cfg(Path(td))
            err = urllib.error.HTTPError("http://127.0.0.1:8189/v1/models", 404, "Not Found", {}, io.BytesIO(b""))
            with patch("studio_v2.local_image.urllib.request.urlopen", side_effect=err):
                info = check_image_health(cfg=cfg)
            self.assertTrue(info["reachable"])
            self.assertEqual(info["status_code"], 404)


class TestProjectVideoAudioEditor(unittest.TestCase):
    def test_end_to_end_project_plans_and_exports(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "01_PROJECTS"
            cfg = _make_cfg(Path(td))
            pdir = init_v2_project("xu_qiyan_ep01", root)

            for fname in (
                "project_manifest.json",
                "story_bible.md",
                "visual_bible.md",
                "shot_list.json",
                "asset_manifest.json",
                "continuity_report.md",
            ):
                self.assertTrue((pdir / fname).is_file(), f"Missing {fname}")
            self.assertTrue((pdir / "08_audio" / "cast_voices.json").is_file())
            self.assertTrue((pdir / "08_audio" / "foley_cues.json").is_file())

            # Starter S01 defaults to 5.0s so every ChatCut model minimum is satisfied
            starter_shots = json.loads((pdir / "shot_list.json").read_text(encoding="utf-8"))["shots"]
            self.assertEqual(starter_shots[0]["duration_sec"], 5.0)

            # Validation rejects out-of-range duration
            with self.assertRaises(ValueError):
                validate_shots([{"shot_id": "S99", "prompt": "x", "duration_sec": 9.0, "asset_refs": ["a"]}])

            # Per-model duration bounds check on ChatCut adapter
            with self.assertRaises(ValueError):
                get_video_provider("chatcut_mcp").build_plan(
                    pdir,
                    shots=[{"shot_id": "S01", "prompt": "x", "duration_sec": 3.0, "asset_refs": ["a"]}],
                    model="minimax-h3",
                    cfg=cfg,
                )
            with self.assertRaises(ValueError):
                get_video_provider("chatcut_mcp").build_plan(
                    pdir,
                    shots=[{"shot_id": "S01", "prompt": "x", "duration_sec": 4.0, "asset_refs": ["a"]}],
                    model="minimax-h3-max",
                    cfg=cfg,
                )

            # ChatCut Stage 13 aligned schema
            cc_plan = get_video_provider("chatcut_mcp").build_plan(pdir, project_id="proj_123", cfg=cfg)
            self.assertTrue(cc_plan["require_cost_estimate"])
            self.assertTrue(cc_plan["require_user_confirmation"])
            self.assertIn("step_0_push_assets", cc_plan)
            self.assertEqual(cc_plan["step_0_push_assets"]["tool"], "push_asset")
            self.assertEqual(cc_plan["batch_estimate"]["tool"], "estimate_generation")
            self.assertEqual(cc_plan["batch_estimate"]["args"]["entries"][0]["tool"], "submit_video")

            step0 = cc_plan["steps"][0]
            self.assertEqual(step0["step_1_estimate"]["args"]["tool"], "submit_video")
            self.assertEqual(step0["step_1_estimate"]["args"]["projectId"], "proj_123")
            submit_args = step0["step_3_submit"]["args"]
            self.assertEqual(submit_args["projectId"], "proj_123")
            self.assertEqual(submit_args["durationSeconds"], 5)
            self.assertEqual(submit_args["ratio"], "16:9")
            self.assertEqual(submit_args["resolution"], "768p")
            self.assertEqual(submit_args["refImages"], ["<ASSET_ID:scene_s01_ref>"])
            self.assertEqual(step0["step_4_track_progress"]["tool"], "track_progress")
            self.assertTrue(Path(cc_plan["plan_path"]).is_file())

            # MiniMax H3 dry-run + live base64 encoding (mocked)
            mm_plan = get_video_provider("minimax_h3_api").build_plan(pdir, dry_run=True, cfg=cfg)
            self.assertTrue(mm_plan["dry_run"])
            self.assertFalse(mm_plan["items"][0]["first_frame_exists"])
            self.assertTrue(Path(mm_plan["plan_path"]).is_file())

            ref_png = pdir / "07_assets" / "scene_s01_ref.png"
            ref_png.write_bytes(FAKE_PNG)
            captured_mm_body: list[dict] = []

            def fake_mm_urlopen(req, timeout=None):
                captured_mm_body.append(json.loads(req.data.decode("utf-8")))
                return _FakeHTTPResponse(json.dumps({"task_id": "mm_task_001"}).encode("utf-8"))

            with patch("studio_v2.video_router.urllib.request.urlopen", side_effect=fake_mm_urlopen):
                mm_live = get_video_provider("minimax_h3_api").build_plan(pdir, dry_run=False, cfg=cfg)
            self.assertFalse(mm_live["dry_run"])
            self.assertTrue(captured_mm_body[0]["first_frame_image"].startswith("data:image/png;base64,"))

            # Manual batch export shows readiness
            mb_plan = get_video_provider("manual_batch_export").build_plan(pdir, cfg=cfg)
            self.assertTrue(mb_plan["shots"][0]["reference_status"][0]["ready"])
            self.assertTrue(Path(mb_plan["markdown_path"]).is_file())
            self.assertTrue(Path(mb_plan["json_path"]).is_file())

            # Audio spatial commands, aligned ChatCut Seed Audio 1.5 plan, SRT & runner
            cmd = build_spatial_ffmpeg_cmd("in.wav", "out.wav", preset="cave_echo", cfg=cfg)
            self.assertIn("pcm_s16le", cmd)
            self.assertIn("44100", cmd)
            self.assertNotIn("atempo", " ".join(cmd))
            with self.assertRaises(ValueError):
                build_spatial_ffmpeg_cmd("in.wav", "out.wav", preset="unknown_room", cfg=cfg)

            srt_res = build_subtitles_srt(pdir, use_llm=False, cfg=cfg)
            self.assertTrue(srt_res["ok"])
            self.assertEqual(srt_res["line_count"], 1)
            srt_text = Path(srt_res["srt_path"]).read_text(encoding="utf-8")
            self.assertIn("00:00:00,000 --> 00:00:05,000", srt_text)
            self.assertIn("夜风起时", srt_text)

            ap = build_audio_plan(pdir, project_id="proj_123", cfg=cfg)
            self.assertEqual(ap["dialogue_count"], 1)
            self.assertEqual(ap["foley_count"], 1)
            out_names = [Path(c["output_wav"]).name for c in ap["spatial_ffmpeg_commands"]]
            self.assertIn("S01.wav", out_names)
            self.assertIn("foley_001_indoor_wooden.wav", out_names)
            unify = ap["chatcut_audio_unification"]
            self.assertEqual(unify["step_1_isolate_voice"]["args"]["trackId"], "A1")
            self.assertEqual(unify["step_2_smooth_audio"]["args"]["trackIds"], ["A1", "A2"])
            self.assertEqual(unify["step_3_seed_audio_1_5_foley"]["tool"], "submit_voice")
            self.assertEqual(unify["step_3_seed_audio_1_5_foley"]["args"]["provider"], "seed-audio")
            self.assertEqual(unify["step_3_seed_audio_1_5_foley"]["args"]["modelId"], "seed-audio-1.5")

            # run_spatial_audio skips missing raw WAVs cleanly, runs mocked FFmpeg on existing ones
            skip_res = run_spatial_audio(pdir, cfg=cfg)
            self.assertEqual(len(skip_res["rendered"]), 0)
            self.assertEqual(len(skip_res["skipped_missing"]), 2)

            (pdir / "08_audio" / "raw_lines" / "S01.wav").write_bytes(b"RIFFfake")
            with patch("studio_v2.audio_pipeline.subprocess.run") as mock_run:
                run_res = run_spatial_audio(pdir, cfg=cfg)
            self.assertEqual(mock_run.call_count, 1)
            self.assertEqual(len(run_res["rendered"]), 1)
            self.assertEqual(len(run_res["skipped_missing"]), 1)

            # Stage 15 ChatCut editor plan matches real tool schemas
            cc_edit = export_timeline(pdir, adapter="chatcut_mcp", project_id="proj_123", cfg=cfg)
            tools_in_order = [call["tool"] for call in cc_edit["ordered_mcp_calls"]]
            self.assertEqual(
                tools_in_order,
                [
                    "push_asset",
                    "manage_timelines",
                    "edit_track",
                    "edit_item",
                    "isolate_voice",
                    "smooth_audio",
                    "edit_captions",
                    "export",
                ],
            )
            by_tool = {c["tool"]: c["args"] for c in cc_edit["ordered_mcp_calls"]}
            self.assertEqual(by_tool["manage_timelines"]["action"], "create")
            self.assertEqual(by_tool["edit_track"]["action"], "create")
            self.assertGreaterEqual(len(by_tool["edit_item"]["adds"]), 2)
            self.assertEqual(by_tool["isolate_voice"]["trackId"], "A1")
            self.assertEqual(by_tool["smooth_audio"]["trackIds"], ["A1", "A2"])
            self.assertEqual(by_tool["edit_captions"]["action"], "import_subtitles")
            self.assertTrue(by_tool["edit_captions"]["subtitleContent"].startswith("@"))
            self.assertEqual(by_tool["export"]["format"], "video")
            self.assertEqual(by_tool["export"]["codec"], "h264")
            self.assertEqual(cc_edit["optional_jianying_draft_export"]["args"]["format"], "jianying")

            # FCPXML regression test: works with RELATIVE project_dir and includes audio lanes
            old_cwd = Path.cwd()
            try:
                os.chdir(td)
                fcpxml_res = export_timeline(Path("01_PROJECTS/xu_qiyan_ep01"), adapter="fcpxml", cfg=cfg)
            finally:
                os.chdir(old_cwd)
            xml_text = Path(fcpxml_res["output_path"]).read_text(encoding="utf-8")
            tree = ET.fromstring(xml_text)
            self.assertEqual(tree.tag, "fcpxml")
            self.assertEqual(tree.attrib.get("version"), "1.10")
            audio_clips = tree.findall(".//spine/asset-clip/asset-clip[@lane='-1']")
            self.assertEqual(len(audio_clips), 1)

            # Vertical 9:16 canvas test
            vdir = init_v2_project("vertical_drama", root)
            v_shots = json.loads((vdir / "shot_list.json").read_text(encoding="utf-8"))
            v_shots["shots"][0]["ratio"] = "9:16"
            (vdir / "shot_list.json").write_text(json.dumps(v_shots, ensure_ascii=False), encoding="utf-8")
            v_fcpxml = export_timeline(vdir, adapter="fcpxml", cfg=cfg)
            self.assertEqual(v_fcpxml["canvas"]["width"], 1080)
            self.assertEqual(v_fcpxml["canvas"]["height"], 1920)

            jy_res = export_timeline(vdir, adapter="jianying_manifest", cfg=cfg)
            self.assertEqual(jy_res["canvas"]["width"], 1080)
            self.assertEqual(jy_res["canvas"]["height"], 1920)
            roles = [t["role"] for t in jy_res["tracks"]]
            self.assertEqual(roles, ["V1_video", "A1_dialogue", "A2_foley", "subtitles"])
            self.assertTrue(Path(jy_res["output_path"]).is_file())


class TestMiniMaxCloudAndDirectMp4(unittest.TestCase):
    def test_minimax_video_poll_download_resume_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "01_PROJECTS"
            cfg = _make_cfg(Path(td))
            pdir = init_v2_project("mm_cloud_demo", root)
            (pdir / "07_assets" / "scene_s01_ref.png").write_bytes(FAKE_PNG)

            # Dry-run exposes cost_gate_summary without calling network
            dry = get_video_provider("minimax_h3_api").build_plan(pdir, dry_run=True, cfg=cfg)
            self.assertEqual(dry["cost_gate_summary"]["shot_count"], 1)
            self.assertEqual(dry["cost_gate_summary"]["total_duration_sec"], 5.0)
            self.assertEqual(dry["cost_gate_summary"]["ready_first_frames"], 1)
            self.assertTrue(dry["cost_gate_summary"]["require_user_confirmation"])

            call_seq: list[str] = []
            fake_mp4 = b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 128

            def fake_urlopen(req, timeout=None):
                url = req.full_url
                call_seq.append(url)
                if url.endswith("/video_generation"):
                    return _FakeHTTPResponse(
                        json.dumps({"task_id": "t_001", "base_resp": {"status_code": 0, "status_msg": "success"}}).encode("utf-8")
                    )
                if "/query/video_generation" in url:
                    return _FakeHTTPResponse(
                        json.dumps({"status": "Success", "file_id": "f_999", "base_resp": {"status_code": 0}}).encode("utf-8")
                    )
                if "/files/retrieve" in url:
                    return _FakeHTTPResponse(
                        json.dumps({"file": {"download_url": "https://cdn.example.com/clip.mp4"}, "base_resp": {"status_code": 0}}).encode("utf-8")
                    )
                if url == "https://cdn.example.com/clip.mp4":
                    return _FakeHTTPResponse(fake_mp4, content_type="video/mp4")
                raise AssertionError(f"Unexpected URL: {url}")

            with patch("studio_v2.video_router.urllib.request.urlopen", side_effect=fake_urlopen):
                live = get_video_provider("minimax_h3_api").build_plan(
                    pdir,
                    dry_run=False,
                    wait=True,
                    poll_interval_sec=0.0,
                    timeout_sec=5.0,
                    cfg=cfg,
                )
            dl_path = Path(live["items"][0]["downloaded_path"])
            self.assertTrue(dl_path.is_file())
            self.assertEqual(dl_path.read_bytes(), fake_mp4)
            self.assertTrue(any("/files/retrieve" in u for u in call_seq))

            # fetch_minimax_videos skips existing file cleanly
            resumed = fetch_minimax_videos(pdir, force=False, cfg=cfg)
            self.assertEqual(resumed["downloaded_count"], 0)
            self.assertEqual(resumed["skipped_existing"], 1)
            self.assertTrue(Path(resumed["output_path"]).is_file())

            # Error redacts MINIMAX_API_KEY
            def fake_err(req, timeout=None):
                raise RuntimeError("boom with dummy-mm-key")

            with patch("studio_v2.video_router.urllib.request.urlopen", side_effect=fake_err):
                with self.assertRaises(RuntimeError) as ctx:
                    get_video_provider("minimax_h3_api").query_task("t_err", cfg)
            self.assertNotIn("dummy-mm-key", str(ctx.exception))

    def test_minimax_tts_dry_run_live_hex_wav_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "01_PROJECTS"
            cfg = _make_cfg(Path(td))
            pdir = init_v2_project("mm_tts_demo", root)

            dry = build_minimax_tts_plan(pdir, dry_run=True, cfg=cfg)
            self.assertTrue(dry["dry_run"])
            self.assertEqual(dry["cost_gate_summary"]["dialogue_count"], 1)
            self.assertGreater(dry["cost_gate_summary"]["total_chars"], 0)
            self.assertEqual(dry["items"][0]["payload"]["voice_setting"]["voice_id"], "male-qn-qingse")
            self.assertTrue(Path(dry["plan_path"]).is_file())

            fake_wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32

            def fake_tts_urlopen(req, timeout=None):
                body = json.loads(req.data.decode("utf-8"))
                self.assertEqual(body["audio_setting"]["format"], "wav")
                resp = {
                    "data": {"audio": fake_wav.hex()},
                    "base_resp": {"status_code": 0, "status_msg": "success"},
                }
                return _FakeHTTPResponse(json.dumps(resp).encode("utf-8"))

            with patch("studio_v2.audio_pipeline.urllib.request.urlopen", side_effect=fake_tts_urlopen):
                live = build_minimax_tts_plan(pdir, dry_run=False, cfg=cfg)
            out_wav = Path(live["items"][0]["response"]["output_wav"])
            self.assertTrue(out_wav.is_file())
            self.assertEqual(out_wav.read_bytes(), fake_wav)

            def fake_tts_err(req, timeout=None):
                raise RuntimeError("tts failed dummy-mm-key")

            with patch("studio_v2.audio_pipeline.urllib.request.urlopen", side_effect=fake_tts_err):
                with self.assertRaises(RuntimeError) as ctx:
                    build_minimax_tts_plan(pdir, dry_run=False, cfg=cfg)
            self.assertNotIn("dummy-mm-key", str(ctx.exception))

    def test_direct_mp4_plan_missing_error_and_real_ffmpeg_render(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / "01_PROJECTS"
            cfg = _make_cfg(Path(td))
            pdir = init_v2_project("direct_mp4_demo", root)

            shots_data = {
                "shots": [
                    {
                        "shot_id": "S01",
                        "duration_sec": 1.0,
                        "ratio": "16:9",
                        "prompt": "test shot 1",
                        "asset_refs": ["scene_s01_ref"],
                        "dialogue": "第一句测试台词",
                    },
                    {
                        "shot_id": "S02",
                        "duration_sec": 1.0,
                        "ratio": "16:9",
                        "prompt": "test shot 2",
                        "asset_refs": ["scene_s01_ref"],
                        "dialogue": "第二句测试台词",
                    },
                ]
            }
            (pdir / "shot_list.json").write_text(json.dumps(shots_data, ensure_ascii=False, indent=2), encoding="utf-8")

            plan = export_timeline(pdir, adapter="direct_mp4", render=False, cfg=cfg)
            self.assertFalse(plan["rendered"])
            self.assertEqual(len(plan["media_readiness"]["video_missing"]), 2)
            self.assertTrue(Path(plan["output_path"]).is_file())

            with self.assertRaises(FileNotFoundError):
                export_timeline(pdir, adapter="direct_mp4", render=True, cfg=cfg)

            ffmpeg_bin = shutil.which("ffmpeg")
            if not ffmpeg_bin:
                self.skipTest("ffmpeg not installed on host")

            vid_dir = pdir / "07_assets" / "video"
            vid_dir.mkdir(parents=True, exist_ok=True)
            for sid, color in (("S01", "navy"), ("S02", "maroon")):
                subprocess.run(
                    [
                        ffmpeg_bin, "-y",
                        "-f", "lavfi", "-i", f"color=c={color}:s=320x180:d=1:r=24",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p",
                        str(vid_dir / f"{sid}.mp4"),
                    ],
                    capture_output=True,
                    check=True,
                )

            raw_dir = pdir / "08_audio" / "raw_lines"
            raw_dir.mkdir(parents=True, exist_ok=True)
            subprocess.run(
                [
                    ffmpeg_bin, "-y",
                    "-f", "lavfi", "-i", "sine=frequency=440:duration=0.8",
                    "-ar", "44100", "-ac", "1", "-c:a", "pcm_s16le",
                    str(raw_dir / "S01.wav"),
                ],
                capture_output=True,
                check=True,
            )
            build_subtitles_srt(pdir, use_llm=False, cfg=cfg)

            rendered = export_timeline(
                pdir,
                adapter="direct_mp4",
                render=True,
                ffmpeg_bin=ffmpeg_bin,
                cfg=cfg,
            )
            self.assertTrue(rendered["rendered"])
            mp4_path = Path(rendered["output_mp4_path"])
            self.assertTrue(mp4_path.is_file())
            self.assertGreater(mp4_path.stat().st_size, 0)


if __name__ == "__main__":
    unittest.main()

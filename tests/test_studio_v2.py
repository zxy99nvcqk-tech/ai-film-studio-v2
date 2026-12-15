"""Stdlib unittest suite for ai-film-studio-v2."""

from __future__ import annotations

import base64
import io
import json
import os
import tempfile
import unittest
import urllib.error
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest.mock import patch

from studio_v2.audio_pipeline import build_audio_plan, build_spatial_ffmpeg_cmd
from studio_v2.config import load_studio_config, redact_secret
from studio_v2.editor_bridge import export_timeline
from studio_v2.local_image import (
    GateError,
    check_builtin_fallback_gate,
    check_image_health,
    generate_asset_attempt,
    record_attempt_review,
    select_model_for_attempt,
)
from studio_v2.local_llm import chat, check_llm_health, strip_think_blocks
from studio_v2.project import init_v2_project
from studio_v2.video_router import get_video_provider, validate_shots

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

            # Also verify canonical promotion on acceptance
            pdir2 = Path(td) / "proj2"
            with patch("studio_v2.local_image.urllib.request.urlopen", side_effect=fake_urlopen):
                generate_asset_attempt(pdir2, "prop_fan", "jade folding fan", cfg=cfg)
            reviewed = record_attempt_review(pdir2, "prop_fan", 1, accepted=True, feedback="ok", cfg=cfg)
            self.assertEqual(reviewed["accepted_attempt"], 1)
            self.assertTrue(Path(reviewed["canonical_path"]).is_file())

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

            # Validation rejects out-of-range duration
            with self.assertRaises(ValueError):
                validate_shots([{"shot_id": "S99", "prompt": "x", "duration_sec": 9.0, "asset_refs": ["a"]}])

            # All 3 video providers
            cc_plan = get_video_provider("chatcut_mcp").build_plan(pdir, project_id="proj_123", cfg=cfg)
            self.assertTrue(cc_plan["require_cost_estimate"])
            self.assertTrue(cc_plan["require_user_confirmation"])
            self.assertEqual(cc_plan["steps"][0]["step_3_submit"]["args"]["projectId"], "proj_123")
            self.assertTrue(Path(cc_plan["plan_path"]).is_file())

            mm_plan = get_video_provider("minimax_h3_api").build_plan(pdir, dry_run=True, cfg=cfg)
            self.assertTrue(mm_plan["dry_run"])
            self.assertTrue(Path(mm_plan["plan_path"]).is_file())

            mb_plan = get_video_provider("manual_batch_export").build_plan(pdir, cfg=cfg)
            self.assertTrue(Path(mb_plan["markdown_path"]).is_file())
            self.assertTrue(Path(mb_plan["json_path"]).is_file())

            # Audio spatial commands & plan
            cmd = build_spatial_ffmpeg_cmd("in.wav", "out.wav", preset="cave_echo", cfg=cfg)
            self.assertIn("pcm_s16le", cmd)
            self.assertIn("44100", cmd)
            self.assertNotIn("atempo", " ".join(cmd))
            with self.assertRaises(ValueError):
                build_spatial_ffmpeg_cmd("in.wav", "out.wav", preset="unknown_room", cfg=cfg)

            ap = build_audio_plan(pdir, cfg=cfg)
            self.assertEqual(ap["foley_count"], 1)
            self.assertTrue(Path(ap["plan_path"]).is_file())

            # All 3 editor adapters
            cc_edit = export_timeline(pdir, adapter="chatcut_mcp", project_id="proj_123", cfg=cfg)
            self.assertTrue(Path(cc_edit["output_path"]).is_file())

            fcpxml_res = export_timeline(pdir, adapter="fcpxml", cfg=cfg)
            xml_text = Path(fcpxml_res["output_path"]).read_text(encoding="utf-8")
            tree = ET.fromstring(xml_text)
            self.assertEqual(tree.tag, "fcpxml")
            self.assertEqual(tree.attrib.get("version"), "1.10")

            jy_res = export_timeline(pdir, adapter="jianying_manifest", cfg=cfg)
            self.assertTrue(Path(jy_res["output_path"]).is_file())


if __name__ == "__main__":
    unittest.main()

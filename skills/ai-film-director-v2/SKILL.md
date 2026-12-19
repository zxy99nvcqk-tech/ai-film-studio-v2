---
name: ai-film-director-v2
description: AI 短剧生产力系统 V2（路线 A 2.0 导演协议）：云端导演决策 + 本地 8000 文案/8189 生图打工层 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 多角色空间声场混音 + 开放剪辑桥。原版 V1（ai-film-studio）保持零改动作为回退。
---

# `ai-film-director-v2` · 路线 A 2.0 动态短剧导演协议

本技能在不改动原版 V1（`/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio`）的前提下，将路线 A 升级为 **「云端导演统筹 + 本地高性价比执行 + 门禁化视频/声场/剪辑桥」**。

## 0. 执行通道优先级（零沙箱拦截）
在 Antigravity 对话中优先直接调用插件 MCP 工具（直连 `127.0.0.1:8000/8189`，避免终端沙箱拦截）：
- `v2_health`：探测 `8000` / `8189` / `ffmpeg` / `ffprobe`（只读、零推理）
- `v2_init_project`：在 `01_PROJECTS/<slug>` 初始化项目
- `v2_local_llm`：按角色路由调用本地 `8000` 文案模型
- `v2_img_gen` / `v2_img_review` / `v2_img_gate`：本地 `8189` 抽卡、验收回写 `asset_manifest.json`、十次熔断门禁校验
- `v2_stage_action`：零费用执行阶段 13–15（`video-plan` / `audio-plan` / `tts-plan` / `audio-render` / `build-srt` / `export-timeline` / `render-mp4`），严禁传 `--live`

终端 CLI 作为等价备选：`python3 -B -m studio_v2.cli <subcommand>`。

## 1. 云端 vs 本地分工边界
- **云端导演负责（高判断力）**：剧本冲突与节奏拆解、14 位大师美学基调、`story_bible.md` / `visual_bible.md` / `shot_list.json` / `asset_manifest.json`（角色四视图 + 道具物理锁）、关键帧验收与最终成片品控。
- **本地打工层负责（零边际成本）**：
  - 本地文案 LLM（`http://127.0.0.1:8000/v1`）：`copywriting -> tenet`（去 AI 味）、`analysis -> qwen4-35b`、`routing -> qwen3.8-flash-next`；自动剥离 `<think>` 思考块，支持 `expand-shots` 与 `build-srt --use-llm`。
  - 本地生图引擎（`http://127.0.0.1:8189/v1`）：第 1–4 次用 `z-image-turbo`，第 5–10 次自动升档 `qwen-image-2.1-uncensored`。

## 2. 铁律：十次本地抽卡熔断门禁
- 每项视觉资产最多允许 **10 次本地抽卡**，每次落盘 `07_assets/attempts/<asset_id>.json`。
- 只有在本地 **累计被人工/导演驳回满 10 次**（`rejected_count >= 10`）后，`img-gate` / `v2_img_gate` 才会解锁内置/云端生图回退；未满 10 次强行绕过将直接抛出 `GateError`（或返回 `unlocked: false`）。
- 验收通过的抽卡自动晋升复制到 `07_assets/<asset_id>.<ext>`（保留真实后缀 `.png/.webp/.jpg`），并**同步回写 `asset_manifest.json` 为 `locked`**，供阶段 13–15 自动解析。

## 3. 阶段 13：可插拔动态视频路由与花钱闸门
1. `shot_list.json` 严格校验：`3.0–6.0s` 时长、必填非空 `prompt` 与已锁定 `asset_refs`；且校验目标 ChatCut 模型时长下限（`minimax-h3 >= 4s`、`minimax-h3-max >= 5s`、`seedance-2-5 >= 4s`、`kling-4 >= 3s`）。默认镜头时长 `5.0s`。
2. **默认主通道 `chatcut_mcp`**（`minimax-h3` / `minimax-h3-max` / `seedance-2-5` / `kling-4`）：
   - `step_0_push_assets`：先用 `push_asset` 上传本地已锁定参考图获取真实 `assetId`；
   - `batch_estimate` / `step_1_estimate`：用 `estimate_generation(projectId, tool="submit_video", input=...)` 报出准确预估积分；
   - `step_2_user_confirmation_gate`：触发 **人工确认闸门** 获批后，再调用 `submit_video(durationSeconds, ratio, resolution, refImages/firstFrame)` + `track_progress`。
3. **直连并行管线 `minimax_h3_api`**：默认 `--dry-run` 校验载荷并输出 `cost_gate_summary`（镜头数、总时长、首帧就绪数）；经用户明确确认且 `.env` 已配置 `MINIMAX_API_KEY` 后，显式加 `--live` 提交（加 `--wait` 自动轮询 `/query/video_generation` 与 `/files/retrieve` 并原子下载到 `07_assets/video/<shot_id>.mp4`），也可事后运行 `video-fetch` 续下已提交任务。
4. **外发清单 `manual_batch_export`**：导出 `stage13_video_batch.md/.json`（含素材就绪状态），供 Seedance / Kling / Veo 网页端批量投喂。

## 4. 阶段 14：多角色配音、空间声场、SRT 与拟音
- 用 `08_audio/cast_voices.json` 绑定每个角色的独立音色、语速与情绪（默认 `chatcut_seed_audio`，兼容 `local_voicestudio` 与可选 `minimax_voice_id`）。
- 用 `audio-plan` 生成对齐现役 ChatCut schema 的 `08_audio/chatcut_audio_unification_plan.json`：
  - 对白配音与拟音统一走 `submit_voice(provider="seed-audio", modelId="seed-audio-1.5")`（`submit_sound` 仅作纯英文单音效备选）；
  - `isolate_voice(trackId="A1", action="apply")` 与 `smooth_audio(trackIds=["A1", "A2"])`。
- **可选并行配音 `tts-plan`（MiniMax `t2a_v2`）**：默认 `--dry-run` 输出 `08_audio/minimax_tts_plan.json` 与 `cost_gate_summary`（对话条数、总字数）；经用户确认后显式加 `--live` 调用，自动将 hex WAV 解码落盘至 `08_audio/raw_lines/<shot_id>.wav`，直接衔接下方 `audio-render`。
- **空间混音与命名统一**：在 **44.1kHz 双声道无损 PCM WAV** 域内施加空间预设（严禁 `atempo`），对白输出 `08_audio/spatial_wav/<shot_id>.wav`、Foley 输出 `08_audio/spatial_wav/<cue_id>_<preset>.wav`；运行 `audio-render` 可直接执行 FFmpeg 批量渲染。
- 运行 `build-srt`（可选 `--use-llm`）生成 `08_audio/subtitles.srt`。

## 5. 阶段 15：开放剪辑桥（ChatCut 优先 + 跨软件互导 + 直出 MP4）
- `chatcut_mcp`：生成 `09_edit/chatcut_assembly_plan.json`，严格按 `push_asset` -> `manage_timelines(action="create")` -> `edit_track(action="create")` -> `edit_item(adds=...)` -> `isolate_voice` -> `smooth_audio` -> `manage_markers(action="batch_create")` -> `edit_captions(action="import_subtitles")` -> `export(format="video", codec="h264")` 执行，并附 `export(format="jianying")` 原生剪映草稿命令。
- `fcpxml`：自动将路径 `.resolve()` 转绝对 `file://` URI，按镜头比例自适应画布（`16:9`/`9:16`/`1:1`/`3:4`/`21:9`），导出含 V1 画面 + A1 对白 (`lane="-1"`) + A2 Foley (`lane="-2"`) 的 `FCPXML 1.10`（`09_edit/timeline.fcpxml`）。
- `jianying_manifest`：导出含 V1/A1/A2/字幕的轻量化清单（`09_edit/jianying_pack.json`）；如需剪映直接打开的原生草稿，优先在 ChatCut 执行 `export(format="jianying")`。
- `direct_mp4`（第 3 条并行成片管线 · 可自由选择）：与上述 ChatCut / FCPXML / 剪映管线并列共存。先检查 `07_assets/video/*.mp4`、`08_audio/spatial_wav/`（无空间混音时自动回退 `raw_lines/`）与 `08_audio/subtitles.srt` 就绪度并写入 `09_edit/direct_mp4_assembly_plan.json`；传 `--render` 或调用 `render-mp4` 时，零 API 费用直接用本地 FFmpeg 合成 `11_output/<slug>_final.mp4`（H.264 + AAC + 软字幕）。

## 6. 回退 V1 说明
若需退回纯静态分镜或 V1 流程，直接切回原目录 `/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio` 及其 `ai-film-director` Skill 即可，本系统对其零侵入。

---
name: ai-film-director-v2
description: AI 短剧生产力系统 V2（路线 A 2.0 导演协议）：云端导演决策 + 本地 8000 文案/8189 生图打工层 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 多角色空间声场混音 + 开放剪辑桥。原版 V1（ai-film-studio）保持零改动作为回退。
---

# `ai-film-director-v2` · 路线 A 2.0 动态短剧导演协议

本技能在不改动原版 V1（`/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio`）的前提下，将路线 A 升级为 **「云端导演统筹 + 本地高性价比执行 + 门禁化视频/声场/剪辑桥」**。

## 1. 云端 vs 本地分工边界
- **云端导演负责（高判断力）**：剧本冲突与节奏拆解、14 位大师美学基调、`story_bible.md` / `visual_bible.md` / `shot_list.json` / `asset_manifest.json`（角色四视图 + 道具物理锁）、关键帧验收与最终成片品控。
- **本地打工层负责（零边际成本）**：
  - 本地文案 LLM（`http://127.0.0.1:8000/v1`）：`copywriting -> tenet`（去 AI 味）、`analysis -> qwen4-35b`、`routing -> qwen3.8-flash-next`；自动剥离 `<think>` 思考块，用于分镜扩写与 SRT 字幕格式化。
  - 本地生图引擎（`http://127.0.0.1:8189/v1`）：第 1–4 次用 `z-image-turbo`，第 5–10 次自动升档 `qwen-image-2.1-uncensored`。

## 2. 铁律：十次本地抽卡熔断门禁
- 每项视觉资产最多允许 **10 次本地抽卡**，每次落盘 `07_assets/attempts/<asset_id>.json`。
- 只有在本地 **累计被人工/导演驳回满 10 次**（`rejected_count >= 10`）后，`img-gate` 才会解锁内置/云端生图回退；未满 10 次强行绕过将直接抛出 `GateError`。
- 验收通过的抽卡自动晋升复制到 `07_assets/<asset_id>.<ext>` 作为后续动态视频参考锚点。

## 3. 阶段 13：可插拔动态视频路由与花钱闸门
1. `shot_list.json` 严格校验：`3.0–6.0s` 时长、必填非空 `prompt` 与已锁定 `asset_refs`。
2. **默认主通道 `chatcut_mcp`**（`minimax-h3` / `minimax-h3-max` / `seedance-2-5` / `kling-4`）：
   - 必须先执行 `estimate_generation` 生成积分/费用预估；
   - 触发 **人工确认闸门**（`require_user_confirmation: true`）获批后，才可带着显式 `projectId` 调用 `submit_video`。
3. **直连备选 `minimax_h3_api`**：默认 `--dry-run` 校验载荷；仅在 `.env` 配置 `MINIMAX_API_KEY` 且显式加 `--live` 时发起联网请求。
4. **外发清单 `manual_batch_export`**：导出 `stage13_video_batch.md/.json`，供 Seedance / Kling / Veo 网页端批量投喂。

## 4. 阶段 14：多角色配音、空间声场与拟音
- 用 `08_audio/cast_voices.json` 绑定每个角色的独立音色、语速与情绪。
- 用 `build_spatial_ffmpeg_cmd` 在 **44.1kHz 双声道无损 PCM WAV** 域内施加空间预设（`indoor_wooden` / `cave_echo` / `open_field` / `courtyard_night` / `studio_clean`），严禁使用 `atempo` 导致音色畸变。
- 生成 `08_audio/chatcut_audio_unification_plan.json` 串联 `isolate_voice`、`smooth_audio` 与 `Seed Audio 1.5`（`includeSfx: true, includeBgm: false`）。

## 5. 阶段 15：开放剪辑桥（ChatCut 优先 + 跨软件互导）
- `chatcut_mcp`：生成含 `projectId`、V1 画面 / A1 对白 / A2 Foley / A3 配乐四轨、J-cut 标记与 `export` 的 `09_edit/chatcut_assembly_plan.json`。
- `fcpxml`：导出标准 `FCPXML 1.10`（`09_edit/timeline.fcpxml`），可直接导入 Final Cut Pro / DaVinci Resolve。
- `jianying_manifest`：导出剪映/CapCut 轨道与素材清单（`09_edit/jianying_pack.json`）。

## 6. 回退 V1 说明
若需退回纯静态分镜或 V1 流程，直接切回原目录 `/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio` 及其 `ai-film-director` Skill 即可，本系统对其零侵入。

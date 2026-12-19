---
name: ai-film-v2
description: AI 短剧生产力系统 V2（路线 A 2.0 快捷入口）：云端导演 + 本地 8000 文案 / 8189 生图 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 多角色空间声场 + 开放剪辑桥与左侧栏面板。当用户输入「/ai-film-v2」「打开 AI 短剧 V2」「测一个动态短剧样片」「V2 短剧」时激活。
---

# `/ai-film-v2` · AI 短剧生产力系统 V2（路线 A 2.0）

本 Skill 为 [ai-film-studio-v2](file:///Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2) 提供 Antigravity 一键入口与左侧栏面板联动。

- **完整协议**：严格读取并执行 `/Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2/skills/ai-film-director-v2/SKILL.md`
- **推荐 MCP 工具（绕开终端沙箱拦截，直连本地 8000/8189）**：
  - `open_ai_film_v2()`：打开左侧栏/辅屏可视化控制面板
  - `v2_health()`：探活 `8000` / `8189` / `ffmpeg` / `ffprobe`
  - `v2_init_project({ slug })`：创建 `01_PROJECTS/<slug>`
  - `v2_local_llm({ role, prompt })`：本地 `8000` 文案推理
  - `v2_img_gen` / `v2_img_review` / `v2_img_gate`：本地 `8189` 抽卡、验收与十次门禁
  - `v2_stage_action({ slug, action, option, model, project_id })`：零费用执行 `video-plan` / `audio-plan` / `tts-plan` / `audio-render` / `build-srt` / `export-timeline`（含 `direct_mp4`）/ `render-mp4`（纯本地 FFmpeg 合成 MP4）
- **CLI 备选**：`/Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2` 下 `python3 -B -m studio_v2.cli <subcommand>`

## 核心纪律
1. **十次本地抽卡熔断门禁**：先用本地 `8189`（1–4 次 `z-image-turbo`，5–10 次 `qwen-image-2.1-uncensored`）生图与验收；`v2_img_gate` / `img-gate` 未达 10 次驳回前严禁启用内置/云端生图回退。验收通过自动同步回写 `asset_manifest.json` 真实后缀。
2. **花钱闸门**：动态视频与云端配音均受闸门保护——默认 `chatcut_mcp` 先 `push_asset` -> `estimate_generation` 报出预估积分，可选并行管线 `minimax_h3_api` / `tts-plan` 先 dry-run 报出 `cost_gate_summary`，**经用户明确确认后再执行 `submit_video` 或 CLI `--live`**；MCP 工具与面板绝不私自触发 `--live` 付费请求。
3. **自由切换双成片路径**：保留 ChatCut / FCPXML / 剪映清单工作流；同时可随时切换「MiniMax 云端 API（`--live --wait` / `video-fetch` / `tts-plan --live`）+ 本地 `direct_mp4 --render` 直出 MP4」。
4. **V1 零改动回退**：随时可通过 `/ai-film-v1` 或原目录切回 V1。

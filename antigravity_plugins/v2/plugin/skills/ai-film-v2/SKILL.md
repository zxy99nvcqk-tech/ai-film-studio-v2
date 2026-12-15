---
name: ai-film-v2
description: AI 短剧生产力系统 V2（路线 A 2.0 快捷入口）：云端导演 + 本地 8000 文案 / 8189 生图 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 多角色空间声场 + 开放剪辑桥与左侧栏面板。当用户输入「/ai-film-v2」「打开 AI 短剧 V2」「测一个动态短剧样片」「V2 短剧」时激活。
---

# `/ai-film-v2` · AI 短剧生产力系统 V2（路线 A 2.0）

本 Skill 为 [ai-film-studio-v2](file:///Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2) 提供 Antigravity 一键入口与左侧栏面板联动。

- **完整协议**：严格读取并执行 `/Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2/skills/ai-film-director-v2/SKILL.md`
- **工作目录**：`/Users/qingfeng/Projects/cloud-ok/_工具制作/ai-film-studio-v2`（CLI：`python3 -B -m studio_v2.cli <subcommand>`）
- **可视化面板**：随时调用 MCP 工具 `open_ai_film_v2()`（或从左侧栏/辅屏 `+` 菜单打开「AI 短剧 V2」）查看 `8000/8189/FFmpeg` 探活、管理 `01_PROJECTS/` 项目、审阅十次抽卡台账并一键生成阶段 13–15 零费用计划。

## 核心纪律
1. **十次本地抽卡熔断门禁**：先用本地 `8189`（1–4 次 `z-image-turbo`，5–10 次 `qwen-image-2.1-uncensored`）生图与验收；`img-gate` 未达 10 次驳回前严禁启用内置/云端生图回退。
2. **花钱闸门**：动态视频阶段默认先跑 `chatcut_mcp` 计划并通过 ChatCut `estimate_generation` 报出预估积分，**经用户明确确认后再调用 `submit_video`**；绝不私自触发 `--live` 付费请求。
3. **V1 零改动回退**：随时可通过 `/ai-film-v1` 或原目录切回 V1。

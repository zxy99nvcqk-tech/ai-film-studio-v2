# AI Film Studio V2

面向动态 AI 短剧（路线 A 2.0）的纯 Python 标准库生产力系统，零第三方依赖（Python 3.9+），实现「云端导演 + 本地 8000 文案 / 8189 生图 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 空间声场混音 + 开放剪辑桥」。

> 原版 V1（`/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio`）保持零改动，随时可作回退基线。

## 目录结构

- `config/studio_v2.json`：非敏感模型路由、十次生图阈值、视频路由、空间声场预设与剪辑适配器配置
- `.env` / `.env.example`：本地服务地址与密钥隔离（`.env` 已加入 `.gitignore` 并设为 `0600`）
- `studio_v2/`：核心纯标准库运行时（`config`, `local_llm`, `local_image`, `video_router`, `audio_pipeline`, `editor_bridge`, `project`, `cli`）
- `antigravity_plugins/v2/`：Antigravity 左侧栏面板与 MCP Server（内置 `v2_health` / `v2_init_project` / `v2_local_llm` / `v2_img_gen` / `v2_img_review` / `v2_img_gate` / `v2_stage_action`，绕开终端沙箱对 `127.0.0.1` 的拦截）
- `skills/ai-film-director-v2/SKILL.md`：路线 A 2.0 导演工作流规范
- `tests/test_studio_v2.py`：全链路标准库 `unittest` 测试集

## 常用 CLI 命令

```bash
# 1. 环境与本地服务探活（8000 / 8189 / ffmpeg / ffprobe）
python3 -B -m studio_v2.cli health

# 2. 初始化一个 V2 短剧项目（兼容 V1 六大规范文件 + V2 目录，默认 S01=5.0s）
python3 -m studio_v2.cli init --slug demo_drama --root-dir 01_PROJECTS

# 3. 调用本地文案模型（tenet / qwen4-35b / qwen3.8-flash-next）
python3 -m studio_v2.cli llm --role copywriting --prompt "把这段旁白改得更克制"
python3 -m studio_v2.cli expand-shots --project-dir 01_PROJECTS/demo_drama

# 4. 本地生图抽卡（1-4 z-image-turbo，5-10 自动切 qwen-image-2.1-uncensored，accept 自动回写 asset_manifest.json）
python3 -m studio_v2.cli img-gen --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref --prompt "..."
python3 -m studio_v2.cli img-review --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref --attempt 1 --reject --feedback "道具不对"
python3 -m studio_v2.cli img-gate --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref

# 5. 生成阶段 13 视频计划（保留 ChatCut 主通道；可选 MiniMax 云端直连 --live --wait 或事后 video-fetch）
python3 -m studio_v2.cli video-plan --project-dir 01_PROJECTS/demo_drama --provider chatcut_mcp
python3 -m studio_v2.cli video-plan --project-dir 01_PROJECTS/demo_drama --provider minimax_h3_api
python3 -m studio_v2.cli video-fetch --project-dir 01_PROJECTS/demo_drama

# 6. 阶段 14 音频计划（含可选 MiniMax TTS dry-run）、FFmpeg 空间混音渲染与 SRT 字幕生成
python3 -m studio_v2.cli audio-plan --project-dir 01_PROJECTS/demo_drama
python3 -m studio_v2.cli tts-plan --project-dir 01_PROJECTS/demo_drama
python3 -m studio_v2.cli audio-render --project-dir 01_PROJECTS/demo_drama
python3 -m studio_v2.cli build-srt --project-dir 01_PROJECTS/demo_drama

# 7. 导出阶段 15 剪辑时间线（chatcut_mcp / fcpxml / jianying_manifest / direct_mp4）
python3 -m studio_v2.cli export-timeline --project-dir 01_PROJECTS/demo_drama --adapter fcpxml
python3 -m studio_v2.cli export-timeline --project-dir 01_PROJECTS/demo_drama --adapter direct_mp4 --render
```

> 提示：在 Antigravity 对话内建议直接调用 `v2_*` MCP 工具；剪映/CapCut 原生可打开草稿请优先使用 ChatCut 的 `export(format="jianying")`。`minimax_h3_api`、`tts-plan` 与 `direct_mp4` 为并列可选管线（需在 `.env` 配置 `MINIMAX_API_KEY`），不影响原有 ChatCut / FCPXML / 剪映流程；`--live` 付费请求仅在人工确认后由 CLI 显式触发。

## 插件构建与同步

```bash
node antigravity_plugins/build_and_sync.mjs --only=v2 --sync
```

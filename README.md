# AI Film Studio V2

面向动态 AI 短剧（路线 A 2.0）的纯 Python 标准库生产力系统，零第三方依赖（Python 3.9+），实现「云端导演 + 本地 8000 文案 / 8189 生图 + 十次本地抽卡熔断门禁 + ChatCut/MiniMax H3 动态视频路由 + 空间声场混音 + 开放剪辑桥」。

> 原版 V1（`/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio`）保持零改动，随时可作回退基线。

## 目录结构

- `config/studio_v2.json`：非敏感模型路由、十次生图阈值、视频路由、空间声场预设与剪辑适配器配置
- `.env` / `.env.example`：本地服务地址与密钥隔离（`.env` 已加入 `.gitignore` 并设为 `0600`）
- `studio_v2/`：核心纯标准库运行时（`config`, `local_llm`, `local_image`, `video_router`, `audio_pipeline`, `editor_bridge`, `project`, `cli`）
- `skills/ai-film-director-v2/SKILL.md`：路线 A 2.0 导演工作流规范
- `tests/test_studio_v2.py`：全链路标准库 `unittest` 测试集

## 常用 CLI 命令

```bash
# 1. 环境与本地服务探活（8000 / 8189 / ffmpeg / ffprobe）
python3 -B -m studio_v2.cli health

# 2. 初始化一个 V2 短剧项目（兼容 V1 六大规范文件 + V2 目录）
python3 -m studio_v2.cli init --slug demo_drama --root-dir 01_PROJECTS

# 3. 调用本地文案模型（tenet / qwen4-35b / qwen3.8-flash-next）
python3 -m studio_v2.cli llm --role copywriting --prompt "把这段旁白改得更克制"

# 4. 本地生图抽卡（1-4 z-image-turbo，5-10 自动切 qwen-image-2.1-uncensored）
python3 -m studio_v2.cli img-gen --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref --prompt "..."
python3 -m studio_v2.cli img-review --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref --attempt 1 --reject --feedback "道具不对"
python3 -m studio_v2.cli img-gate --project-dir 01_PROJECTS/demo_drama --asset-id scene_s01_ref

# 5. 生成阶段 13 视频计划（chatcut_mcp / minimax_h3_api / manual_batch_export）
python3 -m studio_v2.cli video-plan --project-dir 01_PROJECTS/demo_drama --provider chatcut_mcp

# 6. 生成阶段 14 空间声场与拟音计划
python3 -m studio_v2.cli audio-plan --project-dir 01_PROJECTS/demo_drama

# 7. 导出阶段 15 剪辑时间线（chatcut_mcp / fcpxml / jianying_manifest）
python3 -m studio_v2.cli export-timeline --project-dir 01_PROJECTS/demo_drama --adapter fcpxml
```

# AGENTS.md · ai-film-studio-v2 智能体协作约束

1. **V1 零改动红线**：禁止修改、删除或写入 `/Users/qingfeng/Projects/cloud-ok/_内容生产/_视频制作/ai-film-studio/` 内任何文件。
2. **密钥零泄露红线**：`LOCAL_LLM_API_KEY`、`LOCAL_IMAGE_API_KEY`、`MINIMAX_API_KEY` 仅允许保存在被 `.gitignore` 忽略且权限为 `600` 的 `.env` 中，严禁写入跟踪文件、测试、日志或汇报正文。
3. **十次本地生图门禁**：在任何资产进入内置/云端生图回退前，必须先通过 `python3 -m studio_v2.cli img-gate` 校验（确认 `rejected_count >= 10`）。
4. **花钱与破坏性动作闸门**：调用 ChatCut `submit_video` 前必须先执行 `estimate_generation` 并等待用户明确确认；调用 `minimax_h3_api` 默认走 `dry_run=True`，未经用户确认不得传 `--live`。
5. **纯标准库约束**：`studio_v2/` 下所有模块仅可使用 Python 3.9+ 标准库并保留 `from __future__ import annotations`，修改后必须运行 `python3 -B -m unittest discover -s tests -v` 全量通过。

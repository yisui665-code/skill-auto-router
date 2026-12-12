# Skill Auto Router (Trae / 豆包 IDE 规则)

当用户提出专业或复杂任务（前端动效、3D 建模、视频制作、游戏开发、性能排查、脚本/文档工作流等）时：

1. **优先调用 MCP 工具 `route_skills`**（推荐，零延迟）或运行本地命令检索全量已装 Skill：
   ```bash
   python -X utf8 ~/.skill-auto-router/runtime/scripts/route_hook.py --query "<用户任务>" --cwd "<当前工作区>"
   ```
2. **先评估再读取**：仅当返回的候选 Skill 真正契合当前意图时，调用 `read_skill`（或直接读取其 `Path` 对应的 `SKILL.md`）并严格按规范执行。
3. **精准克制**：普通问答、简单文件操作或用户明确说“不用 skill / no-skill”时直接跳过，不要强行调用无关 Skill。

# Kimi Code CLI 接入指南

Kimi Code CLI 原生扫描 `~/.kimi/skills/`、`~/.config/agents/skills/`、`~/.agents/skills/` 以及项目根目录下的 `.kimi/skills/`。

## 一键安装

```bash
python3 scripts/install.py --target kimi
```

安装完成后，本工具会以 **Meta-Skill + CLI** 方式工作；如果你同时在 Kimi 或其他客户端启用了 MCP，也可以附加配置 `adapters/mcp/mcp-config.snippet.json` 获得更顺畅的 `route_skills` / `read_skill` 自动采纳体验。

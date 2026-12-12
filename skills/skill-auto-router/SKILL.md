---
name: skill-auto-router
description: >-
  Manage, diagnose, tune, or invoke the local Skill Auto Router (v2.0): route a
  natural-language Chinese or English task to the best installed local skills
  (including skills outside context budget limits), rebuild the full index,
  inspect workspace tech-stack signals, record like/dislike/mute feedback, or
  install hooks and MCP adapters across AI coding agents.
---

# Skill Auto Router (v2.0)

`skill-auto-router` discovers and selectively routes tasks across **all locally installed Agent Skills** (global, plugin-bundled, and workspace-local), overcoming context-budget truncation and missed skill activations.

## 1. Using as a Meta-Skill (for Agents without Pre-Prompt Hooks)

If your agent (e.g., Kimi Code CLI, Trae, OpenCode, or any generic `SKILL.md`-compatible agent) does not run pre-prompt hooks automatically:

- **Preferred (via MCP):** Call `route_skills(query, cwd)` before starting specialized tasks, evaluate the candidates, and call `read_skill(name)` for the ones that genuinely apply.
- **Via CLI:**
  ```bash
  python -X utf8 ~/.skill-auto-router/runtime/scripts/route_hook.py --query "<task>" --cwd "<workspace>"
  ```
  Then evaluate the returned JSON candidates and read only matching `SKILL.md` files.

## 2. Maintenance & Diagnostics CLI

### Test routing for any prompt
```bash
python -X utf8 scripts/route_hook.py --query "帮我排查网页动画掉帧卡顿问题" --cwd "/path/to/workspace"
```

### Force rebuild index (and optional semantic vector cache)
```bash
python -X utf8 scripts/build_index.py --force
python -X utf8 scripts/route_hook.py index --force --semantic
```

### Adjust personal ranking preferences (stored locally in `~/.skill-auto-router/usage_stats.json`)
```bash
python -X utf8 scripts/route_hook.py feedback <skill-name> --action like
python -X utf8 scripts/route_hook.py feedback <skill-name> --action dislike
python -X utf8 scripts/route_hook.py feedback <skill-name> --action mute
python -X utf8 scripts/route_hook.py feedback <skill-name> --action unmute
python -X utf8 scripts/route_hook.py stats
```

### Customize personal aliases (never overwritten on upgrade)
Edit `~/.skill-auto-router/aliases.json`:
- `skills.<skill-name>.zh_summary`: concise summary
- `skills.<skill-name>.triggers`: everyday trigger phrases
- `skills.<skill-name>.strict_triggers` (optional): guard triggers to prevent false positives
- `concept_map`: cross-lingual term expansions (`"中文概念": ["en-term-1", "en-term-2"]`)

### Run diagnostics or install across agents
```bash
python -X utf8 scripts/install.py --doctor
python -X utf8 scripts/install.py --auto
```

## 3. Opt-Out for a Single Turn

Include `no-skill`, `skip-skill`, or `不用 skill` in your prompt to bypass routing for that turn.

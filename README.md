# skill-auto-router

[简体中文](./README.zh-CN.md) | **English**

**Universal, zero-dependency local Agent Skill auto-router** — automatically discovers and selectively routes every task across **all your installed local skills** (including skills truncated by context budgets), with workspace tech-stack awareness, bounded usage-preference learning, optional semantic rerank, multi-agent hooks, and a built-in zero-dependency stdio MCP server.

---

## Why `skill-auto-router`? (vs. `find-skills`)

When you install dozens or hundreds of Agent Skills, two problems happen immediately:
1. **Context Budget Truncation**: Your agent silently hides many installed skills from its system prompt.
2. **Skipped Activations & Language Gap**: Even visible skills are often skipped—especially when you ask in Chinese colloquial phrasing for English skills.

| Aspect | `find-skills` (e.g., `skills.sh`) | `skill-auto-router` |
| :--- | :--- | :--- |
| **Scope** | External marketplace (skills you **haven't installed yet**) | All **locally installed** skills (global, plugins, workspace) |
| **Role** | Search & install new skills on demand | Automatically route & selectively activate existing skills per turn |
| **Relationship** | Complementary — `find-skills` stocks your pantry, `skill-auto-router` cooks with what you already have |

---

## Universal 3-Tier Agent Compatibility

One pure-Python (3.9+ stdlib only, zero `pip` dependencies) engine adapts cleanly across global & Chinese AI coding ecosystems:

| Tier | Supported Agents / Ecosystems | Integration Mechanism |
| :--- | :--- | :--- |
| **Tier 1: Native Auto-Hook** *(zero-friction per-turn injection)* | **Antigravity**, **Claude Code**, **WorkBuddy / CodeBuddy** (Tencent), **Qwen Code** (Alibaba), **Gemini CLI**, **Codex CLI** | `PreInvocation` / `UserPromptSubmit` / `BeforeAgent` (+ `PostToolUse` auto-acceptance on Claude & WorkBuddy) |
| **Tier 2: Native Skill + Rules / Session Hook** | **Cursor**, **Trae** (ByteDance / Doubao IDE), **Kimi Code CLI**, **OpenCode**, **Windsurf**, any `SKILL.md` agent | `sessionStart` + `.mdc`/rules + Meta-Skill (compatible with `npx skills add`) |
| **Tier 3: Built-in Zero-Dep MCP Server** | **Any MCP-capable client** (Cherry Studio, Trae, WorkBuddy, Cursor, Claude Desktop, OpenCode, DeepSeek / Doubao / Qwen / Kimi API clients) | `skill-router mcp` exposing `route_skills`, `read_skill`, `skill_feedback`, `router_stats` |

---

## Key Features (v2.0)

- **Zero External Dependencies & Sub-80ms Latency**: Pure Python 3.9+ standard library, incremental mtime-fingerprint index caching, strict fail-open design (never blocks your agent).
- **Two-Stage Selective Routing**:
  1. Fast local retrieval (explicit skill name + bilingual phrase IDF + mixed CJK/English BM25 + L0 char n-gram cosine).
  2. Execution protocol instructs the LLM to **evaluate candidates first** — load `SKILL.md` only when genuinely relevant, silently ignore false positives.
- **Workspace Context Awareness**: Shallow-scans your project root (< 5ms) for `project.godot`, Unity `ProjectSettings`, `*.uproject`, `Cargo.toml` (Bevy/Rust), `go.mod` (Ebitengine/Go), `*.blend`, `package.json` (`next`, `react`, `three`, `remotion`, `gsap`, `phaser`, `hyperframes`, etc.) to boost matching skills and disambiguate mutually exclusive engines — **strictly gated so workspace signals alone never trigger irrelevant skills**.
- **Usage & Feedback Weighting**: Tracks local impressions and acceptances in `~/.skill-auto-router/usage_stats.json` (never committed to git) with 30-day exponential decay, Bayesian smoothing, and bounded multipliers (`[0.65, 1.35]`), plus instant CLI/MCP `like`, `dislike`, `mute`, `unmute`, `reset`.
- **Pluggable L1 Semantic Rerank (Optional)**: Off by default for zero-network speed; turn on in `~/.skill-auto-router/config.json` to connect local **Ollama** (`nomic-embed-text`, `bge-m3`, etc.) or any **OpenAI-compatible `/v1/embeddings`** endpoint with cached skill vectors, RRF fusion, and a strict 400ms fail-open timeout.
- **Layered Alias Customization**: Built-in generic bilingual concept map (`data/concept_map.json`) < user `~/.skill-auto-router/aliases.json` (preserved across upgrades) < project `.skill-router.json`.

---

## Quick Start

### Option 1: Universal One-Command Installer (Recommended)

```bash
git clone https://github.com/yisui665-code/skill-auto-router.git
cd skill-auto-router

# Auto-detect all installed agents on your machine and configure them safely (with .bak backups)
python3 scripts/install.py --auto
```

On Windows PowerShell:
```powershell
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 --auto
```

Install for specific agents only:
```bash
python3 scripts/install.py --target antigravity,claude,workbuddy,qwen,gemini,codex,cursor,kimi,trae,opencode
```

### Option 2: Install via `npx skills add` (Generic Skill Package)

```bash
npx skills add yisui665-code/skill-auto-router
```

### Option 3: Universal MCP Server (for DeepSeek / Doubao / Qwen / Kimi / Any MCP Client)

Print a ready-to-paste `mcpServers` snippet for your machine:
```bash
python3 scripts/install.py --target mcp
```

Example configuration:
```json
{
  "mcpServers": {
    "skill-auto-router": {
      "command": "python3",
      "args": ["-X", "utf8", "~/.skill-auto-router/runtime/scripts/route_hook.py", "--mcp"]
    }
  }
}
```

---

## Everyday CLI Commands

```bash
# Test which local skills match a prompt (with optional workspace awareness)
python3 scripts/route_hook.py --query "Fix janky scroll animation and drop frames" --cwd /path/to/repo

# Force rebuild the global skill index (add --semantic to precompute vector cache)
python3 scripts/build_index.py --force
python3 scripts/route_hook.py index --force --semantic

# Tune preferences or mute noisy skills
python3 scripts/route_hook.py feedback <skill-name> --action like
python3 scripts/route_hook.py feedback <skill-name> --action mute
python3 scripts/route_hook.py stats

# Full environment diagnostics
python3 scripts/install.py --doctor

# Clean uninstall (preserves your ~/.skill-auto-router/aliases.json and usage_stats.json)
python3 scripts/install.py --uninstall --target claude,cursor
```

### Opting Out for a Single Turn
Include `no-skill`, `skip-skill`, or `不用 skill` anywhere in your prompt to skip routing for that turn.

---

## Optional L1 Semantic Retrieval Configuration

Create or edit `~/.skill-auto-router/config.json`:

```json
{
  "semantic": {
    "enabled": true,
    "provider": "ollama",
    "base_url": "http://127.0.0.1:11434",
    "model": "nomic-embed-text",
    "timeout_ms": 400
  }
}
```

For OpenAI-compatible endpoints, set `"provider": "openai"`, `"base_url": "https://api.openai.com"`, `"model": "text-embedding-3-small"`, and export your key via the environment variable specified by `"api_key_env"` (default `OPENAI_API_KEY`). **Never hardcode API keys in config files.**

Then precompute vectors:
```bash
python3 scripts/route_hook.py index --force --semantic
```

If the embedding service is offline or takes longer than `timeout_ms`, the router silently falls back to pure local BM25 + L0 in milliseconds.

---

## Running Tests

```bash
python3 -X utf8 -m unittest discover -s tests -v
```

---

## License

[MIT](./LICENSE)

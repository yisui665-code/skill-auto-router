# skill-auto-router

**简体中文** | [English](./README.md)

**全平台、零外部依赖的本地 Agent Skill 自动路由器** —— 自动扫描你本机**全部已安装的 Skill**（包括因数量过多被 Context Budget 截断隐藏的技能），在每轮任务前结合**工作区技术栈感知**、**使用习惯与反馈加权**和**可选语义向量重排**，智能召回最相关的几个候选并由 Agent 有选择地按需读取执行。

---

## 为什么需要 `skill-auto-router`？（以及它和 `find-skills` 的区别）

当你本地囤了几十上百个 Agent Skill 后，很快会撞上两个痛点：
1. **Context Budget 截断**：大量已装 Skill 被系统从提示词里藏掉了，模型根本看不见它们。
2. **漏触发与跨语言鸿沟**：模型经常“偷懒”直接硬写，或者你用中文口语提问时匹配不到英文 Skill 描述。

| 对比维度 | `find-skills`（如 `skills.sh` 生态） | `skill-auto-router` |
| :--- | :--- | :--- |
| **面向范围** | 外部开放技能市场（**还没装**的 Skill） | 本机**全部已安装**的 Skill（全局 + 插件 + 工作区） |
| **核心作用** | 按需搜索、推荐并安装新 Skill | 每轮任务前自动检索、有选择地调度调用现有 Skill |
| **两者关系** | **上下游互补**：`find-skills` 负责“进货”，`skill-auto-router` 负责“把库存真正用起来” |

---

## 三层全兼容架构（国内外主流 Agent 全覆盖）

一套纯 Python 3.9+ 标准库代码（核心 **0 第三方依赖**），通过三层适配覆盖几乎所有 AI 编码与桌面 Agent：

| 适配层级 | 支持的 Agent / 生态 | 接入方式 |
| :--- | :--- | :--- |
| **Tier 1：原生全自动 Hook**（零感知，每轮提问前自动拦截注入） | **Antigravity**、**Claude Code**、腾讯 **WorkBuddy / CodeBuddy**、阿里千问 **Qwen Code**、**Gemini CLI**、**Codex CLI** | `PreInvocation` / `UserPromptSubmit` / `BeforeAgent`（Claude 与 WorkBuddy 额外支持 `PostToolUse` 自动采纳统计） |
| **Tier 2：原生 Skill + Rules / 会话 Hook** | **Cursor**、字节豆包系 **Trae**、月之暗面 **Kimi Code CLI**、**OpenCode**、**Windsurf** 及任意 `SKILL.md` Agent | `sessionStart` + 规则文件 + Meta-Skill（完整兼容 `npx skills add`） |
| **Tier 3：内置零依赖 stdio MCP Server** | **任意支持 MCP 的客户端**（Trae、WorkBuddy、Cursor、Cherry Studio、Claude Desktop、OpenCode，以及接入 **DeepSeek / 豆包 / 千问 / Kimi API** 的任意客户端） | 运行 `skill-router mcp` 暴露 `route_skills`、`read_skill`、`skill_feedback`、`router_stats` |

---

## v2.0 核心特性

1. **双层决策、精准克制**
   - 第一层（< 80ms 本地脚本）：显式技能名 + 双语短语 IDF + 中英混合 BM25 + L0 字符 n-gram 余弦，自动跳过闲聊确认与同轮重复注入。
   - 第二层（执行协议）：要求模型先评估候选是否真贴合当前任务，命中才读 `SKILL.md`，不贴合直接忽略。
2. **工作区环境感知（防误触门控）**
   - 浅层探测项目根目录（< 5ms）：识别 `project.godot`、Unity `ProjectSettings`、`*.uproject`、`Cargo.toml`（Bevy/Rust）、`go.mod`（Ebitengine/Go）、`*.blend`、`package.json`（`next`/`react`/`three`/`remotion`/`gsap`/`phaser`/`hyperframes` 等）。
   - **严格防误触**：工作区信号绝不单独唤醒无关 Skill，仅在已有文本相关度基础上做同域加权与互斥引擎消歧。
3. **使用习惯与反馈加权（纯本地隐私存储）**
   - 统计数据仅存在本机 `~/.skill-auto-router/usage_stats.json`，带 30 天指数时间衰减与贝叶斯平滑，倍率锁定在 `[0.65, 1.35]`。
   - 支持 `PostToolUse` / MCP `read_skill` 自动记录采纳，也支持手工 `like`、`dislike`、`mute`、`unmute`、`reset`。
4. **超大库可选 L1 语义向量检索**
   - 默认关闭（0 网络请求、纯本地毫秒级）；Skill 达到几百上千个时可在 `~/.skill-auto-router/config.json` 中开启本地 **Ollama**（如 `bge-m3` / `nomic-embed-text`）或任意 **OpenAI 兼容 `/v1/embeddings`** 接口。
   - 预计算向量增量缓存 + RRF 融合；若向量服务离线或超过 400ms，自动静默降级回纯 BM25，绝不卡顿主对话。
5. **分层词典与无损升级**
   - 内置 120 条通用中英口语概念映射（`data/concept_map.json`）；你的个人自定义词典独立保存在 `~/.skill-auto-router/aliases.json`，以后升级插件永不覆盖；还支持项目级 `.skill-router.json`。

---

## 快速安装

### 方式一：全平台一键自动安装（推荐）

```bash
git clone https://github.com/yisui665-code/skill-auto-router.git
cd skill-auto-router

# 自动探测本机已装的所有 Agent 并安全合并配置（修改前自动生成 .bak 备份）
python3 scripts/install.py --auto
```

Windows PowerShell：
```powershell
powershell -ExecutionPolicy Bypass -File scripts/install.ps1 --auto
```

按需指定安装目标：
```bash
python scripts/install.py --target antigravity,claude,workbuddy,qwen,gemini,codex,cursor,kimi,trae,opencode
```

### 方式二：通过 `npx skills add` 安装

```bash
npx skills add yisui665-code/skill-auto-router
```

### 方式三：作为通用 MCP Server 接入（适用于 DeepSeek / 豆包 / 千问 / Kimi 等任意 MCP 客户端）

一键生成带本机精确路径的 MCP 配置片段：
```bash
python scripts/install.py --target mcp
```

配置示例：
```json
{
  "mcpServers": {
    "skill-auto-router": {
      "command": "python",
      "args": ["-X", "utf8", "~/.skill-auto-router/runtime/scripts/route_hook.py", "--mcp"]
    }
  }
}
```

---

## 常用维护命令

```bash
# 手动测试某句话会命中哪些本地 Skill（可附带工作区路径验证技术栈感知）
python -X utf8 scripts/route_hook.py --query "网页滚动动画一卡一卡的掉帧" --cwd "/path/to/repo"

# 强制重建全量索引（加上 --semantic 同时增量刷新向量缓存）
python -X utf8 scripts/build_index.py --force
python -X utf8 scripts/route_hook.py index --force --semantic

# 点赞提权 / 点踩降权 / 彻底屏蔽某个老误触发的 Skill
python -X utf8 scripts/route_hook.py feedback <skill-name> --action like
python -X utf8 scripts/route_hook.py feedback <skill-name> --action mute
python -X utf8 scripts/route_hook.py stats

# 一键环境诊断
python -X utf8 scripts/install.py --doctor

# 干净卸载（自动保留 ~/.skill-auto-router/aliases.json 与 usage_stats.json）
python -X utf8 scripts/install.py --uninstall --target claude,cursor
```

### 单轮临时跳过
在提示词中包含 `不用 skill`、`跳过 skill` 或 `no-skill` 即可跳过当轮自动路由。

---

## 开启可选 L1 语义检索（适合 300+ Skill 超大库）

在 `~/.skill-auto-router/config.json` 中配置本地 Ollama（或任意 OpenAI 兼容接口）：

```json
{
  "semantic": {
    "enabled": true,
    "provider": "ollama",
    "base_url": "http://127.0.0.1:11434",
    "model": "bge-m3",
    "timeout_ms": 400
  }
}
```

如果使用 OpenAI 兼容服务，设置 `"provider": "openai"` 并通过环境变量（默认 `OPENAI_API_KEY`）提供密钥，切勿把密钥硬编码进配置文件。配置后运行一次预计算即可：

```bash
python -X utf8 scripts/route_hook.py index --force --semantic
```

---

## 运行单元测试

```bash
python -X utf8 -m unittest discover -s tests -v
```

---

## 开源协议

[MIT License](./LICENSE)

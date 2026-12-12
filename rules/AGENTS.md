# Skill Auto Router 执行协议 / Execution Protocol

当系统消息或上下文中包含 `[skill-auto-router]` 推荐的候选 Skill 列表时：

1. **先评估再动手**：在执行复杂操作、写代码或给专业方案前，先逐一核对候选 Skill 的名称与简介是否贴合用户当前真实意图。
2. **命中即读取**：只要有任一候选明确适用（尤其是原本被 Context Budget 截断未出现在默认系统列表中的技能），立即读取推荐给出的 `Path` 路径下的 `SKILL.md`，再按其规范执行；不要凭记忆臆测或跳过。
3. **精准克制**：若候选技能均与当前任务不符，或用户明确要求“不用 skill / no-skill / 直接回答”，则直接忽略该推荐，不额外读取无关文件，也无需向用户汇报“收到了路由提示”。
4. **多技能协同**：若任务跨多个领域（例如“前端滚动动画 + 性能卡顿排查”），可按需并行读取多个匹配的 `SKILL.md`。

---

When `[skill-auto-router]` injects candidate local skills into the context:
1. Evaluate each candidate against the user's real intent before acting.
2. If any candidate genuinely applies (especially skills excluded by context budget limits), read its `SKILL.md` at the provided `Path` and follow its workflow.
3. If none apply or the user opted out (`no-skill`), silently ignore the hint without reading unrelated files.
4. Combine multiple matching skills in parallel when a task spans domains.

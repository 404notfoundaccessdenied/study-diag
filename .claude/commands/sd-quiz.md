---
description: 学习诊断 · 开始小测（只考薄弱、待确认、到期复习的知识点）；带步数就是分段测试
argument-hint: [题数 或 第几步，例 第0-3步]
disable-model-invocation: true
---

参数：$ARGUMENTS

- 参数里有步数（例如“第0-3步”“第 5 步”），或者知识点、主题名称：按 CLAUDE.md 里“测第 X–Y 步”的流程执行（`session start quiz --only …`）。参数里同时有题数（例如“第0-3步 10题”）时加 `--max`。
- 参数只是数字：按 CLAUDE.md 里“开始小测”的流程执行，`session start quiz --max <数字>`。
- 没有参数：按“开始小测”的流程执行，不加 `--max`。

开始后进入出题循环。

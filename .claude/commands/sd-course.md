---
description: 学习诊断 · 列出、切换或新建课程
argument-hint: [课程名]
disable-model-invocation: true
---

参数：$ARGUMENTS

- 参数为空：`course list`，列出所有课程，标出当前课程，以及每门课的知识点数和会话次数。
- 参数不为空：先 `course use <参数>`。如果找不到这门课，问学习者是否新建；确认后按 CLAUDE.md 里“新建课程”的流程执行。

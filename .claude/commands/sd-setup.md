---
description: 学习诊断 · 设置或修改学习者信息（背景、强弱项、偏好、目标场景、题数）
argument-hint: [要改的内容，留空=查看并完整设置]
disable-model-invocation: true
---

按 CLAUDE.md 里“设置 / 修改设置”的流程执行。

学习者的要求：$ARGUMENTS

- 要求为空：先 `profile show`，把当前设置整理成列表展示，问要改什么；如果还没设置过（`missing` 不为空），就做完整设置。
- 要求不为空：只改他提到的字段，改之前把改动给他确认。

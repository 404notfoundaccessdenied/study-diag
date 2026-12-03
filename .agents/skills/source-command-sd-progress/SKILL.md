---
name: "source-command-sd-progress"
description: "学习诊断 · 各知识点状态一览（会 / 不会 / 推断 / 待测、下次复习）"
---

# source-command-sd-progress

Use this skill when the user asks to run the migrated source command `sd-progress`.

## Command Template

运行 `status`，整理后展示：先给总数和根源缺口，再按主题列出知识点状态。不要原样贴整段输出。最后一行提示：到期复习的点可以用 `/sd-quiz` 复习，待测的点可以用 `/sd-diag` 诊断（只提有对应知识点的那一项）。

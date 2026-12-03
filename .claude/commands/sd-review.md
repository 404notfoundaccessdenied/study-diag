---
description: 学习诊断 · 审校材料：找出错误、整理符号表和未说明的假设
argument-hint: [文件名，留空=所有新材料]
disable-model-invocation: true
---

按 CLAUDE.md 里“审校材料”的流程执行，并遵守“材料审校规范”。

要审校的材料：$ARGUMENTS
- 为空：`review prepare`（所有没审过、更新过或没审完的材料）。
- 是文件名：`review prepare <文件名…>`。如果学习者说“重新审”，加 `--redo`。

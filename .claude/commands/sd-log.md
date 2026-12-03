---
description: 学习诊断 · 看学习日志，或某个知识点的全部作答记录
argument-hint: [知识点名称]
disable-model-invocation: true
---

参数：$ARGUMENTS

- 参数为空：`log build`，然后读当前课程的 `学习日志.md`，展示“总体进展”表和最近两次会话的记录，并给出文件路径。
- 参数不为空：`history <参数>`，按时间整理这个知识点的每道题、回答、分数和误解，最后用一两句话总结变化。

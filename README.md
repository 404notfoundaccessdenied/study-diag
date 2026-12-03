# study-diag：在 Claude Code 里运行的学习诊断工具

把一门课的材料（PPT、PDF、Markdown、TXT）放进来，study-diag 会：

1. **拆分知识点**：从材料里提取知识点和先修关系，组成一张知识点图。
2. **自适应诊断**：一次出一道题，分闭卷、开卷、AI 协作（找错）三种模式。下一题测哪个点、哪些点可以推断跳过、什么时候结束，全部由脚本决定，不靠 AI 临场判断。
3. **生成学习者档案**：一份 Markdown，包括根源缺口分析、建议学习深度、学习变化观察，以及写给 AI 学习工具的学习路线。可以上传到 NotebookLM 等工具，让它按你的情况讲课。
4. **分段测试和复习**：按学习路线学到哪儿测到哪儿，按间隔重复安排复习。
5. **材料审校**（可选）：逐页检查课件和教材里的笔误、维度不一致和符号冲突，生成一份《勘误和符号说明》。

不需要 API key，也不绑定学科：分工是 Python 脚本（`learn.py`）管状态和决策，Claude 负责读材料、出题、评分和写分析。具体流程写在 `CLAUDE.md` 里。

## 安装

需要 Python 3（在 3.14 上测试过）和 [Claude Code](https://claude.com/claude-code)。

```bash
git clone https://github.com/404notfoundaccessdenied/study-diag.git
cd study-diag
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
claude
```

一定要在项目根目录启动 Claude Code，这样它才会读到 `CLAUDE.md` 和 `.claude/commands/` 里的斜杠指令。用 Codex 的话，对应的说明在 `AGENTS.md` 和 `.agents/skills/` 里。

审校 PPTX 时会用 PowerPoint 把它转成 PDF（macOS）；其他功能只依赖 `python-pptx` 和 `pypdf`。

## 使用

可以直接说中文，也可以用斜杠指令。`/sd-guide` 会列出全部指令。

| 步骤 | 指令 |
|---|---|
| 填写学习者设置（背景、强弱项、偏好、目标） | `/sd-setup` 或“设置” |
| 新建课程，把材料放进返回的 `materials/` 目录 | `/sd-course 课程名` |
| 提取知识点 | `/sd-import` 或“导入材料” |
| 诊断 / 小测 / 分段测试 | `/sd-diag`、`/sd-quiz`、“测第 3–5 步” |
| 生成档案 | `/sd-report` |
| 查看状态图 | `/sd-map` |

## 示例：一门机器学习课的知识点图和学习路线

`examples/ml-course/` 是用这个工具处理一门机器学习课得到的结果，不含任何个人作答数据：

- `graph.json`：108 个知识点和先修关系，覆盖 NumPy、线性代数、高维数据与协方差、PCA、SVD 与低秩近似、NIPALS、PCoA、CCA、贝叶斯统计与 MAP、神经网络、反向传播、CNN。每个知识点注明出自哪份材料的第几页。
- `路线_神经网络与CNN.md`：第 12–13 周，14 步。
- `路线_PCA与SVD.md`：第 6–7 周，15 步。

**课程材料本身不在仓库里**（课件和教材的版权属于原作者）。知识点说明是重新写的，页码只是指向原材料的索引。

导入示例图，作为自己课程的起点：

```bash
.venv/bin/python learn.py course new "机器学习"
.venv/bin/python learn.py graph merge < examples/ml-course/graph.json
```

## 隐私

学习者设置（`profile.json`）、当前课程（`state.json`）和整个 `courses/` 目录（材料、作答记录、档案、学习日志）都在 `.gitignore` 里，不会被提交。fork 之后用自己的材料和数据也一样。

## 测试

```bash
.venv/bin/python tests/simulate.py
.venv/bin/python tests/review_test.py
```

测试在临时目录里运行，不会碰你的数据。

## 许可证

MIT

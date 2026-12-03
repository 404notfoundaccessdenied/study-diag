# study-diag

[中文](#中文) · [English](#english)

## 中文

**在 Claude Code 里运行的学习诊断工具。**

把一门课的材料（PPT、PDF、Markdown、TXT）放进来，study-diag 会：

1. **拆分知识点**：从材料里提取知识点和先修关系，组成一张知识点图。
2. **自适应诊断**：一次出一道题，分闭卷、开卷、AI 协作（找错）三种模式。下一题测哪个点、哪些点可以推断跳过、什么时候结束，全部由脚本决定，不靠 AI 临场判断。
3. **生成学习者档案**：一份 Markdown，包括根源缺口分析、建议学习深度、学习变化观察，以及写给 AI 学习工具的学习路线。可以上传到 NotebookLM 等工具，让它按你的情况讲课。
4. **分段测试和复习**：按学习路线学到哪儿测到哪儿，按间隔重复安排复习。
5. **材料审校**（可选）：逐页检查课件和教材里的笔误、维度不一致和符号冲突，生成一份《勘误和符号说明》。

不需要 API key，也不绑定学科：分工是 Python 脚本（`learn.py`）管状态和决策，Claude 负责读材料、出题、评分和写分析。具体流程写在 `CLAUDE.md` 里。

### 原理

```mermaid
flowchart TD
    M["课程材料<br/>PPTX / PDF / MD / TXT"] -->|Claude 提取| G[("知识点图<br/>graph.json")]
    G --> P
    subgraph S["learn.py：管状态和决策"]
        P["选下一个知识点和出题模式<br/>上一题答错 → 往下挖它的先修<br/>上一题答对 → 往上测依赖它的点<br/>否则 → 从剩下的中间层选"]
        R["记录作答<br/>attempts.jsonl"]
        I["推断<br/>会 → 它的先修也算会<br/>不会 → 依赖它的点也算不会"]
        E{"该结束了吗？"}
    end
    subgraph C["Claude：出题和评分"]
        Q["出一道题<br/>闭卷 / 开卷 / AI 协作"]
        J["评分 0–3，2 分及以上算会<br/>记下具体误解"]
    end
    P --> Q --> L(["学习者作答"]) --> J --> R --> I --> E
    E -->|否| P
    E -->|是| A["学习者档案<br/>根源缺口 + 学习路线"]
    A -->|上传| N["NotebookLM 等 AI 学习工具"]
```

知识点的状态不单独保存，每次都由知识点图和作答记录重新推导，所以实测结果总是优先于推断。

### 安装

需要 Python 3（在 3.14 上测试过）和 [Claude Code](https://claude.com/claude-code)。

```bash
git clone https://github.com/404notfoundaccessdenied/study-diag.git
cd study-diag
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
claude
```

一定要在项目根目录启动 Claude Code，这样它才会读到 `CLAUDE.md` 和 `.claude/commands/` 里的斜杠指令。用 Codex 的话，对应的说明在 `AGENTS.md` 和 `.agents/skills/` 里。

审校 PPTX 时会用 PowerPoint 把它转成 PDF（macOS）；其他功能只依赖 `python-pptx` 和 `pypdf`。

### 使用

可以直接说中文，也可以用斜杠指令。`/sd-guide` 会列出全部指令。

```mermaid
flowchart TD
    A["/sd-setup<br/>填写学习者设置"] --> B["/sd-course 课程名<br/>新建课程"]
    B --> C["把材料放进 materials/"]
    C --> D["/sd-import<br/>导入材料，确认知识点"]
    D --> E["/sd-diag<br/>诊断"]
    E --> F["/sd-report<br/>生成档案"]
    F --> G["在 NotebookLM 里<br/>按学习路线学"]
    G --> H["/sd-quiz 第0-3步<br/>学到哪儿测到哪儿"]
    H --> F
    G -. 过几天 .-> K["/sd-quiz<br/>复习薄弱和到期的知识点"]
    K --> F
    C -. 可选 .-> R["/sd-review<br/>审校材料"]
    R --> RR["勘误和符号说明.md"]
    RR --> G
    X["随时可用<br/>/sd-progress 查看状态 · /sd-map 状态图 · /sd-log 学习日志<br/>/sd-go 继续 · /sd-stop 结束 · /sd-points 修改知识点"]
```

| 步骤 | 指令 |
|---|---|
| 填写学习者设置（背景、强弱项、偏好、目标） | `/sd-setup` 或“设置” |
| 新建课程，把材料放进返回的 `materials/` 目录 | `/sd-course 课程名` |
| 提取知识点 | `/sd-import` 或“导入材料” |
| 诊断 / 小测 / 分段测试 | `/sd-diag`、`/sd-quiz`、“测第 3–5 步” |
| 生成档案 | `/sd-report` |
| 查看状态图 | `/sd-map` |

### 示例：一门机器学习课的知识点图和学习路线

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

### 隐私

学习者设置（`profile.json`）、当前课程（`state.json`）和整个 `courses/` 目录（材料、作答记录、档案、学习日志）都在 `.gitignore` 里，不会被提交。fork 之后用自己的材料和数据也一样。

### 测试

```bash
.venv/bin/python tests/simulate.py
.venv/bin/python tests/review_test.py
```

测试在临时目录里运行，不会碰你的数据。

### 许可证

MIT

---

## English

**A learning-diagnosis tool that runs inside Claude Code.**

> **Language note:** the tool talks to the learner in Chinese, and its instructions (`CLAUDE.md`), slash commands, generated reports and example files are all in Chinese.

Drop in the materials for a course (PPTX, PDF, Markdown, TXT) and study-diag will:

1. **Break the course into knowledge points**: extract knowledge points and their prerequisites from the materials into a knowledge graph.
2. **Run an adaptive diagnosis**: one question at a time, in three modes: closed-book, open-book, and AI collaboration (find the planted errors). Which point to test next, which points can be inferred and skipped, and when to stop are all decided by the script, not improvised by the AI.
3. **Write a learner profile**: a Markdown report with root-cause gap analysis, recommended study depth per topic, how the learner has changed over time, and a learning route written for an AI study tool. Upload it to NotebookLM or a similar tool so it teaches to where you actually are.
4. **Quiz by section and schedule reviews**: test only the steps of the route you have covered so far, with spaced-repetition reviews.
5. **Review the materials** (optional): check slides and textbooks page by page for typos, dimension mismatches and notation conflicts, and produce an errata and notation sheet.

No API key needed, and nothing subject-specific is hard-coded. The Python script (`learn.py`) owns all state and decisions; Claude reads the materials, writes the questions, grades the answers and writes the analysis. The full workflow is in `CLAUDE.md`.

### How it works

```mermaid
flowchart TD
    M["Course materials<br/>PPTX / PDF / MD / TXT"] -->|Claude extracts| G[("Knowledge graph<br/>graph.json")]
    G --> P
    subgraph S["learn.py: state and decisions"]
        P["Pick the next point and question mode<br/>last answer wrong → dig into its prerequisites<br/>last answer right → test what depends on it<br/>otherwise → start from the middle layer"]
        R["Record the answer<br/>attempts.jsonl"]
        I["Infer<br/>known → its prerequisites count as known<br/>unknown → what depends on it counts as unknown"]
        E{"Time to stop?"}
    end
    subgraph C["Claude: questions and grading"]
        Q["Write one question<br/>closed-book / open-book / AI collaboration"]
        J["Grade 0–3, 2 or more means known<br/>note the specific misconception"]
    end
    P --> Q --> L(["Learner answers"]) --> J --> R --> I --> E
    E -->|no| P
    E -->|yes| A["Learner profile<br/>root-cause gaps + learning route"]
    A -->|upload| N["NotebookLM or another AI study tool"]
```

Knowledge-point status is never stored on its own: it is re-derived from the graph and the answer history every time, so tested results always override inferences.

### Install

Requires Python 3 (tested on 3.14) and [Claude Code](https://claude.com/claude-code).

```bash
git clone https://github.com/404notfoundaccessdenied/study-diag.git
cd study-diag
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
claude
```

Start Claude Code from the project root so it picks up `CLAUDE.md` and the slash commands in `.claude/commands/`. For Codex, the equivalent instructions are in `AGENTS.md` and `.agents/skills/`.

Material review converts PPTX to PDF through PowerPoint (macOS). Everything else only needs `python-pptx` and `pypdf`.

### Usage

Give instructions in plain Chinese or use the slash commands. `/sd-guide` lists them all.

```mermaid
flowchart TD
    A["/sd-setup<br/>set up the learner profile"] --> B["/sd-course name<br/>create a course"]
    B --> C["put the materials in materials/"]
    C --> D["/sd-import<br/>extract and confirm knowledge points"]
    D --> E["/sd-diag<br/>diagnose"]
    E --> F["/sd-report<br/>generate the learner profile"]
    F --> G["study the learning route<br/>in NotebookLM"]
    G --> H["/sd-quiz 第0-3步<br/>quiz the steps covered so far"]
    H --> F
    G -. a few days later .-> K["/sd-quiz<br/>review weak and due points"]
    K --> F
    C -. optional .-> R["/sd-review<br/>review the materials"]
    R --> RR["errata and notation sheet"]
    RR --> G
    X["Any time<br/>/sd-progress status · /sd-map status graph · /sd-log learning log<br/>/sd-go continue · /sd-stop stop · /sd-points edit knowledge points"]
```

| Step | Command |
|---|---|
| Set up the learner profile (background, strengths and weaknesses, preferences, goal) | `/sd-setup` |
| Create a course, then put its materials in the `materials/` folder it returns | `/sd-course <name>` |
| Extract knowledge points | `/sd-import` |
| Diagnose / quiz / quiz a range of steps | `/sd-diag`, `/sd-quiz`, `/sd-quiz <steps>` |
| Generate the learner profile | `/sd-report` |
| Open the status graph | `/sd-map` |

### Example: knowledge graph and learning routes for a machine learning course

`examples/ml-course/` is what the tool produced for one machine learning course, with no personal answer data:

- `graph.json`: 108 knowledge points with prerequisites, covering NumPy, linear algebra, high-dimensional data and covariance, PCA, SVD and low-rank approximation, NIPALS, PCoA, CCA, Bayesian statistics and MAP, neural networks, backpropagation, and CNNs. Each point cites the material and page it comes from.
- `路线_神经网络与CNN.md`: neural networks and CNNs (weeks 12–13), 14 steps.
- `路线_PCA与SVD.md`: high-dimensional data, PCA and SVD (weeks 6–7), 15 steps.

**The course materials themselves are not in this repository** (the slides and textbooks belong to their authors). The knowledge-point descriptions are written from scratch; the page numbers only point back to the originals.

To use the example graph as the starting point for your own course:

```bash
.venv/bin/python learn.py course new "ML"
.venv/bin/python learn.py graph merge < examples/ml-course/graph.json
```

### Privacy

The learner profile (`profile.json`), the current course (`state.json`) and the whole `courses/` folder (materials, answer history, profiles, learning logs) are in `.gitignore` and never committed. The same holds when you fork it and use your own materials.

### Tests

```bash
.venv/bin/python tests/simulate.py
.venv/bin/python tests/review_test.py
```

The tests run in a temporary folder and never touch your data.

### License

MIT

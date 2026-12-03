"""学习者档案、学习日志、状态和作答历史的文字输出。"""
from datetime import datetime
from statistics import mean

from . import engine, store
from .graph import Graph, load as load_graph
from .store import GOALS, IMP_RANK, IMPORTANCE, MODE_NAMES, MODES, STATUS_NAMES

SHORT = {"known": "会", "unknown": "不会", "pending": "待确认", "inferred_known": "推断会",
         "inferred_unknown": "推断不会", "untested": "待测"}
MARK = {"known": "✓", "unknown": "✗", "pending": "?", "inferred_known": "(✓)",
        "inferred_unknown": "(✗)", "untested": "·"}
STATUS_ORDER = ("known", "unknown", "pending", "inferred_known", "inferred_unknown", "untested")
# analysis.md 的二级标题按关键词对应到档案里的位置
SLOTS = {"gaps": "根源缺口分析", "depth": "建议学习深度", "change": "学习变化观察", "ai": "给 AI 学习工具的指令"}
SLOT_KEYWORDS = [("gaps", ("根源", "缺口")), ("depth", ("深度",)), ("change", ("变化", "进步")), ("ai", ("AI", "指令"))]
PLACEHOLDER = "_（分析文字尚未撰写：说“生成档案”让 Claude 补充）_\n"
LOG_NAME = "学习日志.md"


def fmt(x):
    return str(int(x)) if float(x).is_integer() else f"{x:.1f}"


def trend_str(vals):
    return " → ".join(fmt(v) for v in vals) if vals else "—"


def root_gaps(g, info):
    """根源缺口 = 实测不会、且没有任何实测不会的先修（直接或间接）的知识点。"""
    unknown = {n for n, i in info.items() if i["status"] == "unknown"}
    weak = {n for n, i in info.items() if i["status"] in engine.BAD}
    out = []
    for r in unknown:
        if g.ancestors(r) & unknown:
            continue
        out.append({"node": r, "affected": sorted(g.descendants(r) & weak),
                    "unexplored_prereqs": [p for p in g.prereqs(r) if info[p]["status"] == "untested"]})
    out.sort(key=lambda x: (-len(x["affected"]), IMP_RANK[g.by_id[x["node"]]["importance"]], x["node"]))
    return out


class Context:
    def __init__(self, cdir):
        self.cdir = cdir
        self.meta = store.course_meta(cdir)
        self.g = Graph(load_graph(cdir))
        self.attempts = engine.load_attempts(cdir)
        self.info = engine.derive(self.g, self.attempts)
        self.sessions = engine.load_sessions(cdir)
        self.profile = store.load_profile()
        self.settings = store.effective_settings(cdir)
        self.layers = self.g.layers()
        self.roots = root_gaps(self.g, self.info)
        root_ids = [r["node"] for r in self.roots]
        self.root_of = {n: [r for r in root_ids if r == n or r in self.g.ancestors(n)]
                        for n, i in self.info.items() if i["status"] in engine.BAD}

    def name(self, nid):
        return self.g.name(nid)

    def names(self, ids, limit=None):
        ids = list(ids)
        text = "、".join(self.name(n) for n in (ids[:limit] if limit else ids))
        if limit and len(ids) > limit:
            text += f" 等 {len(ids)} 个"
        return text

    def status_label(self, nid):
        i = self.info[nid]
        label = STATUS_NAMES[i["status"]]
        if i["status"] == "inferred_known":
            label += f"（因 {self.names(i['because'], 2)} 已会）"
        elif i["status"] == "inferred_unknown":
            label += f"（因 {self.names(i['because'], 2)} 不会）"
        if i["conflict"]:
            label += "（推断有矛盾）"
        return label

    def topics(self):
        groups = {}
        for n in self.g.nodes:
            groups.setdefault(n.get("topic") or "未分类", []).append(n["id"])
        for ids in groups.values():
            ids.sort(key=lambda n: (self.layers[n], n))
        return sorted(groups.items(), key=lambda kv: (mean(self.layers[n] for n in kv[1]), kv[0]))

    def mode_averages(self):
        """每种模式：各知识点最近一次的平均分，再取平均。"""
        out = {}
        for m in MODES:
            latest = [engine.mode_trend(i, m)[-1] for i in self.info.values() if engine.mode_trend(i, m)]
            if latest:
                out[m] = (mean(latest), len(latest))
        return out


def suggestion(c, nid):
    st = c.info[nid]["status"]
    imp = c.g.by_id[nid]["importance"]
    if st == "untested":
        return "待测"
    if imp == "aware":
        return "了解即可，不必深究"
    if st == "pending":
        return "待确认，下次小测复查"
    if st in ("unknown", "inferred_unknown"):
        upstream = [r for r in c.root_of.get(nid, []) if r != nid]
        if upstream:
            return "先补根源缺口：" + c.names(upstream, 3)
        return "重点突破" if imp == "deep" else "练到会用"
    return "已掌握，深化并定期复习" if imp == "deep" else "会用即可，定期复习"


def topic_suggestion(c, ids):
    nodes = [(c.g.by_id[n]["importance"], c.info[n]["status"]) for n in ids]
    if all(imp == "aware" for imp, _ in nodes):
        return "了解即可"
    if any(imp == "deep" and st in engine.BAD for imp, st in nodes):
        return "重点突破"
    if any(imp != "aware" and st in engine.BAD for imp, st in nodes):
        return "需要补练"
    if sum(st == "untested" for _, st in nodes) * 2 > len(nodes):
        return "大部分待测"
    return "基本掌握，维持复习"


def _corrected(i):
    """有过误解、且最近一次测试确定为会、且最近一次没有再出现误解。"""
    if not i["misconceptions"] or not i["history"]:
        return False
    last = i["history"][-1]
    return last["decision"] == "known" and i["misconceptions"][-1]["session"] != last["session"]


# ---------- analysis.md ----------

def read_analysis(cdir):
    path = cdir / "analysis.md"
    slots = {"other": []}
    if not path.exists():
        return slots, None
    title, buf = None, []

    def flush():
        body = "\n".join(buf).strip()
        if title is None or not body:
            return
        key = next((k for k, words in SLOT_KEYWORDS if any(w in title for w in words)), None)
        if key:
            slots[key] = body
        else:
            slots["other"].append((title, body))

    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("## "):
            flush()
            title, buf = line[3:].strip(), []
        elif title is not None:
            buf.append(line)
    flush()
    return slots, datetime.fromtimestamp(path.stat().st_mtime).isoformat(timespec="seconds")


def _analysis_status(c, written_at):
    if written_at is None:
        return "missing"
    if c.sessions and written_at < c.sessions[-1]["ended"]:
        return "stale"
    return "current"


# ---------- report data（给 Claude 写分析用） ----------

def report_data(cdir):
    c = Context(cdir)
    _, written_at = read_analysis(cdir)

    def brief(nid):
        i = c.info[nid]
        d = {"id": nid, "name": c.name(nid), "importance": IMPORTANCE[c.g.by_id[nid]["importance"]],
             "status": c.status_label(nid), "suggestion": suggestion(c, nid)}
        scores = {MODE_NAMES[m]: engine.mode_trend(i, m) for m in MODES if engine.mode_trend(i, m)}
        if scores:
            d["scores_by_session"] = {k: [round(v, 2) for v in vals] for k, vals in scores.items()}
        if i["misconceptions"]:
            d["misconceptions"] = [f"{m['date']} {m['text']}" for m in i["misconceptions"]]
            d["misconception_corrected"] = _corrected(i)
        return d

    last = None
    if c.sessions:
        s = c.sessions[-1]
        last = {"id": s["id"], "type": engine.SESSION_TYPES[s["type"]], "date": s["ended"][:10],
                "asked": s["asked"],
                "changes": [f"{c.name(x['node'])}：{SHORT[x['from']]} → {SHORT[x['to']]}" for x in s["changes"]],
                "note": s.get("note")}
    return {
        "course": c.meta["name"],
        "profile": {store.PROFILE_FIELDS[k]: c.profile[k] for k in
                    ("background", "foundation", "strengths", "weaknesses", "preferences", "notes")},
        "goal": GOALS.get(c.settings["goal"]),
        "sessions": len(c.sessions),
        "questions": len(c.attempts),
        "counts": {STATUS_NAMES[k]: v for k, v in engine.status_counts(c.info).items()},
        "mode_averages": {MODE_NAMES[m]: {"avg": round(a, 2), "nodes": n} for m, (a, n) in c.mode_averages().items()},
        "root_gaps": [{"node": c.name(r["node"]), "importance": IMPORTANCE[c.g.by_id[r["node"]]["importance"]],
                       "affected": [c.name(n) for n in r["affected"]],
                       "unexplored_prereqs": [c.name(n) for n in r["unexplored_prereqs"]]} for r in c.roots],
        "topics": [{"topic": t, "suggestion": topic_suggestion(c, ids), "nodes": [brief(n) for n in ids]}
                   for t, ids in c.topics()],
        "last_session": last,
        "analysis_file": str(cdir / "analysis.md"),
        "analysis_status": _analysis_status(c, written_at),
        "analysis_sections": list(SLOTS.values()),
    }


# ---------- 学习者档案 ----------

def _auto_instructions(c):
    g, info, p = c.g, c.info, c.profile
    lines = ["> 以下是脚本按数据自动生成的默认指令；Claude 撰写针对性版本后会替换这一段。", "",
             "请根据这份档案为我定制讲解和练习："]
    items = []
    if c.roots:
        items.append(f"**先补根源缺口**：{c.names([r['node'] for r in c.roots], 8)}。"
                     "讲受它们影响的知识点之前，先确认这些已经补上。")
    focus = [n for n in g.by_id if g.by_id[n]["importance"] == "deep" and info[n]["status"] in engine.BAD]
    if focus:
        items.append(f"**重点突破**（讲透原理和推导，配例子和练习）：{c.names(focus, 10)}。")
    aware = [n for n in g.by_id if g.by_id[n]["importance"] == "aware"]
    if aware:
        items.append(f"**了解即可**（只讲是什么、用在哪里，不展开推导）：{c.names(aware, 10)}。")
    known = [n for n in g.by_id if info[n]["status"] == "known"]
    if known:
        items.append(f"**已掌握**（不用重复讲，复习时快速抽查）：{c.names(known, 10)}。")
    avgs = c.mode_averages()
    if len(avgs) >= 2:
        weakest = min(avgs, key=lambda m: avgs[m][0])
        items.append(f"三种模式里我最弱的是**{MODE_NAMES[weakest]}**（平均 {fmt(round(avgs[weakest][0], 1))} 分），多出这类题。")
    about = [f"{label}：{v}" for label, v in (("背景", p["background"]), ("学习偏好", p["preferences"]),
                                              ("弱项", "、".join(p["weaknesses"]))) if v]
    if about:
        items.append("讲解方式请照顾到我的情况——" + "；".join(about) + "。")
    if c.settings["goal"]:
        items.append(f"我的目标场景是**{GOALS[c.settings['goal']]}**，出题方向和难度按此调整。")
    lines += [f"{k}. {t}" for k, t in enumerate(items, 1)]
    return "\n".join(lines) + "\n"


def build_profile(cdir):
    c = Context(cdir)
    analysis, written_at = read_analysis(cdir)
    p = c.profile
    out = []
    w = out.append
    w(f"# 学习者档案：{c.meta['name']}\n")
    w(f"生成时间：{store.now()[:16].replace('T', ' ')}｜基于 {len(c.sessions)} 次诊断/小测、共 {len(c.attempts)} 道题\n")
    w("> 本档案由个人学习诊断工具根据实际答题记录生成，供 AI 学习工具作为资料来源。\n"
      "> - 掌握度 0–3：0 不会或完全错误；1 有零星正确要素但核心错误；2 核心正确、有非关键遗漏；3 完整准确。≥2 视为“会”。\n"
      "> - 三种模式：闭卷（不查资料，考核心概念和基本对应关系）；开卷（可查资料，考能否做出来、推出来）；"
      "AI 协作（找出并修正 AI 生成内容里故意埋的错误）。\n"
      "> - “实测”来自实际答题；“推断”来自先修关系：会某个知识点 → 推断会它的所有先修；"
      "不会某个知识点 → 推断不会所有依赖它的知识点。\n")

    w("## 1. 学习者背景和偏好\n")
    for label, v in (("教育背景", p["background"]), ("已有基础", p["foundation"]),
                     ("强项", "、".join(p["strengths"])), ("弱项", "、".join(p["weaknesses"])),
                     ("学习偏好", p["preferences"]), ("目标场景", GOALS.get(c.settings["goal"], "")),
                     ("其他", p["notes"])):
        if v:
            w(f"- **{label}**：{v}")
    w("")

    w("## 2. 总览\n")
    counts = engine.status_counts(c.info)
    w("| " + " | ".join(STATUS_NAMES[k] for k in STATUS_ORDER) + " |")
    w("|" + "---|" * len(STATUS_ORDER))
    w("| " + " | ".join(str(counts[k]) for k in STATUS_ORDER) + " |\n")
    avgs = c.mode_averages()
    if avgs:
        w("各模式平均分（每个知识点取最近一次）：" + "｜".join(
            f"{MODE_NAMES[m]} {fmt(round(avgs[m][0], 1))}（{avgs[m][1]} 个点）" if m in avgs else f"{MODE_NAMES[m]} —"
            for m in MODES) + "\n")

    w("## 3. 根源缺口分析\n")
    if c.roots:
        w("| 根源缺口 | 重要程度 | 受它影响的薄弱点 | 备注 |")
        w("|---|---|---|---|")
        for r in c.roots:
            note = f"先修 {c.names(r['unexplored_prereqs'])} 还没测，根源可能更深" if r["unexplored_prereqs"] else ""
            w(f"| {c.name(r['node'])} | {IMPORTANCE[c.g.by_id[r['node']]['importance']]} | "
              f"{c.names(r['affected']) or '—'} | {note} |")
        w("")
        unexplained = [n for n, roots in c.root_of.items() if not roots]
        if unexplained:
            w(f"根源未明（待确认）：{c.names(unexplained)}\n")
    else:
        w("目前没有发现根源缺口。\n")
    w(analysis.get("gaps", PLACEHOLDER) + "\n")

    w("## 4. 各主题建议学习深度\n")
    for topic, ids in c.topics():
        w(f"### {topic}：{topic_suggestion(c, ids)}\n")
        w("| 知识点 | 重要程度 | 当前状态 | 建议 |")
        w("|---|---|---|---|")
        for nid in ids:
            w(f"| {c.name(nid)} | {IMPORTANCE[c.g.by_id[nid]['importance']]} | {c.status_label(nid)} | {suggestion(c, nid)} |")
        w("")
    w(analysis.get("depth", PLACEHOLDER) + "\n")

    w("## 5. 各知识点掌握度（按模式）\n")
    w("每个模式下的数字是每次诊断/小测的平均分，从左到右按时间排列；“—”表示该模式还没测过。推断的知识点没有分数。\n")
    for topic, ids in c.topics():
        w(f"### {topic}\n")
        w("| 知识点 | 状态 | 闭卷 | 开卷 | AI 协作 | 变化 | 最近测试 | 下次复习 |")
        w("|---|---|---|---|---|---|---|---|")
        for nid in ids:
            i = c.info[nid]
            h = i["history"]
            arrow = "—"
            if len(h) >= 2:
                arrow = "↑" if h[-1]["avg"] > h[0]["avg"] else "↓" if h[-1]["avg"] < h[0]["avg"] else "→"
            due = i["due"].isoformat() if i["due"] and i["status"] == "known" else ("尽快" if i["measured"] else "—")
            cells = [trend_str(engine.mode_trend(i, m)) for m in MODES]
            w(f"| {c.name(nid)} | {c.status_label(nid)} | {' | '.join(cells)} | {arrow} | "
              f"{h[-1]['date'] if h else '—'} | {due} |")
        w("")

    w("## 6. 进步与变化\n")
    improved = [(n, i) for n, i in c.info.items() if len(i["history"]) >= 2 and i["history"][-1]["avg"] > i["history"][0]["avg"]]
    if improved:
        w("**分数上升的知识点**（首次 → 最近，综合平均分）：")
        for n, i in improved:
            w(f"- {c.name(n)}：{fmt(round(i['history'][0]['avg'], 1))} → {fmt(round(i['history'][-1]['avg'], 1))}"
              f"（{SHORT[i['history'][0]['decision']]} → {SHORT[i['history'][-1]['decision']]}）")
        w("")
    miscon = [(n, i) for n, i in c.info.items() if i["misconceptions"]]
    if miscon:
        w("**误解记录**：")
        for n, i in miscon:
            state = "已纠正" if _corrected(i) else "仍需注意"
            texts = "；".join(f"{m['date']} {m['text']}" for m in i["misconceptions"])
            w(f"- {c.name(n)}（{state}）：{texts}")
        w("")
    if not improved and not miscon:
        w("还没有足够的多次测试记录来比较变化。\n")
    w(analysis.get("change", PLACEHOLDER) + "\n")

    for title, body in analysis["other"]:
        w(f"## 补充：{title}\n\n{body}\n")

    w("## 7. 给 AI 学习工具的指令\n")
    w(analysis.get("ai") or _auto_instructions(c))
    w("")

    w("## 附录：知识点图\n")
    for topic, ids in c.topics():
        w(f"### {topic}\n")
        for nid in ids:
            n = c.g.by_id[nid]
            pre = c.names(c.g.prereqs(nid)) or "—"
            w(f"- **{n['name']}**（{IMPORTANCE[n['importance']]}）：{n.get('desc', '')}　先修：{pre}")
        w("")

    stamp = store.now()[:16].replace("-", "").replace("T", "-").replace(":", "")
    rdir = cdir / "reports"
    rdir.mkdir(exist_ok=True)
    path = rdir / f"档案_{stamp}.md"
    k = 2
    while path.exists():
        path = rdir / f"档案_{stamp}-{k}.md"
        k += 1
    text = "\n".join(out)
    path.write_text(text, encoding="utf-8")
    latest = rdir / "档案_latest.md"
    latest.write_text(text, encoding="utf-8")

    warnings = []
    status = _analysis_status(c, written_at)
    if status == "missing":
        warnings.append("没有 analysis.md，分析部分是占位文字")
    elif status == "stale":
        warnings.append("analysis.md 比最近一次会话旧，分析文字可能过时")
    missing = [SLOTS[k] for k in SLOTS if k not in analysis]
    if written_at and missing:
        warnings.append(f"analysis.md 缺少这些部分：{missing}")
    return {"saved": str(path), "latest": str(latest), "warnings": warnings}


# ---------- 学习日志 ----------

def write_log(cdir):
    c = Context(cdir)
    out = [f"# 学习日志：{c.meta['name']}\n",
           "每次诊断和小测结束后自动更新，最新的在最上面。“观察”一段由 Claude 撰写。\n"]
    w = out.append
    if c.sessions:
        w("## 总体进展\n")
        w("| 日期 | 类型 | 题数 | " + " | ".join(STATUS_NAMES[k] for k in STATUS_ORDER) + " |")
        w("|" + "---|" * (3 + len(STATUS_ORDER)))
        for s in c.sessions:
            counts = s["counts_after"]
            w(f"| {s['ended'][:10]} | {engine.SESSION_TYPES[s['type']]} | {s['asked']} | "
              + " | ".join(str(counts.get(k, 0)) for k in STATUS_ORDER) + " |")
        w("")
    else:
        w("还没有记录。\n")

    session_miscon = {}
    for a in c.attempts:
        if a.get("misconception"):
            session_miscon.setdefault(a["session"], []).append(a)

    for s in reversed(c.sessions):
        w("---\n")
        w(f"## {s['ended'][:10]} · {engine.SESSION_TYPES[s['type']]} · {s['id']} · {s['asked']} 题（{s['reason']}）\n")
        by_dec = {"known": [], "unknown": [], "pending": []}
        for nid, t in s["tested"].items():
            by_dec[t["decision"]].append(nid)
        parts = [f"{SHORT[d]}：{c.names(ids)}" for d, ids in by_dec.items() if ids]
        w("- **本次实测**：" + "；".join(parts))

        kinds = {"up": [], "down": [], "new": [], "other": []}
        for ch in s["changes"]:
            kinds[engine.change_kind(ch["from"], ch["to"])].append(ch)

        def fmt_changes(chs):
            return "、".join(f"{c.name(x['node'])}（{SHORT[x['from']]} → {SHORT[x['to']]}）" for x in chs)

        if kinds["up"]:
            w(f"- **进步**：{fmt_changes(kinds['up'])}")
        if kinds["down"]:
            w(f"- **退步**：{fmt_changes(kinds['down'])}")
        if kinds["new"]:
            groups = {}
            for x in kinds["new"]:
                groups.setdefault(x["to"], []).append(x["node"])
            w("- **新确定**：" + "；".join(
                f"{SHORT[k]} {c.names(groups[k])}" if k in ("known", "unknown", "pending") else f"{SHORT[k]} {len(groups[k])} 个"
                for k in STATUS_ORDER if k in groups))
        if kinds["other"]:
            w(f"- **其他变化**：{fmt_changes(kinds['other'])}")

        score_lines, steady, corrected = [], [], []
        for nid in s["tested"]:
            i = c.info.get(nid)
            if not i:
                continue
            idx = next((k for k, h in enumerate(i["history"]) if h["session"] == s["id"]), None)
            if not idx:
                continue
            prev, cur = i["history"][idx - 1], i["history"][idx]
            common = [m for m in MODES if m in prev["scores"] and m in cur["scores"]]
            if common:
                diffs = [(MODE_NAMES[m], mean(prev["scores"][m]), mean(cur["scores"][m])) for m in common]
            else:
                diffs = [("综合（模式不同）", prev["avg"], cur["avg"])]
            moved = [f"{label} {fmt(round(a, 1))} → {fmt(round(b, 1))}" for label, a, b in diffs if a != b]
            if moved:
                score_lines.append(f"{c.name(nid)}：{'，'.join(moved)}")
            else:
                steady.append(nid)
            earlier = [m for m in i["misconceptions"] if m["session"] < s["id"]]
            now_has = any(m["session"] == s["id"] for m in i["misconceptions"])
            if earlier and not now_has and cur["decision"] == "known":
                corrected.append(f"{c.name(nid)}（此前：{earlier[-1]['text']}）")
        if score_lines or steady:
            w("- **分数变化**（和该知识点上一次测试相比）：" + "；".join(score_lines)
              + (f"{'；' if score_lines else ''}持平：{c.names(steady)}" if steady else ""))

        miscon_lines, listed = [], set()
        for a in session_miscon.get(s["id"], []):
            if (a["node"], a["misconception"]) in listed:
                continue
            listed.add((a["node"], a["misconception"]))
            i = c.info.get(a["node"])
            seen_before = i and any(m["session"] < s["id"] and m["text"] == a["misconception"] for m in i["misconceptions"])
            miscon_lines.append(f"{c.name(a['node'])}：{a['misconception']}" + ("（再次出现）" if seen_before else ""))
        if miscon_lines:
            w("- **误解**：" + "；".join(miscon_lines))
        if corrected:
            w("- **已纠正的误解**：" + "；".join(corrected))
        w(f"- **观察**：{s.get('note') or '_（待补充）_'}")
        w("")

    path = cdir / LOG_NAME
    path.write_text("\n".join(out), encoding="utf-8")
    return str(path)


def add_note(cdir, session_id, text):
    sessions = engine.load_sessions(cdir)
    if not sessions:
        raise store.UserError("还没有任何会话记录")
    target = next((s for s in sessions if s["id"] == session_id), None) if session_id else sessions[-1]
    if not target:
        raise store.UserError(f"找不到会话 {session_id}")
    target["note"] = text.strip()
    engine.save_sessions(cdir, sessions)
    return {"noted": True, "session": target["id"], "log": write_log(cdir)}


# ---------- 状态和历史 ----------

def status_text(cdir):
    c = Context(cdir)
    active = engine.active_summary(cdir, c.g)
    lines = [f"课程：{c.meta['name']}"]
    if active:
        lines.append(f"进行中：{active['type']} {active['session']}，已答 {active['asked']} / 上限 {active['max']} 题"
                     + ("，有一道题等待作答" if active["waiting_for_answer"] else ""))
    counts = engine.status_counts(c.info)
    lines.append(" · ".join(f"{STATUS_NAMES[k]} {counts[k]}" for k in STATUS_ORDER))
    today = store.today()
    due = [n for n, i in c.info.items() if i["status"] == "known" and i["due"] and i["due"] <= today]
    weak = [n for n, i in c.info.items() if i["status"] in ("unknown", "pending")]
    lines.append(f"小测范围：薄弱/待确认 {len(weak)} 个，到期复习 {len(due)} 个")
    if c.roots:
        lines.append(f"根源缺口：{c.names([r['node'] for r in c.roots])}")
    for topic, ids in c.topics():
        lines.append(f"\n【{topic}】")
        for nid in ids:
            i = c.info[nid]
            scores = "｜".join(f"{MODE_NAMES[m]} {trend_str(engine.mode_trend(i, m))}"
                              for m in MODES if engine.mode_trend(i, m))
            due_s = f"  复习 {i['due'].isoformat()}" if i["status"] == "known" and i["due"] else ""
            lines.append(f"  {MARK[i['status']]:<4}{c.name(nid)}（{nid}）  {c.status_label(nid)}"
                         + (f"  {scores}" if scores else "") + due_s)
    return "\n".join(lines)


def history_text(cdir, node=None, limit=10):
    c = Context(cdir)
    if node:
        nid = node if node in c.g.by_id else next((n for n in c.g.by_id if c.name(n) == node), None)
        if not nid:
            raise store.UserError(f"找不到知识点：{node}")
        atts = [a for a in c.attempts if a["node"] == nid]
        i = c.info[nid]
        lines = [f"{c.name(nid)}（{nid}）：{c.status_label(nid)}，共 {len(atts)} 道题"]
        for m in MODES:
            if engine.mode_trend(i, m):
                lines.append(f"  {MODE_NAMES[m]}：{trend_str(engine.mode_trend(i, m))}")
        for a in atts:
            lines.append(f"\n[{a['ts'][:16].replace('T', ' ')}] {a['session']} {engine.SESSION_TYPES[a['type']]}"
                         f" · {MODE_NAMES[a['mode']]} · {a.get('qtype') or '—'} · {a['score']} 分"
                         + (f"（原评 {a['original_score']} 分，已改判）" if "original_score" in a else ""))
            lines.append(f"题目：{a['question']}")
            lines.append(f"回答：{a['answer']}")
            lines.append(f"评判：{a['reason']}")
            if a.get("misconception"):
                lines.append(f"误解：{a['misconception']}")
        return "\n".join(lines)
    atts = c.attempts[-limit:]
    if not atts:
        return "还没有作答记录。"
    return "\n".join(f"[{a['ts'][:16].replace('T', ' ')}] {a['session']} {c.name(a['node'])} · "
                     f"{MODE_NAMES[a['mode']]} · {a['score']} 分" + (f" · 误解：{a['misconception']}" if a.get("misconception") else "")
                     for a in atts)

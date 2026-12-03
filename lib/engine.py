"""诊断引擎：推导状态和推断、选下一题、判断何时结束、间隔重复。

状态不单独存储：每次都由 graph.json + attempts.jsonl 重新推导，所以实测结果永远优先于推断。
进行中的会话（session.json）也只存元数据，会话内的进度由本会话的作答记录重放得出。
"""
import json
import math
import os
from collections import defaultdict
from datetime import date, timedelta
from statistics import mean

from . import store
from .store import GOALS, IMP_RANK, IMPORTANCE, MODE_NAMES, MODES, UserError

INTERVALS = [1, 3, 7, 14, 30, 60]  # 复习间隔（天）：每次确定“会”往后推一级，不会/待确认则明天到期
ESTIMATE_FACTOR = {"diagnose": 0.6, "quiz": 0.8}  # 剩余候选点里预计需要实测的比例（其余靠推断）
QUESTIONS_PER_NODE = 2.2
GOOD = {"known", "inferred_known"}
BAD = {"unknown", "inferred_unknown", "pending"}
SESSION_TYPES = {"diagnose": "诊断", "quiz": "小测"}
PURPOSES = {"first": "第 1 题", "second": "第 2 题（确认）", "tiebreak": "补充题（前两题结果不一致）"}


# ---------- 存储 ----------

def _attempts_path(cdir):
    return cdir / "attempts.jsonl"


def load_attempts(cdir):
    path = _attempts_path(cdir)
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _append_attempt(cdir, rec):
    with open(_attempts_path(cdir), "a", encoding="utf-8") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def _rewrite_attempts(cdir, attempts):
    path = _attempts_path(cdir)
    tmp = path.with_suffix(".jsonl.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        for a in attempts:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")
    os.replace(tmp, path)


def load_sessions(cdir):
    return (store.read_json(cdir / "sessions.json", {"sessions": []}) or {}).get("sessions", [])


def save_sessions(cdir, sessions):
    store.write_json(cdir / "sessions.json", {"sessions": sessions})


def load_active(cdir):
    return store.read_json(cdir / "session.json")


def _save_active(cdir, sess):
    store.write_json(cdir / "session.json", sess)


def require_active(cdir):
    sess = load_active(cdir)
    if not sess:
        raise UserError("没有进行中的诊断或小测：先 session start")
    return sess


# ---------- 状态推导 ----------

def decide(scores):
    """一个会话里对同一知识点的几道题 → known / unknown / None（还需要题）。≥2 分算会。"""
    n = len(scores)
    k = sum(1 for s in scores if s >= 2)
    u = n - k
    if n >= 2 and (k == 0 or u == 0):
        return "known" if u == 0 else "unknown"
    if n >= 3 and k != u:
        return "known" if k > u else "unknown"
    return None


def derive(g, attempts):
    """每个知识点的当前状态、历史、复习日期、误解记录。"""
    runs = defaultdict(list)  # nid -> [(session, [attempt, ...]), ...] 按时间顺序
    for a in attempts:
        nid = a["node"]
        if nid not in g.by_id:
            continue
        if runs[nid] and runs[nid][-1][0] == a["session"]:
            runs[nid][-1][1].append(a)
        else:
            runs[nid].append((a["session"], [a]))

    info = {}
    for nid in g.by_id:
        history, misconceptions, stage, due = [], [], -1, None
        for sid, atts in runs.get(nid, []):
            scores = [a["score"] for a in atts]
            decision = decide(scores) or "pending"
            day = date.fromisoformat(atts[-1]["ts"][:10])
            by_mode = {}
            for a in atts:
                by_mode.setdefault(a["mode"], []).append(a["score"])
                text = a.get("misconception")
                if text and not any(m["session"] == sid and m["text"] == text for m in misconceptions):
                    misconceptions.append({"date": day.isoformat(), "session": sid, "mode": a["mode"], "text": text})
            history.append({"session": sid, "date": day.isoformat(), "decision": decision,
                            "scores": by_mode, "avg": mean(scores)})
            if decision == "known":
                stage = min(stage + 1, len(INTERVALS) - 1)
                due = day + timedelta(days=INTERVALS[stage])
            else:
                stage, due = -1, day + timedelta(days=1)
        info[nid] = {
            "status": history[-1]["decision"] if history else "untested",
            "measured": bool(history),
            "history": history,
            "due": due,
            "misconceptions": misconceptions,
            "because": [],
            "conflict": False,
        }

    known = {n for n, i in info.items() if i["status"] == "known"}
    unknown = {n for n, i in info.items() if i["status"] == "unknown"}
    for nid, i in info.items():
        if i["measured"]:
            continue
        up = sorted(g.descendants(nid) & known)  # 依赖它的点答对了 → 它推断会
        down = sorted(g.ancestors(nid) & unknown)  # 它的先修答错了 → 它推断不会
        if up and down:
            i["conflict"] = True  # 证据矛盾，当作待测
        elif up:
            i["status"], i["because"] = "inferred_known", up
        elif down:
            i["status"], i["because"] = "inferred_unknown", down
    return info


def mode_trend(node_info, mode):
    """某模式下每次会话的平均分，按时间顺序。"""
    return [mean(h["scores"][mode]) for h in node_info["history"] if mode in h["scores"]]


def status_counts(info):
    counts = dict.fromkeys(store.STATUS_NAMES, 0)
    for i in info.values():
        counts[i["status"]] += 1
    return counts


# ---------- 会话 ----------

def _replay(session_attempts):
    st = {"asked": 0, "mode_counts": dict.fromkeys(MODES, 0), "results": {}, "modes": {},
          "decided": {}, "dig": [], "last": None, "current": None}
    for a in session_attempts:
        nid = a["node"]
        st["asked"] += 1
        st["mode_counts"][a["mode"]] += 1
        st["results"].setdefault(nid, []).append(a["score"])
        st["modes"].setdefault(nid, []).append(a["mode"])
        d = decide(st["results"][nid])
        if d:
            st["decided"][nid] = d
            st["last"] = (nid, d)
            st["current"] = None
            if d == "unknown":
                st["dig"].append(nid)
        else:
            st["current"] = nid if len(st["results"][nid]) < 3 else None
    return st


def _session_attempts(attempts, sid):
    return [a for a in attempts if a["session"] == sid]


def _quiz_pool(info, today):
    weak = [n for n, i in info.items() if i["status"] == "unknown"]
    pending = [n for n, i in info.items() if i["status"] == "pending"]
    due = [n for n, i in info.items() if i["status"] == "known" and i["due"] and i["due"] <= today]
    return weak, pending, due


def _estimate(stype, st, n_candidates, max_q):
    rem_current = 0
    if st["current"]:
        n = len(st["results"][st["current"]])
        rem_current = 2 - n if n < 2 else 1
    others = math.ceil(n_candidates * ESTIMATE_FACTOR[stype])
    est = st["asked"] + rem_current + round(others * QUESTIONS_PER_NODE)
    return max(min(est, max_q), min(st["asked"] + 1, max_q))


def _scope_pool(g, info, only, today):
    """限定范围的会话：范围内除了“实测会、还没到复习时间”的点都要测（包括推断出来的点）。"""
    missing = [n for n in only if n not in g.by_id]
    if missing:
        raise UserError(f"这些知识点 id 不存在：{missing}（用 graph show --json 查 id）")
    only = list(dict.fromkeys(only))

    def settled(n):
        i = info[n]
        return i["status"] == "known" and i["due"] and i["due"] > today

    pool = [n for n in only if not settled(n)]
    skipped = [g.name(n) for n in only if settled(n)]
    breakdown = {}
    for n in pool:
        label = store.STATUS_NAMES[info[n]["status"]]
        breakdown[label] = breakdown.get(label, 0) + 1
    return only, pool, skipped, breakdown


def start(cdir, g, stype, max_q=None, only=None):
    if stype not in SESSION_TYPES:
        raise UserError(f"类型必须是 {list(SESSION_TYPES)} 之一")
    active = load_active(cdir)
    if active:
        raise UserError(f"已有进行中的{SESSION_TYPES[active['type']]} {active['id']}：说“继续”接着做，或先 session stop")
    if not g.by_id:
        raise UserError("知识点图是空的：先导入材料并确认知识点")
    settings = store.effective_settings(cdir)
    if not settings["ratio"]:
        raise UserError("还没有设置目标场景：先完成“设置”")
    max_q = max_q or settings["quiz_max_questions" if stype == "quiz" else "max_questions"]
    info = derive(g, load_attempts(cdir))
    untested = [n for n in g.by_id if info[n]["status"] == "untested"]
    pending = [n for n in g.by_id if info[n]["status"] == "pending"]
    hint, skipped = None, []
    if only:
        only, pool, skipped, breakdown = _scope_pool(g, info, only, store.today())
    elif stype == "diagnose":
        pool = untested + pending
        breakdown = {"待测": len(untested), "待确认": len(pending)}
    else:
        weak, pending, due = _quiz_pool(info, store.today())
        pool = weak + pending + due
        breakdown = {"薄弱": len(weak), "待确认": len(pending), "到期复习": len(due)}
        if untested:
            hint = f"另有 {len(untested)} 个待测知识点，小测不考，可以“开始诊断”"
    if not pool:
        res = {"started": False, "hint": hint}
        if only:
            res["reason"] = "范围内的知识点都已实测会，而且还没到复习时间"
            res["skipped"] = skipped
            return res
        if stype == "diagnose":
            res["reason"] = "所有知识点都已确定或推断，没有需要诊断的"
        else:
            res["reason"] = "没有薄弱、待确认或到期复习的知识点"
            dues = [i["due"] for i in info.values() if i["status"] == "known" and i["due"]]
            res["next_due"] = min(dues).isoformat() if dues else None
        return res

    sid = f"s{len(load_sessions(cdir)) + 1:03d}"
    sess = {
        "id": sid,
        "type": stype,
        "started": store.now(),
        "max": max_q,
        "ratio": settings["ratio"],
        "pool": pool if (stype == "quiz" or only) else None,
        "scope": only or None,
        "start_status": {n: info[n]["status"] for n in g.by_id},
        "pending": None,
    }
    _save_active(cdir, sess)
    est = _estimate(stype, _replay([]), len(pool), max_q)
    return {
        "started": True,
        "session": sid,
        "type": SESSION_TYPES[stype],
        "candidates": len(pool),
        "breakdown": breakdown,
        "estimate": est,
        "max": max_q,
        "goal": GOALS.get(settings["goal"]),
        "mode_ratio": {MODE_NAMES[m]: f"{round(r * 100)}%" for m, r in settings["ratio"].items()},
        "message": f"预计约 {est} 题（上限 {max_q} 题）",
        "hint": hint,
        **({"scope": len(only), "skipped": skipped} if only else {}),
    }


def _eligibility(g, info, sess, st):
    """返回 (本会话可测的候选集合, 单点检查函数)。"""
    blocked = set()
    for nid, d in st["decided"].items():
        if d == "known":
            up = g.ancestors(nid)
            if sess.get("scope"):  # 限定范围时，实测不会/待确认的点要重新实测，推断不会覆盖实测结果
                up = {a for a in up if info[a]["status"] not in ("unknown", "pending")}
            blocked |= up
        else:
            blocked |= g.descendants(nid)

    def ok(nid):
        return nid in g.by_id and nid not in st["results"] and nid not in blocked

    if sess["type"] == "diagnose" and not sess.get("scope"):
        base = {n for n in g.by_id if info[n]["status"] in ("untested", "pending")}
    else:  # 小测，或限定了范围
        base = set(sess["pool"]) & set(g.by_id)
    return {n for n in base if ok(n)}, ok


def _choose(g, info, sess, st):
    """按规则选下一个知识点：继续当前点 → 往下挖先修 → 往上走 → 中间层。"""
    if st["current"]:
        n = len(st["results"][st["current"]])
        elig, _ = _eligibility(g, info, sess, st)
        return st["current"], ("second" if n == 1 else "tiebreak"), "继续测同一个知识点", elig

    elig, ok = _eligibility(g, info, sess, st)

    def rank(nid):
        cover = len(g.ancestors(nid) & elig) + len(g.descendants(nid) & elig)
        return (IMP_RANK[g.by_id[nid]["importance"]], -cover, nid)

    def dig_ok(nid):
        if not ok(nid):
            return False
        if sess.get("scope"):  # 限定范围时不挖到范围外
            return nid in sess["pool"]
        if sess["type"] == "quiz" and nid in sess["pool"]:
            return True
        return info[nid]["status"] not in GOOD

    for failed in reversed(st["dig"]):
        cands = [p for p in g.prereqs(failed) if dig_ok(p)]
        if cands:
            return min(cands, key=rank), "first", f"往下挖：{g.name(failed)} 答错，测它的直接先修", elig

    if st["last"] and st["last"][1] == "known":
        last = st["last"][0]
        cands = [c for c in g.children[last] if c in elig]
        if cands:
            return min(cands, key=rank), "first", f"往上走：{g.name(last)} 已会，测依赖它的知识点", elig

    if elig:
        layers = g.layers()
        spread = [layers[n] for n in elig]
        mid = (min(spread) + max(spread)) / 2  # 剩余待测点所跨层级的中点
        best = min(elig, key=lambda n: (abs(layers[n] - mid),) + rank(n))
        return best, "first", "从剩余待测知识点的中间层选", elig
    return None, None, None, elig


def _choose_mode(g, nid, st, ratio):
    allowed = ["closed"] if g.by_id[nid]["importance"] == "aware" else MODES
    n = st["asked"] + 1
    return max(allowed, key=lambda m: (ratio.get(m, 0) * n - st["mode_counts"][m], ratio.get(m, 0)))


def next_question(cdir, g):
    sess = require_active(cdir)
    if sess.get("pending"):
        return {**sess["pending"]["payload"], "repeat": True,
                "note": "上一题还没有记录结果：先 session record（或重新出这道题）"}
    attempts = load_attempts(cdir)
    st = _replay(_session_attempts(attempts, sess["id"]))
    if st["asked"] >= sess["max"]:
        return finalize(cdir, g, sess, "达到题数上限")
    info = derive(g, attempts)
    target, purpose, why, elig = _choose(g, info, sess, st)
    if not target:
        if sess.get("scope"):
            reason = "指定范围内的知识点都已测完"
        else:
            reason = "所有知识点都已确定或推断" if sess["type"] == "diagnose" else "小测范围内的知识点都已测完"
        return finalize(cdir, g, sess, reason)

    mode = _choose_mode(g, target, st, sess["ratio"])
    warmup = sess["type"] == "diagnose" and st["asked"] == 0
    est = _estimate(sess["type"], st, len(elig), sess["max"])
    node = g.by_id[target]
    earlier = [h for h in info[target]["history"] if h["session"] != sess["id"]]
    payload = {
        "done": False,
        "session": sess["id"],
        "type": SESSION_TYPES[sess["type"]],
        "progress": f"第 {st['asked'] + 1} / 约 {est} 题",
        "question_no": st["asked"] + 1,
        "estimate": est,
        "max": sess["max"],
        "node": {
            "id": target,
            "name": node["name"],
            "desc": node.get("desc", ""),
            "importance": node["importance"],
            "importance_label": IMPORTANCE[node["importance"]],
            "topic": node.get("topic", ""),
            "prereqs": [g.name(p) for p in g.prereqs(target)],
        },
        "mode": mode,
        "mode_label": MODE_NAMES[mode],
        "difficulty": "easy" if warmup else "normal",
        "warmup": warmup,
        "nth_on_node": len(st["results"].get(target, [])) + 1,
        "purpose": PURPOSES[purpose],
        "why": why,
        "modes_used_on_node": [MODE_NAMES[m] for m in st["modes"].get(target, [])],
        "tested_in_earlier_sessions": len(earlier),
    }
    sess["pending"] = {"node": target, "mode": mode, "difficulty": payload["difficulty"],
                       "warmup": warmup, "nth": payload["nth_on_node"], "payload": payload}
    _save_active(cdir, sess)
    return payload


def _check_score(score):
    if not isinstance(score, int) or isinstance(score, bool) or not 0 <= score <= 3:
        raise UserError("score 必须是 0–3 的整数")


def record(cdir, g, payload):
    sess = require_active(cdir)
    pend = sess.get("pending")
    if not pend:
        raise UserError("没有待记录的题：先 session next")
    if not isinstance(payload, dict):
        raise UserError("输入应为 JSON 对象")
    node = payload.get("node", pend["node"])
    if node != pend["node"]:
        raise UserError(f"这道题是关于 {pend['node']} 的，不是 {node}")
    _check_score(payload.get("score"))
    for k in ("question", "answer", "reason"):
        if not isinstance(payload.get(k), str) or not payload[k].strip():
            raise UserError(f"缺少 {k}")
    rubric = payload.get("rubric", [])
    if isinstance(rubric, str):
        rubric = [rubric]

    attempts = load_attempts(cdir)
    before = derive(g, attempts)
    rec = {
        "ts": store.now(),
        "session": sess["id"],
        "type": sess["type"],
        "node": node,
        "mode": pend["mode"],
        "difficulty": pend["difficulty"],
        "warmup": pend["warmup"],
        "nth": pend["nth"],
        "qtype": payload.get("qtype", ""),
        "question": payload["question"],
        "answer": payload["answer"],
        "rubric": rubric,
        "score": payload["score"],
        "reason": payload["reason"],
        "misconception": (payload.get("misconception") or "").strip() or None,
    }
    _append_attempt(cdir, rec)
    attempts.append(rec)
    sess["pending"] = None
    _save_active(cdir, sess)

    st = _replay(_session_attempts(attempts, sess["id"]))
    after = derive(g, attempts)
    n = len(st["results"][node])
    decision = st["decided"].get(node)
    if decision:
        verdict = "确定：会" if decision == "known" else "确定：不会"
    else:
        verdict = "前两题结果不一致，标为待确认，需要补一道题" if n == 2 else "还需要一道题确认"
    inferred = [
        {"node": g.name(nid), "from": store.STATUS_NAMES[before[nid]["status"]],
         "to": store.STATUS_NAMES[after[nid]["status"]]}
        for nid in g.by_id
        if nid != node and before[nid]["status"] != after[nid]["status"]
    ]
    return {
        "recorded": True,
        "node": g.name(node),
        "score": rec["score"],
        "correct": rec["score"] >= 2,
        "questions_on_node": n,
        "verdict": verdict,
        "inference_changes": inferred,
        "asked": st["asked"],
        "max": sess["max"],
    }


def regrade(cdir, g, payload):
    """修改本会话最后一题的评分（比如学习者对评判有异议）。"""
    sess = require_active(cdir)
    attempts = load_attempts(cdir)
    idx = next((i for i in range(len(attempts) - 1, -1, -1) if attempts[i]["session"] == sess["id"]), None)
    if idx is None:
        raise UserError("本会话还没有作答记录")
    if not isinstance(payload, dict) or "score" not in payload:
        raise UserError('输入应为 {"score": 0-3, "reason": "...", "misconception": "..."}')
    _check_score(payload["score"])
    a = attempts[idx]
    old = a["score"]
    a.setdefault("original_score", old)
    a["score"] = payload["score"]
    for k in ("reason", "rubric"):
        if k in payload:
            a[k] = payload[k]
    if "misconception" in payload:
        a["misconception"] = (payload["misconception"] or "").strip() or None
    a["regraded_at"] = store.now()
    _rewrite_attempts(cdir, attempts)
    sess["pending"] = None
    _save_active(cdir, sess)
    st = _replay(_session_attempts(attempts, sess["id"]))
    return {"regraded": True, "node": g.name(a["node"]), "old_score": old, "new_score": a["score"],
            "decision": st["decided"].get(a["node"]),
            "note": "已清除已出的下一题，请重新调用 session next（下一个知识点可能会变）"}


def stop(cdir, g):
    return finalize(cdir, g, require_active(cdir), "手动结束")


def change_kind(before, after):
    if before == "untested":
        return "new"
    if before in BAD and after in GOOD:
        return "up"
    if before in GOOD and after in BAD:
        return "down"
    return "other"


def finalize(cdir, g, sess, reason):
    """结束会话：写入 sessions.json，返回本次小结。学习日志由调用方重新生成。"""
    attempts = load_attempts(cdir)
    s_atts = _session_attempts(attempts, sess["id"])
    (cdir / "session.json").unlink(missing_ok=True)
    if not s_atts:
        return {"done": True, "recorded": False, "session": sess["id"], "reason": reason,
                "message": "这次没有作答，不保存记录"}
    st = _replay(s_atts)
    info = derive(g, attempts)
    start_status = sess.get("start_status", {})
    changes = [
        {"node": nid, "from": start_status.get(nid, "untested"), "to": info[nid]["status"]}
        for nid in g.by_id
        if start_status.get(nid, "untested") != info[nid]["status"]
    ]
    tested = {nid: {"scores": st["results"][nid], "modes": st["modes"][nid],
                    "decision": st["decided"].get(nid, "pending")} for nid in st["results"]}
    sessions = load_sessions(cdir)
    sessions.append({
        "id": sess["id"],
        "type": sess["type"],
        "started": sess["started"],
        "ended": store.now(),
        "reason": reason,
        "asked": st["asked"],
        "max": sess["max"],
        "tested": tested,
        "scope": sess.get("scope"),
        "changes": changes,
        "counts_after": status_counts(info),
        "note": None,
    })
    save_sessions(cdir, sessions)

    def names(kind):
        return [g.name(c["node"]) for c in changes if change_kind(c["from"], c["to"]) == kind]

    dues = [i["due"] for i in info.values() if i["status"] == "known" and i["due"]]
    return {
        "done": True,
        "recorded": True,
        "session": sess["id"],
        "reason": reason,
        "asked": st["asked"],
        "summary": {
            "measured_known": [g.name(n) for n, t in tested.items() if t["decision"] == "known"],
            "measured_unknown": [g.name(n) for n, t in tested.items() if t["decision"] == "unknown"],
            "pending": [g.name(n) for n, t in tested.items() if t["decision"] == "pending"],
            "improved": names("up"),
            "declined": names("down"),
            "newly_determined": len(names("new")),
            "counts_now": {store.STATUS_NAMES[k]: v for k, v in status_counts(info).items()},
            "untested_left": sum(1 for i in info.values() if i["status"] == "untested"),
            "next_review": min(dues).isoformat() if dues else None,
        },
    }


def active_summary(cdir, g):
    sess = load_active(cdir)
    if not sess:
        return None
    st = _replay(_session_attempts(load_attempts(cdir), sess["id"]))
    return {"session": sess["id"], "type": SESSION_TYPES[sess["type"]], "started": sess["started"],
            "asked": st["asked"], "max": sess["max"],
            "scope": [g.name(n) for n in sess["scope"] if n in g.by_id] if sess.get("scope") else None,
            "waiting_for_answer": bool(sess.get("pending")),
            "pending_node": g.name(sess["pending"]["node"]) if sess.get("pending") else None}

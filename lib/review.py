"""材料审校：记录可能的错误、符号表、未说明的前提假设，生成《勘误和符号说明》。

Claude 逐页阅读材料并判断；这里负责编号、合并符号表、记录审到第几页、生成文档。
"""
import re

from . import extract, store
from .store import UserError

KINDS = ("课件", "教材", "其他")
CATEGORIES = ("笔误", "维度不一致", "符号冲突", "推导问题", "其他")
CONFIDENCE = ("确定", "可能", "存疑")
STATUS = {"open": "未处理", "confirmed": "已确认是错误", "rejected": "已排除"}
STATUS_ALIASES = {"已确认": "confirmed", "已排除": "rejected", "未处理": "open"}
DOC_NAME = "勘误和符号说明.md"
BATCH = 20  # 每次读多少页后提交一次


def _path(cdir):
    return cdir / "review.json"


def load(cdir):
    data = store.read_json(_path(cdir)) or {}
    for k, v in (("sources", {}), ("errata", []), ("assumptions", []), ("symbols", []), ("archived", []),
                 ("counters", {"E": 0, "A": 0})):
        data.setdefault(k, v)
    return data


def _save(cdir, data):
    store.write_json(_path(cdir), data)


# ---------- 审校进度 ----------

def _merge_ranges(ranges):
    out = []
    for a, b in sorted(ranges):
        if out and a <= out[-1][1] + 1:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return out


def _next_page(ranges, total):
    p = 1
    for a, b in ranges:
        if a > p:
            break
        p = max(p, b + 1)
    return p if total is None or p <= total else None


def _ranges_text(ranges):
    return "、".join(f"{a}–{b}" if a != b else str(a) for a, b in ranges) or "—"


def _covered(ranges):
    return sum(b - a + 1 for a, b in ranges)


def _cached_pages(cdir, rel):
    """不触发转换，只读已有 PDF 的页数。"""
    if rel.lower().endswith(".pdf"):
        path = cdir / "materials" / rel
    else:
        path = cdir / "extracted" / (rel.replace("/", "__") + ".pdf")
    try:
        return extract.pdf_pages(path) if path.exists() else None
    except Exception:
        return None


def _fresh(src, m):
    return not src or src["sha1"] != m["sha1"] or src.get("redo")


def prepare(cdir, files=None, redo=False):
    scan = extract.scan(cdir)
    manifest = extract.load_manifest(cdir)["files"]
    data = load(cdir)
    warnings = list(scan["warnings"])
    if files:
        targets = []
        for f in files:
            rel = f if f in manifest else next((r for r in manifest if r.split("/")[-1] == f), None)
            if not rel:
                raise UserError(f"找不到材料：{f}（应为 materials/ 里的文件名）")
            targets.append(rel)
    else:
        targets = [r for r, m in manifest.items()
                   if _fresh(data["sources"].get(r), m) or not data["sources"][r].get("done")]
    if redo:
        for rel in targets:
            if rel in data["sources"]:
                data["sources"][rel]["redo"] = True
    pdfs, w = extract.ensure_pdfs(cdir, targets)
    warnings += w
    out = []
    for rel in targets:
        m, src = manifest[rel], data["sources"].get(rel)
        pdf, pages = pdfs[rel]
        fresh = _fresh(src, m)
        ranges = [] if fresh else src["ranges"]
        if not src:
            state = "新材料"
        elif src["sha1"] != m["sha1"]:
            state = "文件已更新，从头审校"
        elif src.get("redo"):
            state = "重新审校"
        else:
            state = "已审校完" if src.get("done") else "接着上次"
        done = bool(src and not fresh and src.get("done"))
        out.append({
            "file": rel,
            "kind": (src or {}).get("kind") or ("课件" if rel.lower().endswith(".pptx") else None),
            "status": state,
            "read_mode": "pdf" if pdf else "text",
            "read_path": str(pdf) if pdf else str(cdir / m["text"]),
            "pages": pages,
            "reviewed_pages": _ranges_text(ranges),
            "next_page": None if done else _next_page(ranges, pages),
            "remaining_pages": None if pages is None else (0 if done else pages - _covered(ranges)),
        })
    _save(cdir, data)
    known = [{"key": s["key"], "name": s["name"], "symbols": sorted({n["symbol"] for n in s["notations"]})}
             for s in data["symbols"]]
    return {"targets": out, "batch_pages": BATCH, "warnings": warnings, "known_symbols": known,
            "existing": {"errata": len(data["errata"]), "assumptions": len(data["assumptions"])}}


# ---------- 提交审校结果 ----------

def _req(entry, keys, what):
    if not isinstance(entry, dict):
        raise UserError(f"{what}应为 JSON 对象")
    for k in keys:
        if not isinstance(entry.get(k), str) or not entry[k].strip():
            raise UserError(f"{what}缺少 {k}")


def _clean(entry, keys):
    return {k: (entry.get(k) or "").strip() if isinstance(entry.get(k), str) else "" for k in keys}


def _archive_file(data, rel):
    moved = [e for e in data["errata"] + data["assumptions"] if e["file"] == rel]
    for e in moved:
        data["archived"].append({**e, "archived_at": store.now()})
    data["errata"] = [e for e in data["errata"] if e["file"] != rel]
    data["assumptions"] = [e for e in data["assumptions"] if e["file"] != rel]
    for s in data["symbols"]:
        s["notations"] = [n for n in s["notations"] if n["file"] != rel]
    data["symbols"] = [s for s in data["symbols"] if s["notations"]]
    return len(moved)


def add(cdir, payload):
    if not isinstance(payload, dict):
        raise UserError("输入应为 JSON 对象")
    manifest = extract.load_manifest(cdir)["files"]
    rel = payload.get("file")
    if rel not in manifest:
        raise UserError("file 必须是 review prepare 列出的文件名")
    data = load(cdir)
    m, src = manifest[rel], data["sources"].get(rel)
    kind = payload.get("kind") or (src or {}).get("kind")
    if kind not in KINDS:
        raise UserError(f"kind 必须是 {KINDS} 之一")

    # 先全部校验，再写入
    errata = []
    for i, e in enumerate(payload.get("errata", [])):
        _req(e, ("location", "category", "original", "explanation", "confidence"), f"第 {i + 1} 条勘误")
        if e["category"] not in CATEGORIES:
            raise UserError(f"第 {i + 1} 条勘误的 category 必须是 {CATEGORIES} 之一")
        if e["confidence"] not in CONFIDENCE:
            raise UserError(f"第 {i + 1} 条勘误的 confidence 必须是 {CONFIDENCE} 之一")
        errata.append(_clean(e, ("location", "category", "original", "suggested", "explanation", "confidence")))
    assumptions = []
    for i, a in enumerate(payload.get("assumptions", [])):
        _req(a, ("location", "statement", "confidence"), f"第 {i + 1} 条假设")
        if a["confidence"] not in CONFIDENCE:
            raise UserError(f"第 {i + 1} 条假设的 confidence 必须是 {CONFIDENCE} 之一")
        assumptions.append(_clean(a, ("location", "statement", "where_used", "confidence")))
    keys = {s["key"] for s in data["symbols"]}
    symbols = []
    for i, s in enumerate(payload.get("symbols", [])):
        _req(s, ("key", "symbol", "location"), f"第 {i + 1} 个符号")
        if s["key"] not in keys and not all(isinstance(s.get(k), str) and s[k].strip() for k in ("name", "meaning")):
            raise UserError(f"第 {i + 1} 个符号 {s['key']} 是新概念，需要 name 和 meaning")
        keys.add(s["key"])
        symbols.append(_clean(s, ("key", "name", "symbol", "meaning", "shape", "location", "note")))
    total = _cached_pages(cdir, rel)
    pr = payload.get("pages")
    if pr is not None:
        if (not isinstance(pr, list) or len(pr) != 2 or not all(isinstance(x, int) for x in pr)
                or not 1 <= pr[0] <= pr[1] or (total and pr[1] > total)):
            raise UserError(f"pages 应为 [起始页, 结束页]" + (f"，范围 1–{total}" if total else ""))

    warnings = []
    if _fresh(src, m):
        if src:
            n = _archive_file(data, rel)
            if n:
                warnings.append(f"{rel} 旧的 {n} 条记录已归档（文件更新或重新审校）")
        src = data["sources"][rel] = {"sha1": m["sha1"], "ranges": [], "done": False}
    src.pop("redo", None)
    src["kind"] = kind
    src["pages"] = total
    if pr is not None:
        src["ranges"] = _merge_ranges(src["ranges"] + [list(pr)])
    if payload.get("done") is not None:
        src["done"] = bool(payload["done"])
    else:
        src["done"] = total is not None and _next_page(src["ranges"], total) is None
    src["updated"] = store.now()

    added_e, added_a = [], []
    seen = {(e["file"], e["location"], e["original"]) for e in data["errata"]}
    for e in errata:
        if (rel, e["location"], e["original"]) in seen:
            warnings.append(f"重复的勘误已跳过：{e['location']} {e['original']}")
            continue
        data["counters"]["E"] += 1
        eid = f"E{data['counters']['E']:03d}"
        data["errata"].append({"id": eid, "file": rel, "kind": kind, **e, "status": "open", "resolution": "",
                               "added": store.today().isoformat()})
        added_e.append(eid)
    for a in assumptions:
        data["counters"]["A"] += 1
        aid = f"A{data['counters']['A']:03d}"
        data["assumptions"].append({"id": aid, "file": rel, "kind": kind, **a, "status": "open", "resolution": "",
                                    "added": store.today().isoformat()})
        added_a.append(aid)

    by_key = {s["key"]: s for s in data["symbols"]}
    new_concepts = new_notations = 0
    for s in symbols:
        c = by_key.get(s["key"])
        if not c:
            c = {"key": s["key"], "name": s["name"], "meaning": s["meaning"], "shape": s["shape"], "note": s["note"],
                 "notations": []}
            data["symbols"].append(c)
            by_key[s["key"]] = c
            new_concepts += 1
        else:
            for f in ("meaning", "shape"):
                if s[f] and c[f] and s[f] != c[f]:
                    warnings.append(f"{c['name']}（{s['key']}）的 {f} 和已有记录不同：已有“{c[f]}”，这次“{s[f]}”。"
                                    "如果是材料前后不一致，请记一条勘误")
            for f in ("name", "meaning", "shape", "note"):
                if s[f] and not c[f]:
                    c[f] = s[f]
        if not any(n["symbol"] == s["symbol"] and n["file"] == rel for n in c["notations"]):
            c["notations"].append({"symbol": s["symbol"], "file": rel, "kind": kind, "location": s["location"]})
            new_notations += 1

    clash = {}
    for c in data["symbols"]:
        for n in c["notations"]:
            if n["file"] == rel:
                clash.setdefault(n["symbol"], set()).add(c["name"])
    for sym, names in clash.items():
        if len(names) > 1:
            warnings.append(f"{rel} 里 {sym} 表示了多个概念：{'、'.join(sorted(names))}。如果是符号冲突，请记一条勘误")

    _save(cdir, data)
    doc = render(cdir)
    to_confirm = sum(1 for e in data["errata"] + data["assumptions"] if e["confidence"] == "存疑" and e["status"] == "open")
    return {
        "saved": True,
        "added": {"errata": added_e, "assumptions": added_a, "new_concepts": new_concepts, "new_notations": new_notations},
        "progress": {"file": rel, "reviewed_pages": _ranges_text(src["ranges"]), "pages": total, "done": src["done"],
                     "next_page": None if src["done"] else _next_page(src["ranges"], total)},
        "to_confirm_with_ta": to_confirm,
        "warnings": warnings,
        "doc": doc,
    }


def resolve(cdir, payload):
    if not isinstance(payload, dict) or not payload.get("id"):
        raise UserError('输入应为 {"id": "E003", "status": "confirmed | rejected | open", "note": "助教的说法"}')
    status = STATUS_ALIASES.get(payload.get("status"), payload.get("status"))
    if status not in STATUS:
        raise UserError(f"status 必须是 {list(STATUS)} 之一（或 已确认 / 已排除 / 未处理）")
    data = load(cdir)
    entry = next((e for e in data["errata"] + data["assumptions"] if e["id"] == payload["id"]), None)
    if not entry:
        raise UserError(f"找不到条目 {payload['id']}")
    entry["status"] = status
    entry["resolution"] = (payload.get("note") or "").strip()
    entry["resolved"] = store.today().isoformat()
    _save(cdir, data)
    return {"resolved": entry["id"], "status": STATUS[status], "doc": render(cdir)}


def show(cdir):
    data = load(cdir)
    return {
        "sources": {rel: {"kind": s.get("kind"), "pages": s.get("pages"), "reviewed_pages": _ranges_text(s["ranges"]),
                          "done": s.get("done")} for rel, s in data["sources"].items()},
        "symbols": [{"key": s["key"], "name": s["name"], "meaning": s["meaning"], "shape": s["shape"],
                     "notations": [f"{n['symbol']}（{n['file']} {n['location']}）" for n in s["notations"]]}
                    for s in data["symbols"]],
        "errata": [{"id": e["id"], "file": e["file"], "location": e["location"], "category": e["category"],
                    "confidence": e["confidence"], "status": STATUS[e["status"]], "original": e["original"]}
                   for e in data["errata"]],
        "assumptions": [{"id": a["id"], "file": a["file"], "location": a["location"], "statement": a["statement"],
                         "confidence": a["confidence"], "status": STATUS[a["status"]]} for a in data["assumptions"]],
    }


# ---------- 生成文档 ----------

def _cell(s):
    return (s or "—").replace("|", "\\|").replace("\n", "<br>")


def _sym(s):
    s = s.strip()
    return s if s.startswith("$") else f"${s}$"


def _page_key(location):
    m = re.search(r"\d+", location or "")
    return int(m.group()) if m else 10 ** 9


def _status_cell(e):
    if e["status"] == "open":
        return "需向助教确认" if e["confidence"] == "存疑" else "—"
    return STATUS[e["status"]] + (f"：{e['resolution']}" if e["resolution"] else "")


def render(cdir):
    data = load(cdir)
    meta = store.course_meta(cdir)
    order = list(data["sources"])
    rank = {rel: i for i, rel in enumerate(order)}
    out = []
    w = out.append
    w(f"# 勘误和符号说明：{meta['name']}\n")
    w(f"更新时间：{store.now()[:16].replace('T', ' ')}\n")
    if data["sources"]:
        w("| 材料 | 类型 | 页数 | 已审校的页 | 状态 |")
        w("|---|---|---|---|---|")
        for rel, s in data["sources"].items():
            w(f"| {_cell(rel)} | {s.get('kind') or '—'} | {s.get('pages') or '—'} | {_ranges_text(s['ranges'])} | "
              f"{'已读完' if s.get('done') else '未读完'} |")
        w("")
    w("> 说明：本文档由 AI 逐页阅读课程材料后整理，用来学习时对照，本身也可能有误判。\n"
      "> - 把握程度：**确定** = 可以直接验证（比如维度算不通、算术错误）；**可能** = 大概率有问题，但换一种约定也许说得通；"
      "**存疑** = 拿不准，需要向助教确认。\n"
      "> - 页码是文件里的页序（幻灯片序号或 PDF 页码）；教材的印刷页码不同时会在括号里注明。\n")

    pending = sorted((e for e in data["errata"] + data["assumptions"] if e["confidence"] == "存疑" and e["status"] == "open"),
                     key=lambda e: (rank.get(e["file"], 0), _page_key(e["location"])))
    w(f"## 需要向助教确认（{len(pending)} 条）\n")
    if pending:
        for e in pending:
            if e["id"].startswith("E"):
                text = f"{e['original']}。{e['explanation']}" + (f"（我的建议：{e['suggested']}）" if e["suggested"] else "")
            else:
                text = f"材料似乎默认：{e['statement']}" + (f"（用在：{e['where_used']}）" if e["where_used"] else "")
            w(f"- **{e['id']}**｜{e['file']} {e['location']}｜{text}")
        w("")
    else:
        w("目前没有。\n")

    def by_file(entries):
        groups = {}
        for e in entries:
            groups.setdefault(e["file"], []).append(e)
        for rel in sorted(groups, key=lambda r: rank.get(r, 0)):
            yield rel, sorted(groups[rel], key=lambda e: _page_key(e["location"]))

    w("## 1. 可能的错误\n")
    if data["errata"]:
        counts = {c: sum(1 for e in data["errata"] if e["confidence"] == c) for c in CONFIDENCE}
        w("共 " + " · ".join(f"{c} {n} 条" for c, n in counts.items()) + "\n")
        for rel, entries in by_file(data["errata"]):
            w(f"### {rel}（{data['sources'].get(rel, {}).get('kind') or '材料'}）\n")
            w("| 编号 | 位置 | 类型 | 原文写法 | 建议的正确写法 | 说明 | 把握 | 状态 |")
            w("|---|---|---|---|---|---|---|---|")
            for e in entries:
                w(f"| {e['id']} | {_cell(e['location'])} | {e['category']} | {_cell(e['original'])} | "
                  f"{_cell(e['suggested'])} | {_cell(e['explanation'])} | {e['confidence']} | {_cell(_status_cell(e))} |")
            w("")
    else:
        w("目前没有发现。\n")

    w("## 2. 符号表\n")
    if data["symbols"]:
        def first(c):
            n = min(c["notations"], key=lambda n: (rank.get(n["file"], 0), _page_key(n["location"])))
            return rank.get(n["file"], 0), _page_key(n["location"])

        concepts = sorted(data["symbols"], key=first)
        w("按首次出现的顺序排列。同一个概念在不同材料里的写法列在同一行。\n")
        w("| 概念 | 写法（出现位置） | 含义 | 维度 / 取值 |")
        w("|---|---|---|---|")
        for c in concepts:
            notes = sorted(c["notations"], key=lambda n: (rank.get(n["file"], 0), _page_key(n["location"])))
            where = "<br>".join(f"{_sym(n['symbol'])} — {n['file']} {n['location']}" for n in notes)
            meaning = c["meaning"] + (f"（{c['note']}）" if c["note"] else "")
            w(f"| {_cell(c['name'])} | {_cell(where)} | {_cell(meaning)} | {_cell(c['shape'])} |")
        w("")

        kinds = [k for k in KINDS if any(n["kind"] == k for c in concepts for n in c["notations"])]
        diff = [c for c in concepts if len({n["kind"] for n in c["notations"]}) > 1
                and len({n["symbol"] for n in c["notations"]}) > 1]
        w("### 不同材料之间的写法对照\n")
        if diff:
            w("| 概念 | " + " | ".join(kinds) + " |")
            w("|---|" + "---|" * len(kinds))
            for c in diff:
                cells = []
                for k in kinds:
                    syms = list(dict.fromkeys(_sym(n["symbol"]) for n in c["notations"] if n["kind"] == k))
                    cells.append("、".join(syms) or "—")
                w(f"| {_cell(c['name'])} | " + " | ".join(_cell(x) for x in cells) + " |")
            w("")
        else:
            w("目前没有写法不同的概念。\n")

        uses = {}
        for c in concepts:
            for n in c["notations"]:
                uses.setdefault(n["symbol"], []).append((c, n))
        multi = {s: lst for s, lst in uses.items() if len({c["key"] for c, _ in lst}) > 1}
        if multi:
            w("### 同一写法表示多个概念\n")
            w("| 写法 | 表示的概念（位置） |")
            w("|---|---|")
            for s, lst in multi.items():
                where = "<br>".join(f"{c['name']} — {n['file']} {n['location']}" for c, n in lst)
                w(f"| {_cell(_sym(s))} | {_cell(where)} |")
            w("")
    else:
        w("还没有记录。\n")

    w("## 3. 未说明的前提假设\n")
    if data["assumptions"]:
        for rel, entries in by_file(data["assumptions"]):
            w(f"### {rel}（{data['sources'].get(rel, {}).get('kind') or '材料'}）\n")
            w("| 编号 | 位置 | 默认的假设 | 用在哪里 | 把握 | 状态 |")
            w("|---|---|---|---|---|---|")
            for a in entries:
                w(f"| {a['id']} | {_cell(a['location'])} | {_cell(a['statement'])} | {_cell(a['where_used'])} | "
                  f"{a['confidence']} | {_cell(_status_cell(a))} |")
            w("")
    else:
        w("目前没有记录。\n")

    path = cdir / DOC_NAME
    path.write_text("\n".join(out), encoding="utf-8")
    return str(path)

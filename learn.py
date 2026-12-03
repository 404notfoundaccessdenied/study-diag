#!/usr/bin/env python3
"""个人学习诊断工具的命令行入口。在项目根目录运行：.venv/bin/python learn.py <命令>

大部分命令输出 JSON；graph show / status / history 输出可读文字。
长文本输入（设置、知识点、作答记录）通过 stdin 传 JSON，或用 --file 指定文件。
"""
import argparse
import json
import sys

from lib import engine, extract, graph, report, review, store, viz
from lib.store import UserError


def cmd_profile(args):
    if args.action == "show":
        p = store.load_profile()
        return {"profile": p, "missing": store.profile_missing(p), "fields": store.PROFILE_FIELDS,
                "goals": store.GOALS, "default_ratios": store.DEFAULT_RATIOS}
    p = store.set_profile(store.read_input_json(args.file))
    return {"saved": True, "profile": p, "missing": store.profile_missing(p)}


def cmd_course(args):
    if args.action in ("new", "use") and not args.name:
        raise UserError("需要课程名称")
    if args.action == "new":
        cdir = store.new_course(args.name)
        return {"created": True, "course": store.course_meta(cdir)["name"], "dir": str(cdir),
                "materials_dir": str(cdir / "materials"), "current": True}
    if args.action == "list":
        cur = store.current_slug()
        return [{"name": store.course_meta(d)["name"], "slug": d.name, "current": d.name == cur,
                 "nodes": len(graph.load(d)), "sessions": len(engine.load_sessions(d))}
                for d in store.all_courses()]
    if args.action == "use":
        cdir = store.find_course(args.name)
        if not cdir:
            raise UserError(f"找不到课程：{args.name}")
        store.set_current(cdir.name)
        return {"current": store.course_meta(cdir)["name"], "dir": str(cdir)}
    cdir = store.resolve_course(args.course)
    if args.action == "set":
        store.set_course(cdir, store.read_input_json(args.file))
    return {"course": store.course_meta(cdir), "dir": str(cdir), "effective": store.effective_settings(cdir)}


def cmd_materials(args):
    cdir = store.resolve_course(args.course)
    if args.action == "scan":
        return extract.scan(cdir)
    return extract.listing(cdir)


def cmd_graph(args):
    cdir = store.resolve_course(args.course)
    if args.action == "show":
        nodes = graph.load(cdir)
        return {"nodes": nodes} if args.json else graph.preview(nodes)
    payload = store.read_input_json(args.file)
    if args.action == "merge" and engine.load_active(cdir):
        raise UserError("有进行中的诊断或小测，结束后再修改知识点图")
    nodes, rep = graph.merge(graph.load(cdir), payload)
    ok = not rep["errors"]
    if args.action == "check":
        marks = {**{n: "[新增] " for n in rep["added"]}, **{n: "[修改] " for n in rep["updated"]}}
        return {"ok": ok, **rep, "preview": graph.preview(nodes, marks) if ok else None}, 0 if ok else 1
    if not ok:
        return {"saved": False, **rep}, 1
    graph.save(cdir, nodes)
    warnings = rep["warnings"] + extract.mark_processed(cdir, payload.get("materials", []))
    return {"saved": True, "added": len(rep["added"]), "updated": len(rep["updated"]),
            "removed": len(rep["removed"]), "total": len(nodes), "warnings": warnings}


def _after_finish(cdir, res):
    """会话结束后自动更新学习日志和状态图。"""
    if res.get("done") and res.get("recorded"):
        res["log"] = report.write_log(cdir)
        res["graph_html"] = viz.build(cdir)
    return res


def cmd_session(args):
    cdir = store.resolve_course(args.course)
    g = graph.Graph(graph.load(cdir))
    if args.action == "start":
        if not args.kind:
            raise UserError("需要类型：diagnose（诊断）或 quiz（小测）")
        only = [s.strip() for s in (args.only or "").split(",") if s.strip()]
        return engine.start(cdir, g, args.kind, args.max, only or None)
    if args.action == "next":
        return _after_finish(cdir, engine.next_question(cdir, g))
    if args.action == "record":
        return engine.record(cdir, g, store.read_input_json(args.file))
    if args.action == "regrade":
        return engine.regrade(cdir, g, store.read_input_json(args.file))
    if args.action == "stop":
        return _after_finish(cdir, engine.stop(cdir, g))
    return engine.active_summary(cdir, g) or {"active": False}


def cmd_status(args):
    return report.status_text(store.resolve_course(args.course))


def cmd_history(args):
    return report.history_text(store.resolve_course(args.course), args.node, args.limit)


def cmd_log(args):
    cdir = store.resolve_course(args.course)
    if args.action == "note":
        return report.add_note(cdir, args.session, store.read_input(args.file))
    return {"log": report.write_log(cdir)}


def cmd_report(args):
    cdir = store.resolve_course(args.course)
    if args.action == "data":
        return report.report_data(cdir)
    res = report.build_profile(cdir)
    res["log"] = report.write_log(cdir)
    res["graph_html"] = viz.build(cdir)
    return res


def cmd_viz(args):
    return {"graph_html": viz.build(store.resolve_course(args.course))}


def cmd_review(args):
    cdir = store.resolve_course(args.course)
    if args.action == "prepare":
        return review.prepare(cdir, args.files, args.redo)
    if args.action == "add":
        return review.add(cdir, store.read_input_json(args.file))
    if args.action == "resolve":
        return review.resolve(cdir, store.read_input_json(args.file))
    if args.action == "show":
        return review.show(cdir)
    return {"doc": review.render(cdir)}


def cmd_statusline(args):
    """Claude Code 底部状态栏：当前课程、进行中的测试、到期复习数。出错时也只输出一行提示。"""
    tail = "/sd-guide 看全部指令"
    try:
        cdir = store.find_course(store.current_slug() or "")
        if not cdir:
            return f"学习诊断 · 还没有课程，/sd-course 课程名 新建 · {tail}"
        parts = [f"学习诊断 · {store.course_meta(cdir)['name']}"]
        sess = engine.load_active(cdir)
        if sess:
            asked = sum(1 for a in engine.load_attempts(cdir) if a["session"] == sess["id"])
            parts.append(f"{engine.SESSION_TYPES[sess['type']]}没做完（已答 {asked} 题），/sd-go 继续")
        else:
            g = graph.Graph(graph.load(cdir))
            info = engine.derive(g, engine.load_attempts(cdir))
            today = store.today()
            due = sum(1 for i in info.values() if i["status"] == "known" and i["due"] and i["due"] <= today)
            weak = sum(1 for i in info.values() if i["status"] in ("unknown", "pending"))
            untested = sum(1 for i in info.values() if i["status"] == "untested")
            if due or weak:
                parts.append(f"小测范围：到期 {due} 个、薄弱 {weak} 个")
            if untested:
                parts.append(f"待测 {untested} 个")
        return " · ".join(parts + [tail])
    except Exception:
        return f"学习诊断 · {tail}"


def build_parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--course", "-c", help="课程名（默认是当前课程）")
    common.add_argument("--file", "-f", help="从文件读取输入（默认读 stdin）")
    p = argparse.ArgumentParser(prog="learn.py", description="个人学习诊断工具")
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("profile", parents=[common], help="学习者设置")
    s.add_argument("action", choices=["show", "set"])
    s.set_defaults(func=cmd_profile)

    s = sub.add_parser("course", parents=[common], help="课程管理")
    s.add_argument("action", choices=["new", "list", "use", "show", "set"])
    s.add_argument("name", nargs="?")
    s.set_defaults(func=cmd_course)

    s = sub.add_parser("materials", parents=[common], help="提取材料文字")
    s.add_argument("action", choices=["scan", "list"])
    s.set_defaults(func=cmd_materials)

    s = sub.add_parser("graph", parents=[common], help="知识点图")
    s.add_argument("action", choices=["check", "merge", "show"])
    s.add_argument("--json", action="store_true")
    s.set_defaults(func=cmd_graph)

    s = sub.add_parser("session", parents=[common], help="诊断 / 小测")
    s.add_argument("action", choices=["start", "next", "record", "regrade", "stop", "show"])
    s.add_argument("kind", nargs="?", choices=["diagnose", "quiz"])
    s.add_argument("--max", type=int, help="本次题数上限")
    s.add_argument("--only", help="只测这些知识点（逗号分隔的 id），包括推断出来的点")
    s.set_defaults(func=cmd_session)

    s = sub.add_parser("status", parents=[common], help="各知识点状态一览")
    s.set_defaults(func=cmd_status)

    s = sub.add_parser("history", parents=[common], help="作答历史")
    s.add_argument("node", nargs="?", help="知识点 id 或名称；不填则显示最近的作答")
    s.add_argument("--limit", type=int, default=10)
    s.set_defaults(func=cmd_history)

    s = sub.add_parser("log", parents=[common], help="学习日志")
    s.add_argument("action", choices=["note", "build"])
    s.add_argument("--session", help="会话 id（默认最近一次）")
    s.set_defaults(func=cmd_log)

    s = sub.add_parser("report", parents=[common], help="学习者档案")
    s.add_argument("action", choices=["data", "build"])
    s.set_defaults(func=cmd_report)

    s = sub.add_parser("viz", parents=[common], help="生成状态图")
    s.set_defaults(func=cmd_viz)

    s = sub.add_parser("review", parents=[common], help="材料审校：勘误、符号表、未说明的假设")
    s.add_argument("action", choices=["prepare", "add", "resolve", "show", "build"])
    s.add_argument("files", nargs="*", help="prepare：只审校这些材料（文件名）")
    s.add_argument("--redo", action="store_true", help="prepare：已经审校过的也从头再审")
    s.set_defaults(func=cmd_review)

    s = sub.add_parser("statusline", parents=[common], help="Claude Code 状态栏的一行文字")
    s.set_defaults(func=cmd_statusline)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        res = args.func(args)
    except UserError as e:
        res = ({"error": str(e)}, 1)
    data, code = res if isinstance(res, tuple) else (res, 0)
    print(data if isinstance(data, str) else json.dumps(data, ensure_ascii=False, indent=1, default=str))
    return code


if __name__ == "__main__":
    sys.exit(main())

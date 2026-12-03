"""端到端模拟：用一门虚构课程和一个模拟学习者，把 诊断 → 小测 → 新增材料 → 档案 → 状态图 跑一遍。

运行：.venv/bin/python tests/simulate.py
数据写在临时目录，不影响真实数据。
"""
import json
import os
import subprocess
import sys
import tempfile
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(tempfile.mkdtemp(prefix="study-diag-sim-"))
DAY0 = date(2026, 1, 5)


def run(*args, stdin=None, day=DAY0, expect_ok=True):
    env = {**os.environ, "STUDY_DIAG_HOME": str(HOME), "STUDY_DIAG_TODAY": day.isoformat()}
    if isinstance(stdin, (dict, list)):
        stdin = json.dumps(stdin, ensure_ascii=False)
    p = subprocess.run([sys.executable, str(ROOT / "learn.py"), *args], input=stdin, capture_output=True,
                       text=True, env=env, cwd=ROOT)
    if p.stderr:
        print(p.stderr)
        raise SystemExit(f"stderr from {args}")
    if expect_ok and p.returncode != 0:
        raise SystemExit(f"{args} failed: {p.stdout}")
    out = p.stdout.strip()
    try:
        return json.loads(out)
    except json.JSONDecodeError:
        return out


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


NODES = [
    {"id": "f.var", "name": "变量与赋值", "desc": "名字绑定到值", "prereqs": [], "importance": "use", "topic": "编程基础", "origin": "foundation"},
    {"id": "f.loop", "name": "循环", "desc": "for/while 重复执行", "prereqs": ["f.var"], "importance": "use", "topic": "编程基础", "origin": "foundation"},
    {"id": "f.func", "name": "函数", "desc": "封装可复用的计算", "prereqs": ["f.var"], "importance": "use", "topic": "编程基础", "origin": "foundation"},
    {"id": "la.vec", "name": "向量", "desc": "有序的一组数", "prereqs": [], "importance": "use", "topic": "线性代数基础", "origin": "foundation"},
    {"id": "la.dot", "name": "点积", "desc": "对应元素相乘再求和", "prereqs": ["la.vec"], "importance": "deep", "topic": "线性代数基础", "origin": "foundation"},
    {"id": "la.mat", "name": "矩阵乘法", "desc": "行与列的点积", "prereqs": ["la.dot"], "importance": "deep", "topic": "线性代数基础", "origin": "foundation"},
    {"id": "ml.linreg", "name": "线性回归模型", "desc": "y = w·x + b", "prereqs": ["la.dot"], "importance": "deep", "topic": "第1周 线性回归", "sources": ["week1.md"]},
    {"id": "ml.loss", "name": "均方误差", "desc": "预测与真实值差的平方的平均", "prereqs": ["ml.linreg"], "importance": "deep", "topic": "第1周 线性回归"},
    {"id": "ml.grad", "name": "梯度下降", "desc": "沿负梯度方向更新参数", "prereqs": ["ml.loss", "f.loop"], "importance": "deep", "topic": "第1周 线性回归"},
    {"id": "ml.code", "name": "用 numpy 实现线性回归", "desc": "把公式写成向量化代码", "prereqs": ["ml.grad", "la.mat", "f.func"], "importance": "deep", "topic": "第1周 线性回归"},
    {"id": "ml.reg", "name": "正则化", "desc": "在损失上加惩罚项防止过拟合", "prereqs": ["ml.loss"], "importance": "use", "topic": "第1周 线性回归"},
    {"id": "ml.hist", "name": "机器学习简史", "desc": "主要发展阶段", "prereqs": [], "importance": "aware", "topic": "第1周 线性回归"},
]
KNOWS = {"f.var", "f.loop", "f.func", "la.vec", "la.dot", "ml.linreg", "ml.loss", "ml.hist"}


def answer_loop(kind, knows, day, noisy=None, regrade_at=None, max_q=None, only=None):
    """跑完一次会话。noisy: {node: [第1题分数, 第2题分数, ...]} 覆盖默认分数。only: 限定范围的 id 列表。"""
    start = run("session", "start", kind, *(["--max", str(max_q)] if max_q else []),
                *(["--only", ",".join(only)] if only else []), day=day)
    check(start.get("started"), f"{kind} 开始：{start.get('message')} 候选 {start.get('candidates')}")
    asked, seen_modes, log = 0, set(), []
    while True:
        q = run("session", "next", day=day)
        if q.get("done"):
            return start, q, log
        again = run("session", "next", day=day)
        check(again.get("repeat") and again["node"]["id"] == q["node"]["id"], "重复调用 next 返回同一道题") if asked == 0 else None
        nid = q["node"]["id"]
        asked += 1
        seen_modes.add(q["mode"])
        if q["node"]["importance"] == "aware":
            check(q["mode"] == "closed", f"了解即可的 {nid} 只出闭卷")
        nth = q["nth_on_node"]
        score = (noisy or {}).get(nid, [None] * 5)[nth - 1]
        if score is None:
            score = 3 if nid in knows else 0
        rec = run("session", "record", stdin={
            "question": f"关于{q['node']['name']}的题（{q['mode_label']}）", "answer": "模拟回答" if score else "不会",
            "qtype": "concept", "rubric": ["要点"], "score": score, "reason": "模拟评判",
            "misconception": f"{q['node']['name']}的常见误解" if score < 2 else None}, day=day)
        log.append((q["progress"], nid, q["mode_label"], q["purpose"], score, rec["verdict"], q["why"]))
        if regrade_at == asked:
            rg = run("session", "regrade", stdin={"score": score, "reason": "复核后维持"}, day=day)
            check(rg["regraded"], "改判可用")


def main():
    print(f"临时目录：{HOME}")
    print("\n[设置与课程]")
    r = run("session", "start", "diagnose", expect_ok=False)
    check("error" in r, "没有课程时给出错误")
    run("profile", "set", stdin={"background": "示例背景", "foundation": "示例基础", "strengths": ["示例强项"],
                                 "weaknesses": ["示例弱项"], "preferences": "示例偏好", "goal": "exam"})
    bad = run("profile", "set", stdin={"goal": "考试啦"}, expect_ok=False)
    check("error" in bad, "非法的目标场景被拒绝")
    c = run("course", "new", "模拟课程")
    check(c["created"], "新建课程")

    print("\n[材料提取]")
    mdir = Path(c["materials_dir"])
    (mdir / "week1.md").write_text("# 第1周\n线性回归、均方误差、梯度下降、正则化。", encoding="utf-8")
    from pptx import Presentation
    prs = Presentation()
    s = prs.slides.add_slide(prs.slide_layouts[1])
    s.shapes.title.text = "梯度下降"
    s.placeholders[1].text = "沿负梯度方向更新参数 w ← w − η∇L"
    s.notes_slide.notes_text_frame.text = "讲者备注：学习率太大会发散"
    prs.save(mdir / "week1.pptx")
    from pypdf import PdfWriter
    wr = PdfWriter()
    wr.add_blank_page(612, 792)
    with open(mdir / "scan.pdf", "wb") as f:
        wr.write(f)
    (mdir / "old.ppt").write_bytes(b"x")
    sc = run("materials", "scan")
    check(len(sc["pending"]) == 3, f"提取 3 个文件：{[p['file'] for p in sc['pending']]}")
    check(any("扫描件" in w for w in sc["warnings"]) and any(".pptx" in w for w in sc["warnings"]), "提示扫描件和旧格式")
    txt = Path(next(p["text"] for p in sc["pending"] if p["file"] == "week1.pptx")).read_text(encoding="utf-8")
    check("w ← w − η∇L" in txt and "学习率太大会发散" in txt, "pptx 正文和备注都提取到")
    check(run("materials", "scan")["new"] == [], "重复扫描不会重复提取")

    print("\n[知识点图]")
    cyc = run("graph", "check", stdin={"nodes": [{"id": "a", "name": "A", "importance": "use", "prereqs": ["b"]},
                                                 {"id": "b", "name": "B", "importance": "use", "prereqs": ["a"]}]},
              expect_ok=False)
    check(not cyc["ok"] and any("环" in e for e in cyc["errors"]), "检测到环")
    miss = run("graph", "check", stdin={"nodes": [{"id": "a", "name": "A", "importance": "use", "prereqs": ["zzz"]}]},
               expect_ok=False)
    check(any("不存在" in e for e in miss["errors"]), "检测到不存在的先修")
    ok = run("graph", "check", stdin={"nodes": NODES})
    check(ok["ok"] and len(ok["added"]) == 12, "合法的图通过校验")
    m = run("graph", "merge", stdin={"nodes": NODES, "materials": ["week1.md", "week1.pptx", "scan.pdf"]})
    check(m["saved"] and m["total"] == 12, "保存知识点图")
    check(run("materials", "scan")["pending"] == [], "材料标为已处理")

    print("\n[诊断]")
    start, done, log = answer_loop("diagnose", KNOWS, DAY0, noisy={"ml.loss": [1, 3, 3]}, regrade_at=3)
    for row in log:
        print("   ", *row)
    check(log[0][3] == "第 1 题" and log[0][1] in ("ml.linreg", "ml.loss", "la.mat"),
          f"从中间层开始：{log[0][1]}")
    check(any("补充题" in row[3] for row in log), "前两题不一致时补第 3 题")
    check(done["recorded"] and len(log) <= 20, f"诊断结束：{done['reason']}，共 {len(log)} 题")
    st = run("report", "data")
    statuses = {n["id"]: n["status"] for t in st["topics"] for n in t["nodes"]}
    for nid, s_ in statuses.items():
        good = s_.startswith(("会", "推断会"))
        check(good == (nid in KNOWS), f"{nid}: {s_}")
    roots = {r["node"] for r in st["root_gaps"]}
    check({"梯度下降", "矩阵乘法", "正则化"} <= roots, f"根源缺口：{roots}")
    check(len({row[1] for row in log}) < 12, f"靠推断少测了：实测 {len({row[1] for row in log})} / 12 个点")

    run("log", "note", stdin="模拟观察：梯度下降是主要缺口。")
    (HOME / "courses" / "模拟课程" / "analysis.md").write_text(
        "## 根源缺口分析\n梯度下降是根源。\n\n## 建议学习深度\n先补梯度。\n\n## 学习变化观察\n首次诊断。\n\n"
        "## 给 AI 学习工具的指令\n请先讲梯度下降。\n", encoding="utf-8")
    rb = run("report", "build")
    prof = Path(rb["latest"]).read_text(encoding="utf-8")
    check("请先讲梯度下降" in prof and "梯度下降是根源" in prof, "档案合入了分析文字")
    check(Path(rb["graph_html"]).exists(), "生成状态图")

    print("\n[小测：两天后，学会了梯度下降]")
    day2 = DAY0 + timedelta(days=2)
    knows2 = KNOWS | {"ml.grad"}
    start, done, log = answer_loop("quiz", knows2, day2)
    for row in log:
        print("   ", *row)
    print("    范围：", start["breakdown"])
    check(start["breakdown"]["到期复习"] > 0, "到期的知识点进入小测")
    tested = {row[1] for row in log}
    check(not any(statuses[n].startswith("推断") for n in tested), "小测不考推断出来的点")
    st2 = run("report", "data")
    s2 = {n["id"]: n["status"] for t in st2["topics"] for n in t["nodes"]}
    check(s2["ml.grad"].startswith("会"), f"梯度下降：{s2['ml.grad']}")
    logtxt = Path(done["log"]).read_text(encoding="utf-8")
    check("进步" in logtxt and "梯度下降（不会 → 会）" in logtxt, "学习日志记录了进步")
    check("已纠正的误解" in logtxt, "学习日志记录了已纠正的误解")
    hist = run("history", "ml.grad")
    check("梯度下降" in hist and "模拟回答" in hist, "可以查看单个知识点的历史")

    print("\n[新增材料：只诊断新增的点]")
    m = run("graph", "merge", stdin={"nodes": [
        {"id": "ml.logreg", "name": "逻辑回归", "desc": "用 sigmoid 输出概率", "prereqs": ["ml.linreg"], "importance": "deep", "topic": "第2周 逻辑回归"},
        {"id": "ml.ce", "name": "交叉熵损失", "desc": "衡量预测概率与标签的差距", "prereqs": ["ml.logreg"], "importance": "deep", "topic": "第2周 逻辑回归"}]},
        day=day2)
    check(m["added"] == 2, "合并 2 个新知识点")
    start, done, log = answer_loop("diagnose", knows2 | {"ml.logreg"}, day2)
    tested = {row[1] for row in log}
    print("   ", start["breakdown"], "实测：", tested)
    check(tested <= {"ml.logreg", "ml.ce", "ml.code", "la.mat", "ml.reg"}, "只测新增和仍待测的点")

    print("\n[分段测试：只测指定的点，推断出来的也测]")
    bad = run("session", "start", "quiz", "--only", "ml.code,zzz", day=day2, expect_ok=False)
    check("error" in bad and "zzz" in bad["error"], "范围里有不存在的 id 时报错")
    before = {n["id"]: n["status"] for t in run("report", "data", day=day2)["topics"] for n in t["nodes"]}
    print("    范围内开始前：", {n: before[n] for n in ("la.mat", "ml.code", "ml.hist")})
    scope = ["la.mat", "ml.code", "ml.hist"]
    start, done, log = answer_loop("quiz", knows2 | {"ml.logreg", "la.mat", "ml.code"}, day2, only=scope)
    tested = {row[1] for row in log}
    print("   ", start["breakdown"], "实测：", tested)
    check(tested <= set(scope), "只出范围内的题")
    check(before["ml.code"].startswith("推断") and "ml.code" in tested, "推断不会的点在范围内也会实测")
    s3 = {n["id"]: n["status"] for t in run("report", "data", day=day2)["topics"] for n in t["nodes"]}
    check(s3["la.mat"].startswith("会") and s3["ml.code"].startswith("会"), "测完后状态更新为会")
    again = run("session", "start", "quiz", "--only", "la.mat", day=day2)
    check(not again["started"] and again["skipped"] == ["矩阵乘法"], "刚测会、没到期的点不再测")
    day3 = day2 + timedelta(days=1)
    start, done, log = answer_loop("diagnose", set(), day3, only=["ml.reg"])
    tested = {row[1] for row in log}
    print("    诊断 + 范围，全答错：", tested)
    check(tested == {"ml.reg"}, "答错时不往范围外的先修追")
    check(log[0][2] and done["recorded"], "诊断也能限定范围")
    day4 = DAY0 + timedelta(days=90)  # 所有点都到期
    answer_loop("quiz", set(), day4, only=["la.vec"])  # 向量先实测成不会
    start, done, log = answer_loop("quiz", {"la.vec", "la.mat"}, day4, only=["la.vec", "la.mat"])
    order = [row[1] for row in log]
    print("    向量实测不会，再测 向量+矩阵乘法 的出题顺序：", order)
    check(order[0] == "la.mat", "先测上层（矩阵乘法）")
    check("la.vec" in order, "上层答对后，范围内实测不会的先修（向量）照样重测")

    print("\n[开始后直接结束]")
    run("session", "start", "quiz", day=day2)
    stop = run("session", "stop", day=day2)
    check(stop["done"] and not stop["recorded"], "没作答就结束不保存")

    print(f"\n全部通过。临时数据在 {HOME}")


if __name__ == "__main__":
    main()

"""材料审校的端到端测试（不启动 PowerPoint）。运行：.venv/bin/python tests/review_test.py"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parent.parent
HOME = Path(tempfile.mkdtemp(prefix="study-diag-review-"))
ENV = {**os.environ, "STUDY_DIAG_HOME": str(HOME), "STUDY_DIAG_TODAY": "2026-02-01", "STUDY_DIAG_NO_CONVERT": "1"}


def run(*args, stdin=None, ok=True):
    if isinstance(stdin, (dict, list)):
        stdin = json.dumps(stdin, ensure_ascii=False)
    p = subprocess.run([sys.executable, str(ROOT / "learn.py"), *args], input=stdin, capture_output=True, text=True,
                       env=ENV, cwd=ROOT)
    if p.stderr:
        raise SystemExit(f"stderr: {p.stderr}")
    if ok and p.returncode:
        raise SystemExit(f"{args} failed: {p.stdout}")
    return json.loads(p.stdout)


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        raise SystemExit(1)


def blank_pdf(path, pages):
    w = PdfWriter()
    for _ in range(pages):
        w.add_blank_page(612, 792)
    with open(path, "wb") as f:
        w.write(f)


def main():
    mdir = Path(run("course", "new", "审校测试")["materials_dir"])
    blank_pdf(mdir / "lecture3.pdf", 45)
    blank_pdf(mdir / "textbook.pdf", 30)
    (mdir / "notes.md").write_text("# 笔记\n$y = Wx$", encoding="utf-8")
    from pptx import Presentation
    Presentation().save(mdir / "slides.pptx")

    print("[准备]")
    prep = run("review", "prepare")
    t = {x["file"]: x for x in prep["targets"]}
    check(set(t) == {"lecture3.pdf", "textbook.pdf", "notes.md", "slides.pptx"}, "列出全部新材料")
    check(t["lecture3.pdf"]["pages"] == 45 and t["lecture3.pdf"]["read_mode"] == "pdf", "PDF 直接逐页读，45 页")
    check(t["notes.md"]["read_mode"] == "text", "Markdown 读文字")
    check(t["slides.pptx"]["read_mode"] == "text" and any("没能" in w for w in prep["warnings"]), "转换失败时退回文字并提示")

    print("[课件第 1–20 页]")
    r = run("review", "add", stdin={
        "file": "lecture3.pdf", "kind": "课件", "pages": [1, 20],
        "errata": [
            {"location": "第 5 页", "category": "维度不一致", "original": "$y = Wx$，其中 $W \\in \\mathbb{R}^{d\\times k}$",
             "suggested": "$y = W^\\top x$", "explanation": "x 是 d 维，W 是 d×k，Wx 维度不匹配", "confidence": "确定"},
            {"location": "第 12 页", "category": "推导问题", "original": "由 (3) 直接得到 (4)",
             "suggested": "补充：两边对 w 求导并令其为 0", "explanation": "跳过了求导一步", "confidence": "存疑"}],
        "symbols": [
            {"key": "weight_matrix", "name": "权重矩阵", "symbol": "W", "meaning": "线性层的参数", "shape": "d×k", "location": "第 4 页"},
            {"key": "input", "name": "输入向量", "symbol": "x", "meaning": "一个样本的特征", "shape": "d×1", "location": "第 4 页"}],
        "assumptions": [{"location": "第 3 页", "statement": "向量默认是列向量", "where_used": "第 5 页的矩阵乘法", "confidence": "存疑"}]})
    check(r["added"]["errata"] == ["E001", "E002"] and r["added"]["assumptions"] == ["A001"], "编号 E001、E002、A001")
    check(r["progress"]["next_page"] == 21 and not r["progress"]["done"], "记住审到第 20 页")
    check(r["to_confirm_with_ta"] == 2, "两条存疑需要问助教")
    check(run("review", "prepare", "lecture3.pdf")["targets"][0]["next_page"] == 21, "下次从第 21 页接着审")

    print("[课件第 21–45 页]")
    r = run("review", "add", stdin={
        "file": "lecture3.pdf", "pages": [21, 45],
        "errata": [{"location": "第 5 页", "category": "维度不一致", "original": "$y = Wx$，其中 $W \\in \\mathbb{R}^{d\\times k}$",
                    "explanation": "重复", "confidence": "确定"}],
        "symbols": [{"key": "sample_index", "name": "样本下标", "symbol": "x", "meaning": "第几个样本", "location": "第 30 页"}]})
    check(any("重复" in w for w in r["warnings"]), "重复的勘误被跳过")
    check(any("表示了多个概念" in w for w in r["warnings"]), "同一份材料里一个符号两种含义会提示")
    check(r["progress"]["done"], "45 页都审完，标为完成")

    print("[教材]")
    r = run("review", "add", stdin={
        "file": "textbook.pdf", "kind": "教材", "pages": [1, 30], "done": True,
        "symbols": [{"key": "weight_matrix", "symbol": "\\Theta", "shape": "k×d", "location": "第 12 页（书页码 3）"}]})
    check(any("shape" in w for w in r["warnings"]), "同一概念维度写法不同会提示")

    print("[输入校验]")
    before = json.loads((HOME / "courses/审校测试/review.json").read_text(encoding="utf-8"))["counters"]
    bad = run("review", "add", ok=False, stdin={"file": "notes.md", "kind": "其他", "errata": [
        {"location": "1", "category": "笔误", "original": "a", "explanation": "b", "confidence": "确定"},
        {"location": "2", "category": "笔误", "original": "a", "explanation": "b", "confidence": "大概"}]})
    check("confidence" in bad["error"], "把握程度写错会被拒绝")
    after = json.loads((HOME / "courses/审校测试/review.json").read_text(encoding="utf-8"))["counters"]
    check(before == after, "整批拒收，不会只写进一半")
    bad = run("review", "add", ok=False, stdin={"file": "notes.md", "kind": "其他", "symbols": [
        {"key": "new_thing", "symbol": "z", "location": "1"}]})
    check("name" in bad["error"], "新概念必须有名称和含义")
    bad = run("review", "add", ok=False, stdin={"file": "textbook.pdf", "pages": [25, 31]})
    check("pages" in bad["error"], "页码超出范围会被拒绝")

    print("[助教回复]")
    r = run("review", "resolve", stdin={"id": "E002", "status": "已确认", "note": "助教：确实缺了求导这一步"})
    check(r["status"] == "已确认是错误", "标记已确认")
    doc = Path(r["doc"]).read_text(encoding="utf-8")
    check("## 需要向助教确认（1 条）" in doc and "A001" in doc, "已回复的不再出现在待确认列表")
    check("已确认是错误：助教：确实缺了求导这一步" in doc, "勘误表里显示助教的回复")
    check("$\\Theta$" in doc and "不同材料之间的写法对照" in doc, "课件和教材写法对照")
    check("同一写法表示多个概念" in doc, "列出一个符号多种含义")
    check(doc.index("权重矩阵") < doc.index("样本下标"), "符号表按首次出现排序")

    print("[材料更新]")
    prep = run("review", "prepare")
    check({x["file"] for x in prep["targets"]} == {"notes.md", "slides.pptx"}, "已审完的不再列出")
    blank_pdf(mdir / "lecture3.pdf", 46)
    prep = run("review", "prepare")
    lec = next(x for x in prep["targets"] if x["file"] == "lecture3.pdf")
    check(lec["status"].startswith("文件已更新") and lec["next_page"] == 1, "课件更新后从头审校")
    r = run("review", "add", stdin={"file": "lecture3.pdf", "pages": [1, 20], "errata": []})
    check(any("归档" in w for w in r["warnings"]), "旧版本的条目归档")
    shown = run("review", "show")
    check(not any(e["file"] == "lecture3.pdf" for e in shown["errata"]), "文档里不再显示旧版本的勘误")
    check(any(s["key"] == "weight_matrix" for s in shown["symbols"]), "教材里的符号保留")

    print(f"\n全部通过。文档示例：{HOME / 'courses/审校测试' / '勘误和符号说明.md'}")


if __name__ == "__main__":
    try:
        main()
    finally:
        if "--keep" not in sys.argv:
            shutil.rmtree(HOME, ignore_errors=True)

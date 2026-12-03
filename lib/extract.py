"""把 materials/ 里的课件提取成文字，存到 extracted/；用文件哈希识别新增和改动。"""
import hashlib
import logging
import os

from . import store
from .store import UserError

HINTS = {
    ".ppt": "旧版 .ppt 请另存为 .pptx",
    ".key": "Keynote 请导出为 .pptx 或 .pdf",
    ".doc": "Word 文档请另存为 .pdf 或 .md",
    ".docx": "Word 文档请另存为 .pdf 或 .md",
}
logging.getLogger("pypdf").setLevel(logging.ERROR)  # PowerPoint 导出的 PDF 会触发无害的警告
LOW_TEXT = 20  # 一页少于这么多字符，视为可能是图片或扫描件


def _need(module):
    raise UserError(f"缺少 {module}：在项目目录运行 .venv/bin/pip install -r requirements.txt")


def _shape_texts(shape, group_cls):
    if isinstance(shape, group_cls):
        for s in shape.shapes:
            yield from _shape_texts(s, group_cls)
        return
    if getattr(shape, "has_text_frame", False):
        yield shape.text_frame.text
    if getattr(shape, "has_table", False):
        for row in shape.table.rows:
            yield " | ".join(c.text.strip() for c in row.cells)


def extract_pptx(path):
    try:
        from pptx import Presentation
        from pptx.shapes.group import GroupShape
    except ImportError:
        _need("python-pptx")
    prs = Presentation(str(path))
    parts, low = [], 0
    for i, slide in enumerate(prs.slides, 1):
        texts = [t.strip() for s in slide.shapes for t in _shape_texts(s, GroupShape)]
        body = "\n".join(t for t in texts if t)
        notes = ""
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes = slide.notes_slide.notes_text_frame.text.strip()
        if len(body) + len(notes) < LOW_TEXT:
            low += 1
        parts.append(f"## 第 {i} 页\n{body}" + (f"\n[备注] {notes}" if notes else ""))
    return "\n\n".join(parts), {"pages": len(prs.slides), "low_text_pages": low}


def extract_pdf(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        _need("pypdf")
    reader = PdfReader(str(path))
    parts, low = [], 0
    for i, page in enumerate(reader.pages, 1):
        try:
            text = (page.extract_text() or "").strip()
        except Exception:
            text = ""
        if len(text) < LOW_TEXT:
            low += 1
        parts.append(f"## 第 {i} 页\n{text}")
    return "\n\n".join(parts), {"pages": len(reader.pages), "low_text_pages": low}


def extract_text(path):
    return path.read_text(encoding="utf-8", errors="replace"), {"pages": None, "low_text_pages": 0}


EXTRACTORS = {".pptx": extract_pptx, ".pdf": extract_pdf, ".md": extract_text, ".txt": extract_text}


def _manifest_path(cdir):
    return cdir / "extracted" / "manifest.json"


def load_manifest(cdir):
    return store.read_json(_manifest_path(cdir), {"files": {}})


def _sha1(path):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan(cdir):
    """提取新增或改动过的材料，返回待读（尚未提取知识点）的文件列表。"""
    mdir = cdir / "materials"
    manifest = load_manifest(cdir)
    files = manifest["files"]
    new, changed, warnings = [], [], []
    for path in sorted(mdir.rglob("*")):
        if not path.is_file() or path.name.startswith((".", "~$")):
            continue
        rel = path.relative_to(mdir).as_posix()
        ext = path.suffix.lower()
        if ext not in EXTRACTORS:
            warnings.append(f"{rel}：不支持的格式" + (f"（{HINTS[ext]}）" if ext in HINTS else ""))
            continue
        digest = _sha1(path)
        entry = files.get(rel)
        if entry and entry["sha1"] == digest:
            continue
        try:
            text, meta = EXTRACTORS[ext](path)
        except UserError:
            raise
        except Exception as e:
            warnings.append(f"{rel}：提取失败（{e}）")
            continue
        out = cdir / "extracted" / (rel.replace("/", "__") + ".txt")
        out.write_text(text, encoding="utf-8")
        (changed if entry else new).append(rel)
        if meta["low_text_pages"]:
            warnings.append(
                f"{rel}：{meta['low_text_pages']}/{meta['pages']} 页几乎没有文字（可能是图片或扫描件，第一版只处理文字）"
            )
        files[rel] = {
            "sha1": digest,
            "text": out.relative_to(cdir).as_posix(),
            "chars": len(text),
            "pages": meta["pages"],
            "status": "extracted",
            "extracted_at": store.now(),
            "processed_at": entry.get("processed_at") if entry else None,
        }
    for rel in files:
        if not (mdir / rel).exists():
            warnings.append(f"{rel}：材料文件已不在 materials/ 里（记录保留）")
    store.write_json(_manifest_path(cdir), manifest)
    pending = [
        {"file": rel, "text": str(cdir / e["text"]), "chars": e["chars"], "pages": e["pages"],
         "changed_since_last_import": bool(e["processed_at"])}
        for rel, e in files.items() if e["status"] == "extracted"
    ]
    return {"new": new, "changed": changed, "pending": pending, "warnings": warnings}


def mark_processed(cdir, names):
    manifest = load_manifest(cdir)
    warnings = []
    for name in names:
        entry = manifest["files"].get(name)
        if not entry:
            warnings.append(f"材料 {name} 不在记录里")
            continue
        entry["status"] = "processed"
        entry["processed_at"] = store.now()
    store.write_json(_manifest_path(cdir), manifest)
    return warnings


def listing(cdir):
    files = load_manifest(cdir)["files"]
    return [{"file": rel, "status": "已提取知识点" if e["status"] == "processed" else "待读", "chars": e["chars"],
             "pages": e["pages"], "extracted_at": e["extracted_at"]} for rel, e in files.items()]


# ---------- 转成 PDF（审校时逐页看排版好的公式） ----------

PPT_SCRIPT = """
on run argv
  set wasRunning to application "Microsoft PowerPoint" is running
  with timeout of 900 seconds
    tell application "Microsoft PowerPoint"
      repeat with i from 1 to (count of argv) by 2
        set n to count of presentations
        open POSIX file (item i of argv)
        repeat 120 times
          if (count of presentations) > n then exit repeat
          delay 0.5
        end repeat
        delay 1
        set thePres to active presentation
        save thePres in POSIX file (item (i + 1) of argv) as save as PDF
        close thePres saving no
      end repeat
      if not wasRunning then quit
    end tell
  end timeout
end run
"""

KEYNOTE_SCRIPT = """
on run argv
  set wasRunning to application "Keynote" is running
  with timeout of 900 seconds
    tell application "Keynote"
      repeat with i from 1 to (count of argv) by 2
        set theDoc to open POSIX file (item i of argv)
        export theDoc to POSIX file (item (i + 1) of argv) as PDF
        close theDoc saving no
      end repeat
      if not wasRunning then quit
    end tell
  end timeout
end run
"""


def _run_osascript(script, pairs):
    """返回出错信息（成功时为空字符串）。"""
    import subprocess
    args = [str(p) for pair in pairs for p in pair]
    try:
        r = subprocess.run(["osascript", "-e", script, *args], capture_output=True, text=True, timeout=960)
        return r.stderr.strip()
    except (OSError, subprocess.TimeoutExpired) as e:
        return str(e)


def _convert_in_sandbox(script, container, pairs):
    """在应用自己的沙盒容器里转换，再把 PDF 搬回目标位置。

    PowerPoint / Keynote 是沙盒应用，没被授权过的文件夹（比如新建的 week12/）
    会打不开或写不进（PowerPoint 报 -9074）。容器目录它们总能读写。
    容器不存在时直接用原路径。返回出错信息（成功时为空字符串）。
    """
    import shutil
    import tempfile
    from pathlib import Path
    docs = Path.home() / "Library" / "Containers" / container / "Data" / "Documents"
    if not docs.is_dir():
        return _run_osascript(script, pairs)
    stage = Path(tempfile.mkdtemp(prefix="study-diag-", dir=docs))
    try:
        staged = []
        for i, (src, dst) in enumerate(pairs):
            s = stage / f"{i}.pptx"
            shutil.copyfile(src, s)
            staged.append((s, stage / f"{i}.pdf", dst))
        err = _run_osascript(script, [(s, p) for s, p, _ in staged])
        for _, p, dst in staged:
            if p.exists():
                shutil.move(str(p), str(dst))
        return err
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def pdf_pages(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        _need("pypdf")
    return len(PdfReader(str(path)).pages)


def ensure_pdfs(cdir, rels):
    """给需要审校的材料准备可逐页查看的 PDF。

    PDF 直接用原文件；PPTX 用 PowerPoint（不行再用 Keynote）转换并缓存。
    返回 {rel: (pdf 路径或 None, 页数或 None)} 和警告列表。
    """
    manifest = load_manifest(cdir)
    files = manifest["files"]
    out, todo, warnings = {}, [], []
    for rel in rels:
        src = cdir / "materials" / rel
        ext = src.suffix.lower()
        if ext == ".pdf":
            out[rel] = src
        elif ext == ".pptx":
            dst = cdir / "extracted" / (rel.replace("/", "__") + ".pdf")
            cached = files[rel].get("pdf_from") == files[rel]["sha1"] and dst.exists()
            out[rel] = dst
            if not cached:
                todo.append((rel, src, dst))
        else:
            out[rel] = None
    for _, _, dst in todo:
        dst.unlink(missing_ok=True)  # 过期的缓存
    errors = []
    if todo and not os.environ.get("STUDY_DIAG_NO_CONVERT"):  # 测试时跳过转换
        for app, script, container in (("PowerPoint", PPT_SCRIPT, "com.microsoft.Powerpoint"),
                                       ("Keynote", KEYNOTE_SCRIPT, "com.apple.iWork.Keynote")):
            pending = [(s, d) for _, s, d in todo if not d.exists()]
            if not pending:
                break
            err = _convert_in_sandbox(script, container, pending)
            if err:
                errors.append(f"{app}：{err[:200]}")
    if todo:
        for rel, _, dst in todo:
            if dst.exists():
                files[rel]["pdf_from"] = files[rel]["sha1"]
            else:
                out[rel] = None
                warnings.append(f"{rel}：没能用 PowerPoint 或 Keynote 转成 PDF，只能看提取的文字，公式可能缺失或错乱"
                                + (f"（{'；'.join(errors)}）" if errors else ""))
        store.write_json(_manifest_path(cdir), manifest)
    result = {}
    for rel, pdf in out.items():
        pages = None
        if pdf is not None:
            try:
                pages = pdf_pages(pdf)
            except Exception as e:
                warnings.append(f"{rel}：读不出页数（{e}）")
        result[rel] = (pdf, pages)
    return result, warnings

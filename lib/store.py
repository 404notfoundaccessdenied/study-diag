"""路径、JSON 读写、学习者设置和课程管理。"""
import json
import os
import re
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(os.environ.get("STUDY_DIAG_HOME") or Path(__file__).resolve().parent.parent)
COURSES = ROOT / "courses"

MODES = ["closed", "open", "ai"]
MODE_NAMES = {"closed": "闭卷", "open": "开卷", "ai": "AI 协作"}
GOALS = {"exam": "考试", "interview": "面试", "application": "实际应用", "interest": "兴趣学习"}
IMPORTANCE = {"deep": "需要深入掌握", "use": "需要会用", "aware": "了解即可"}
IMP_RANK = {"deep": 0, "use": 1, "aware": 2}
STATUS_NAMES = {
    "known": "会（实测）",
    "unknown": "不会（实测）",
    "pending": "待确认",
    "inferred_known": "推断会",
    "inferred_unknown": "推断不会",
    "untested": "待测",
}
# 三种模式的默认比例，按目标场景给出；可在设置里用 mode_ratio 覆盖
DEFAULT_RATIOS = {
    "exam": {"closed": 0.50, "open": 0.35, "ai": 0.15},
    "interview": {"closed": 0.50, "open": 0.25, "ai": 0.25},
    "application": {"closed": 0.15, "open": 0.45, "ai": 0.40},
    "interest": {"closed": 0.30, "open": 0.50, "ai": 0.20},
}

PROFILE_FIELDS = {
    "background": "教育背景",
    "foundation": "已有基础",
    "strengths": "强项",
    "weaknesses": "弱项",
    "preferences": "学习偏好",
    "goal": "目标场景",
    "max_questions": "诊断题数上限",
    "quiz_max_questions": "小测题数上限",
    "mode_ratio": "三种模式的比例（不填则按目标场景）",
    "notes": "其他说明",
}
PROFILE_DEFAULTS = {
    "background": "",
    "foundation": "",
    "strengths": [],
    "weaknesses": [],
    "preferences": "",
    "goal": "",
    "max_questions": 20,
    "quiz_max_questions": 12,
    "mode_ratio": None,
    "notes": "",
    "updated": None,
}
# 课程可以单独覆盖的设置；值为 null 表示沿用学习者设置
COURSE_FIELDS = ("goal", "max_questions", "quiz_max_questions", "mode_ratio")


class UserError(Exception):
    """可预期的错误，命令行以 {"error": ...} 输出。"""


def now():
    t = datetime.now()
    override = os.environ.get("STUDY_DIAG_TODAY")  # 测试用：模拟日期
    if override:
        d = date.fromisoformat(override)
        t = t.replace(year=d.year, month=d.month, day=d.day)
    return t.isoformat(timespec="seconds")


def today():
    return date.fromisoformat(now()[:10])


def read_json(path, default=None):
    path = Path(path)
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)
        f.write("\n")
    os.replace(tmp, path)


def read_input(file_arg):
    if file_arg:
        return Path(file_arg).read_text(encoding="utf-8")
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise UserError("需要通过 stdin 或 --file 提供输入")


def read_input_json(file_arg):
    text = read_input(file_arg)
    try:
        return json.loads(text)
    except json.JSONDecodeError as e:
        raise UserError(f"输入不是合法的 JSON：{e}")


# ---------- 学习者设置 ----------

def _validate_settings(patch, allowed, allow_null):
    if not isinstance(patch, dict):
        raise UserError("输入应为 JSON 对象")
    unknown = sorted(set(patch) - set(allowed))
    if unknown:
        raise UserError(f"未知字段 {unknown}，可用字段：{list(allowed)}")
    out = dict(patch)
    for k, v in patch.items():
        if v is None and (allow_null or k == "mode_ratio"):
            continue
        if k == "goal":
            if v not in GOALS:
                raise UserError(f"goal 必须是 {list(GOALS)} 之一（{' / '.join(GOALS.values())}）")
        elif k in ("max_questions", "quiz_max_questions"):
            if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                raise UserError(f"{k} 必须是正整数")
        elif k == "mode_ratio":
            if not isinstance(v, dict) or not v or set(v) - set(MODES):
                raise UserError(f"mode_ratio 应为 {{{', '.join(MODES)}}} 到比例的映射")
            try:
                vals = {m: float(v.get(m, 0)) for m in MODES}
            except (TypeError, ValueError):
                raise UserError("mode_ratio 的值必须是数字")
            total = sum(vals.values())
            if total <= 0 or min(vals.values()) < 0:
                raise UserError("mode_ratio 的值必须非负且不全为 0")
            out[k] = {m: round(x / total, 4) for m, x in vals.items()}
        elif k in ("strengths", "weaknesses"):
            if isinstance(v, str):
                out[k] = [v] if v else []
            elif not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                raise UserError(f"{k} 应为文字列表")
        elif not isinstance(v, str):
            raise UserError(f"{k} 应为文字")
    return out


def load_profile():
    data = dict(PROFILE_DEFAULTS)
    data.update(read_json(ROOT / "profile.json", {}) or {})
    return data


def set_profile(patch):
    patch = _validate_settings(patch, PROFILE_FIELDS, allow_null=False)
    data = load_profile()
    data.update(patch)
    data["updated"] = now()
    write_json(ROOT / "profile.json", data)
    return data


def profile_missing(profile):
    keys = ("background", "foundation", "strengths", "weaknesses", "preferences", "goal")
    return [PROFILE_FIELDS[k] for k in keys if not profile.get(k)]


# ---------- 课程 ----------

def slugify(name):
    s = re.sub(r'[\s/\\:*?"<>|]+', "-", name.strip()).strip("-.")
    if not s:
        raise UserError("课程名称无效")
    return s


def course_meta(cdir):
    return read_json(Path(cdir) / "course.json")


def all_courses():
    if not COURSES.exists():
        return []
    return [d for d in sorted(COURSES.iterdir()) if (d / "course.json").exists()]


def current_slug():
    return (read_json(ROOT / "state.json", {}) or {}).get("current_course")


def set_current(slug):
    write_json(ROOT / "state.json", {"current_course": slug})


def find_course(name):
    for d in all_courses():
        meta = course_meta(d)
        if name in (d.name, meta.get("name")) or slugify(name) == d.name:
            return d
    return None


def new_course(name):
    slug = slugify(name)
    cdir = COURSES / slug
    if cdir.exists():
        raise UserError(f"课程已存在：{slug}")
    for sub in ("materials", "extracted", "reports"):
        (cdir / sub).mkdir(parents=True)
    meta = {"name": name.strip(), "slug": slug, "created": now()}
    meta.update({k: None for k in COURSE_FIELDS})
    write_json(cdir / "course.json", meta)
    write_json(cdir / "graph.json", {"nodes": []})
    set_current(slug)
    return cdir


def resolve_course(course_arg=None):
    name = course_arg or current_slug()
    if not name:
        raise UserError("还没有选择课程：先'新建课程'或'切换课程'")
    cdir = find_course(name)
    if not cdir:
        raise UserError(f"找不到课程：{name}")
    return cdir


def set_course(cdir, patch):
    patch = _validate_settings(patch, COURSE_FIELDS, allow_null=True)
    meta = course_meta(cdir)
    meta.update(patch)
    write_json(cdir / "course.json", meta)
    return meta


def effective_settings(cdir):
    """学习者设置 + 课程覆盖，并算出实际使用的模式比例。"""
    profile = load_profile()
    meta = course_meta(cdir)
    s = {k: profile.get(k) for k in COURSE_FIELDS}
    for k in COURSE_FIELDS:
        if meta.get(k) is not None:
            s[k] = meta[k]
    s["ratio"] = s["mode_ratio"] or DEFAULT_RATIOS.get(s["goal"])
    return s

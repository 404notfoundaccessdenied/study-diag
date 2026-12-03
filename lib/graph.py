"""知识点图：校验（缺失先修、有环）、分层、合并。"""
import re

from . import store
from .store import IMPORTANCE, UserError

ID_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")
ORIGINS = {"material": "材料", "foundation": "基础补充"}
FIELDS = ("id", "name", "desc", "prereqs", "importance", "topic", "origin", "sources")


def load(cdir):
    return (store.read_json(cdir / "graph.json", {"nodes": []}) or {}).get("nodes", [])


def save(cdir, nodes):
    store.write_json(cdir / "graph.json", {"nodes": nodes})


class Graph:
    """只读视图。假设已校验无环（保存前一定经过 merge 校验）。"""

    def __init__(self, nodes):
        self.nodes = nodes
        self.by_id = {n["id"]: n for n in nodes}
        self.children = {nid: [] for nid in self.by_id}
        for n in nodes:
            for p in n.get("prereqs", []):
                if p in self.children:
                    self.children[p].append(n["id"])
        self._anc, self._desc, self._layers = {}, {}, None

    def name(self, nid):
        return self.by_id[nid]["name"] if nid in self.by_id else nid

    def prereqs(self, nid):
        return [p for p in self.by_id[nid].get("prereqs", []) if p in self.by_id]

    def ancestors(self, nid):
        """所有（传递的）先修知识点。"""
        if nid not in self._anc:
            acc = set()
            for p in self.prereqs(nid):
                acc.add(p)
                acc |= self.ancestors(p)
            self._anc[nid] = acc
        return self._anc[nid]

    def descendants(self, nid):
        """所有（传递地）依赖它的知识点。"""
        if nid not in self._desc:
            acc = set()
            for c in self.children[nid]:
                acc.add(c)
                acc |= self.descendants(c)
            self._desc[nid] = acc
        return self._desc[nid]

    def layers(self):
        """层号 = 到最底层的最长先修链长度；没有先修的点在第 0 层。"""
        if self._layers is None:
            memo = {}

            def depth(nid):
                if nid not in memo:
                    ps = self.prereqs(nid)
                    memo[nid] = 1 + max(depth(p) for p in ps) if ps else 0
                return memo[nid]

            for nid in self.by_id:
                depth(nid)
            self._layers = memo
        return self._layers


def find_cycle(by_id):
    """返回一条环（沿"依赖"方向），没有环则返回 None。"""
    color = dict.fromkeys(by_id, 0)  # 0 未访问 1 访问中 2 完成
    path = []

    def visit(nid):
        color[nid] = 1
        path.append(nid)
        for p in by_id[nid].get("prereqs", []):
            if p not in by_id:
                continue
            if color[p] == 1:
                return path[path.index(p):] + [p]
            if color[p] == 0:
                found = visit(p)
                if found:
                    return found
        path.pop()
        color[nid] = 2
        return None

    for nid in by_id:
        if color[nid] == 0:
            found = visit(nid)
            if found:
                return found
    return None


def merge(existing, payload):
    """把 {"nodes": [...], "remove": [...]} 合并到现有节点上。

    已存在的 id 只更新给出的字段；新 id 新增。返回 (合并后的节点, 报告)。
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("nodes", []), list):
        raise UserError('输入应为 {"nodes": [...], "remove": [...], "materials": [...]}')
    errors, warnings = [], []
    by_id = {n["id"]: dict(n) for n in existing}
    order = [n["id"] for n in existing]
    added, updated, seen = [], [], set()

    for raw in payload.get("nodes", []):
        nid = raw.get("id") if isinstance(raw, dict) else None
        if not isinstance(nid, str) or not ID_RE.match(nid):
            errors.append(f"id 无效：{nid!r}（只能用字母、数字和 _ . -）")
            continue
        if nid in seen:
            errors.append(f"重复的 id：{nid}")
            continue
        seen.add(nid)
        extra = sorted(set(raw) - set(FIELDS))
        if extra:
            warnings.append(f"{nid}：忽略未知字段 {extra}")
        if nid in by_id:
            node = by_id[nid]
            node.update({k: raw[k] for k in FIELDS[1:] if k in raw})
            updated.append(nid)
        else:
            node = {
                "id": nid,
                "name": raw.get("name"),
                "desc": raw.get("desc", ""),
                "prereqs": raw.get("prereqs", []),
                "importance": raw.get("importance"),
                "topic": raw.get("topic") or "未分类",
                "origin": raw.get("origin", "material"),
                "sources": raw.get("sources", []),
                "added": store.today().isoformat(),
            }
            by_id[nid] = node
            order.append(nid)
            added.append(nid)
        if not isinstance(node.get("name"), str) or not node["name"].strip():
            errors.append(f"{nid}：缺少 name")
        if node.get("importance") not in IMPORTANCE:
            errors.append(f"{nid}：importance 必须是 {list(IMPORTANCE)} 之一")
        if node.get("origin") not in ORIGINS:
            errors.append(f"{nid}：origin 必须是 {list(ORIGINS)} 之一")
        if not isinstance(node.get("sources"), list):
            errors.append(f"{nid}：sources 应为列表")
        prereqs = node.get("prereqs")
        if not isinstance(prereqs, list) or not all(isinstance(p, str) for p in prereqs):
            errors.append(f"{nid}：prereqs 应为 id 列表")
            node["prereqs"] = []
        else:
            node["prereqs"] = list(dict.fromkeys(prereqs))
        if not node.get("desc"):
            warnings.append(f"{nid}：缺少一句话说明 desc")

    removed = []
    for nid in payload.get("remove", []):
        if nid not in by_id:
            errors.append(f"要删除的 {nid} 不存在")
        elif nid in seen:
            errors.append(f"{nid} 同时出现在 nodes 和 remove 中")
        else:
            del by_id[nid]
            order.remove(nid)
            removed.append(nid)
    if removed:
        gone = set(removed)
        for nid in order:
            hit = gone & set(by_id[nid]["prereqs"])
            if hit:
                by_id[nid]["prereqs"] = [p for p in by_id[nid]["prereqs"] if p not in gone]
                warnings.append(f"{nid}：已从先修中去掉被删除的 {sorted(hit)}")

    for nid in order:
        for p in by_id[nid]["prereqs"]:
            if p == nid:
                errors.append(f"{nid}：不能以自己为先修")
            elif p not in by_id:
                errors.append(f"{nid}：先修 {p} 不存在")
    if not errors:
        cycle = find_cycle(by_id)
        if cycle:
            chain = " → ".join(f"{by_id[c]['name']}({c})" for c in cycle)
            errors.append(f"先修关系有环（箭头表示“依赖”）：{chain}")

    report = {"errors": errors, "warnings": warnings, "added": added, "updated": updated, "removed": removed}
    return [by_id[nid] for nid in order], report


def preview(nodes, marks=None):
    """按层列出知识点和先修关系，给学习者确认用。"""
    if not nodes:
        return "（知识点图是空的）"
    g = Graph(nodes)
    layers = g.layers()
    marks = marks or {}
    top = max(layers.values())
    lines = [f"共 {len(nodes)} 个知识点，{top + 1} 层（第 0 层是最底层的基础）"]
    for layer in range(top + 1):
        lines.append(f"\n第 {layer} 层")
        ids = sorted((n for n in g.by_id if layers[n] == layer), key=lambda n: (g.by_id[n].get("topic", ""), n))
        for nid in ids:
            n = g.by_id[nid]
            tags = [IMPORTANCE[n["importance"]], n.get("topic", "")]
            if n.get("origin") == "foundation":
                tags.append("基础补充")
            pre = "、".join(g.name(p) for p in n["prereqs"]) or "—"
            lines.append(f"  {marks.get(nid, '')}{n['name']}（{nid}）〔{'｜'.join(t for t in tags if t)}〕")
            if n.get("desc"):
                lines.append(f"      {n['desc']}")
            lines.append(f"      先修：{pre}")
    return "\n".join(lines)

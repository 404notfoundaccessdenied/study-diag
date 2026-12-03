"""生成知识点状态图：自包含的 HTML（内嵌 SVG 和少量 JS），不依赖网络。"""
import json
from collections import defaultdict
from statistics import mean

from . import engine, store
from .report import MARK, SHORT, Context, trend_str
from .store import IMPORTANCE, MODE_NAMES, MODES, STATUS_NAMES

W, H = 176, 52  # 节点框尺寸
COL, ROW = 224, 68  # 列距、行距
PAD, HEAD = 24, 28  # 边距、列标题高度
ICON = {"known": "✓", "unknown": "✗", "pending": "?", "inferred_known": "✓",
        "inferred_unknown": "✗", "untested": "·"}


def _clip(text, max_px=W - 40, size=13):
    out, width = "", 0.0
    for ch in text:
        width += size if ord(ch) > 0x2E80 else size * 0.6
        if width > max_px:
            return out + "…"
        out += ch
    return text


def _layout(g):
    """分层布局：列 = 层（先修在左），列内顺序用重心法减少交叉。"""
    layers = g.layers()
    cols = defaultdict(list)
    for n in g.nodes:
        cols[layers[n["id"]]].append(n["id"])
    if not cols:
        return {}, 0, 0
    for ids in cols.values():
        ids.sort(key=lambda n: (g.by_id[n].get("topic", ""), n))
    n_layers = max(cols) + 1

    def centered():
        return {n: i - (len(ids) - 1) / 2 for ids in cols.values() for i, n in enumerate(ids)}

    for _ in range(6):
        pos = centered()
        for layer in range(1, n_layers):
            cols[layer].sort(key=lambda n: mean(pos[p] for p in g.prereqs(n)) if g.prereqs(n) else pos[n])
            pos = centered()
        for layer in range(n_layers - 2, -1, -1):
            cols[layer].sort(key=lambda n: mean(pos[c] for c in g.children[n]) if g.children[n] else pos[n])
            pos = centered()

    tallest = max(len(ids) for ids in cols.values())
    coords = {}
    for layer, ids in cols.items():
        offset = (tallest - len(ids)) / 2
        for i, nid in enumerate(ids):
            coords[nid] = (PAD + layer * COL, PAD + HEAD + (i + offset) * ROW)
    width = PAD * 2 + (n_layers - 1) * COL + W
    height = PAD * 2 + HEAD + (tallest - 1) * ROW + H
    return coords, width, height


def build(cdir):
    c = Context(cdir)
    coords, width, height = _layout(c.g)
    nodes = []
    for n in c.g.nodes:
        nid = n["id"]
        i = c.info[nid]
        x, y = coords[nid]
        hist = i["history"]
        nodes.append({
            "id": nid,
            "name": n["name"],
            "label": _clip(n["name"]),
            "desc": n.get("desc", ""),
            "topic": n.get("topic") or "未分类",
            "importance": n["importance"],
            "importance_label": IMPORTANCE[n["importance"]],
            "foundation": n.get("origin") == "foundation",
            "status": i["status"],
            "status_label": c.status_label(nid),
            "status_short": STATUS_NAMES[i["status"]],
            "icon": ICON[i["status"]],
            "measured": i["measured"],
            "x": round(x, 1),
            "y": round(y, 1),
            "trend": [round(h["avg"], 2) for h in hist],
            "dates": [h["date"] for h in hist],
            "decisions": [SHORT[h["decision"]] for h in hist],
            "modes": {m: [[k, round(mean(h["scores"][m]), 2)] for k, h in enumerate(hist) if m in h["scores"]]
                      for m in MODES},
            "miscon": [f"{m['date']} · {m['text']}" for m in i["misconceptions"]],
            "due": i["due"].isoformat() if i["due"] and i["status"] == "known" else None,
            "prereqs": c.g.prereqs(nid),
            "children": c.g.children[nid],
            "up": sorted(c.g.ancestors(nid)),
            "down": sorted(c.g.descendants(nid)),
            "table": [trend_str(engine.mode_trend(i, m)) for m in MODES],
        })
    edges = [[p, n["id"]] for n in c.g.nodes for p in c.g.prereqs(n["id"])]
    n_layers = max(c.layers.values()) + 1 if c.layers else 0
    counts = engine.status_counts(c.info)
    data = {
        "course": c.meta["name"],
        "generated": store.now()[:16].replace("T", " "),
        "W": W, "H": H, "width": width, "height": height,
        "layers": [{"x": PAD + k * COL, "label": f"第 {k} 层" + ("（基础）" if k == 0 else "")} for k in range(n_layers)],
        "nodes": nodes,
        "edges": edges,
        "counts": [[k, STATUS_NAMES[k], MARK[k], counts[k]] for k in STATUS_NAMES],
        "modes": [[m, MODE_NAMES[m]] for m in MODES],
        "topics": sorted({n["topic"] for n in nodes}),
    }
    payload = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    html = TEMPLATE.replace("__TITLE__", f"{c.meta['name']} · 知识点状态图").replace("__DATA__", payload)
    path = cdir / "graph.html"
    path.write_text(html, encoding="utf-8")
    return str(path)


TEMPLATE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root {
  color-scheme: light;
  --page: #f9f9f7; --surface: #fcfcfb; --ink: #0b0b0b; --ink-2: #52514e; --muted: #898781;
  --grid: #e1e0d9; --axis: #c3c2b7; --border: rgba(11,11,11,0.10);
  --good: #0ca30c; --warn: #fab219; --bad: #d03b3b; --none: #898781;
  --m-closed: #2a78d6; --m-open: #eb6834; --m-ai: #1baf7a;
}
@media (prefers-color-scheme: dark) {
  :root {
    color-scheme: dark;
    --page: #0d0d0d; --surface: #1a1a19; --ink: #f0efec; --ink-2: #c3c2b7; --muted: #898781;
    --grid: #2c2c2a; --axis: #383835; --border: rgba(255,255,255,0.10);
    --m-closed: #3987e5; --m-open: #d95926; --m-ai: #199e70;
  }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--page); color: var(--ink);
  font: 14px/1.5 system-ui, -apple-system, "PingFang SC", "Segoe UI", sans-serif; }
header { padding: 20px 24px 8px; }
h1 { font-size: 20px; margin: 0 0 2px; font-weight: 650; }
.sub { color: var(--ink-2); font-size: 13px; }
.bar { display: flex; flex-wrap: wrap; gap: 8px 16px; align-items: center; padding: 8px 24px 12px; }
.chip { display: inline-flex; align-items: center; gap: 6px; font-size: 13px; color: var(--ink-2); }
.chip b { color: var(--ink); font-variant-numeric: tabular-nums; }
.sw { width: 14px; height: 14px; border-radius: 4px; border: 2px solid; display: inline-block; }
.sw.inferred { border-style: dashed; }
select { font: inherit; padding: 4px 8px; border-radius: 6px; border: 1px solid var(--border);
  background: var(--surface); color: var(--ink); }
.layout { padding: 0 24px 24px; }
.canvas { background: var(--surface); border: 1px solid var(--border); border-radius: 12px; overflow: auto; max-height: 80vh; }
aside { display: none; position: fixed; right: 16px; top: 16px; z-index: 5; width: min(360px, calc(100vw - 32px));
  max-height: calc(100vh - 32px); overflow: auto; background: var(--surface); border: 1px solid var(--border);
  border-radius: 12px; padding: 16px; box-shadow: 0 8px 32px rgba(0,0,0,.18); }
aside.open { display: block; }
.close { float: right; border: 0; background: none; color: var(--ink-2); font-size: 20px; line-height: 1; cursor: pointer; padding: 0 2px; }
aside h2 { font-size: 17px; margin: 0 0 6px; }
aside h3 { font-size: 13px; margin: 16px 0 6px; color: var(--ink-2); font-weight: 600; }
aside p { margin: 4px 0; }
.meta { color: var(--ink-2); font-size: 13px; }
.hint { color: var(--muted); }
.link { color: var(--ink); text-decoration: underline; text-decoration-color: var(--axis); cursor: pointer; }
.colhead { fill: var(--muted); font-size: 12px; }
.edge { fill: none; stroke: var(--axis); stroke-width: 1.2; transition: opacity .15s; }
.edge.on { stroke: var(--ink-2); stroke-width: 2; }
.edge.dim { opacity: .15; }
.arrowhead { fill: var(--axis); }
.node { cursor: pointer; transition: opacity .15s; }
.node:focus { outline: none; }
.node:focus .box { stroke-width: 3; }
.node.dim { opacity: .25; }
.node.off { opacity: .12; }
.box { stroke-width: 2; }
.inferred .box { stroke-dasharray: 5 4; }
.name { fill: var(--ink); font-size: 13px; }
.name.deep { font-weight: 650; }
.stlabel { fill: var(--ink-2); font-size: 11px; }
.icon { font-size: 14px; font-weight: 700; }
.spark { fill: none; stroke: var(--ink-2); stroke-width: 1.5; stroke-linejoin: round; }
.sparkbase { stroke: var(--grid); stroke-width: 1; }
.sparkdot { fill: var(--m-closed); }
.st-known .box { stroke: var(--good); fill: color-mix(in srgb, var(--good) 16%, var(--surface)); }
.st-inferred_known .box { stroke: var(--good); fill: color-mix(in srgb, var(--good) 6%, var(--surface)); }
.st-unknown .box { stroke: var(--bad); fill: color-mix(in srgb, var(--bad) 16%, var(--surface)); }
.st-inferred_unknown .box { stroke: var(--bad); fill: color-mix(in srgb, var(--bad) 6%, var(--surface)); }
.st-pending .box { stroke: var(--warn); fill: color-mix(in srgb, var(--warn) 18%, var(--surface)); }
.st-untested .box { stroke: var(--none); fill: var(--surface); stroke-width: 1.5; }
.st-known .icon, .st-inferred_known .icon { fill: var(--good); }
.st-unknown .icon, .st-inferred_unknown .icon { fill: var(--bad); }
.st-pending .icon { fill: var(--warn); }
.st-untested .icon { fill: var(--none); }
.tip { position: fixed; pointer-events: none; background: var(--surface); color: var(--ink); border: 1px solid var(--border);
  border-radius: 8px; padding: 8px 10px; font-size: 12px; max-width: 280px; box-shadow: 0 4px 16px rgba(0,0,0,.12); display: none; z-index: 10; }
.tip b { font-size: 13px; }
table { border-collapse: collapse; width: 100%; font-size: 12px; }
th, td { text-align: left; padding: 4px 6px; border-bottom: 1px solid var(--grid); vertical-align: top; }
th { color: var(--ink-2); font-weight: 600; }
td.num { font-variant-numeric: tabular-nums; white-space: nowrap; }
details { margin: 0 24px 32px; background: var(--surface); border: 1px solid var(--border); border-radius: 12px; padding: 12px 16px; }
summary { cursor: pointer; font-weight: 600; }
.legend { display: flex; gap: 12px; font-size: 12px; color: var(--ink-2); margin-bottom: 4px; flex-wrap: wrap; }
.legend i { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 4px; vertical-align: -1px; }
.axis-label { fill: var(--muted); font-size: 10px; }
.gridline { stroke: var(--grid); stroke-width: 1; }
.dlabel { fill: var(--ink-2); font-size: 11px; }
ul.mis { margin: 0; padding-left: 18px; }
</style>
</head>
<body>
<header>
  <h1 id="title"></h1>
  <div class="sub" id="sub"></div>
</header>
<div class="bar" id="counts"></div>
<div class="bar">
  <span class="chip"><span class="sw" style="border-color:var(--ink-2)"></span>实线框 = 实测</span>
  <span class="chip"><span class="sw inferred" style="border-color:var(--ink-2)"></span>虚线框 = 推断</span>
  <span class="chip">框内小折线 = 每次测试的平均分（0–3）</span>
  <span class="chip">主题 <select id="topic"><option value="">全部</option></select></span>
  <span class="chip">点击知识点看详情；悬停高亮它的先修链和依赖链</span>
</div>
<div class="layout">
  <div class="canvas"><svg id="g" role="img" aria-label="知识点状态图"></svg></div>
  <aside id="panel" aria-live="polite"></aside>
</div>
<details>
  <summary>表格视图</summary>
  <table id="tbl"></table>
</details>
<div class="tip" id="tip"></div>
<script id="data" type="application/json">__DATA__</script>
<script>
const D = JSON.parse(document.getElementById('data').textContent);
const NS = 'http://www.w3.org/2000/svg';
const MODE_VAR = {closed: 'var(--m-closed)', open: 'var(--m-open)', ai: 'var(--m-ai)'};
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const el = (tag, attrs, parent) => {
  const e = document.createElementNS(NS, tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  if (parent) parent.appendChild(e);
  return e;
};
const byId = Object.fromEntries(D.nodes.map(n => [n.id, n]));

document.getElementById('title').textContent = D.course + ' · 知识点状态图';
document.getElementById('sub').textContent = `生成于 ${D.generated} · 共 ${D.nodes.length} 个知识点 · 先修在左，依赖它的在右`;
document.getElementById('counts').innerHTML = D.counts.map(([k, label, mark, n]) => {
  const color = {known: 'good', inferred_known: 'good', unknown: 'bad', inferred_unknown: 'bad', pending: 'warn', untested: 'none'}[k];
  const inferred = k.startsWith('inferred') ? ' inferred' : '';
  return `<span class="chip"><span class="sw${inferred}" style="border-color:var(--${color})"></span>${esc(mark)} ${esc(label)} <b>${n}</b></span>`;
}).join('');
const sel = document.getElementById('topic');
D.topics.forEach(t => { const o = document.createElement('option'); o.value = t; o.textContent = t; sel.appendChild(o); });

const svg = document.getElementById('g');
svg.setAttribute('width', D.width); svg.setAttribute('height', D.height);
svg.setAttribute('viewBox', `0 0 ${D.width} ${D.height}`);
const defs = el('defs', {}, svg);
const marker = el('marker', {id: 'arrow', viewBox: '0 0 8 8', refX: '7', refY: '4', markerWidth: '7', markerHeight: '7', orient: 'auto'}, defs);
el('path', {d: 'M0,0 L8,4 L0,8 z', class: 'arrowhead'}, marker);
D.layers.forEach(L => { el('text', {x: L.x, y: 30, class: 'colhead'}, svg).textContent = L.label; });

const edgeG = el('g', {}, svg), nodeG = el('g', {}, svg);
const edges = D.edges.map(([a, b]) => {
  const s = byId[a], t = byId[b];
  const x1 = s.x + D.W, y1 = s.y + D.H / 2, x2 = t.x - 1, y2 = t.y + D.H / 2;
  const dx = Math.max(40, (x2 - x1) / 2);
  const p = el('path', {d: `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`, class: 'edge', 'marker-end': 'url(#arrow)'}, edgeG);
  return {a, b, p};
});

function spark(g, vals) {
  const x0 = D.W - 64, w = 52, y0 = 30, h = 14;
  const X = i => vals.length === 1 ? x0 + w : x0 + i * w / (vals.length - 1);
  const Y = v => y0 + h - v / 3 * h;
  el('line', {x1: x0, x2: x0 + w, y1: y0 + h, y2: y0 + h, class: 'sparkbase'}, g);
  if (vals.length > 1) el('polyline', {points: vals.map((v, i) => `${X(i)},${Y(v)}`).join(' '), class: 'spark'}, g);
  el('circle', {cx: X(vals.length - 1), cy: Y(vals[vals.length - 1]), r: 2.5, class: 'sparkdot'}, g);
}

const tip = document.getElementById('tip');
D.nodes.forEach(n => {
  const g = el('g', {class: `node st-${n.status}${n.measured ? '' : ' inferred'}`, transform: `translate(${n.x},${n.y})`, tabindex: '0', role: 'button', 'aria-label': `${n.name}：${n.status_label}`}, nodeG);
  el('rect', {width: D.W, height: D.H, rx: 8, class: 'box'}, g);
  el('text', {x: 10, y: 21, class: 'icon'}, g).textContent = n.icon;
  el('text', {x: 28, y: 21, class: 'name' + (n.importance === 'deep' ? ' deep' : '')}, g).textContent = n.label;
  el('text', {x: 28, y: 41, class: 'stlabel'}, g).textContent = n.status_short;
  if (n.trend.length) spark(g, n.trend);
  n.g = g;
  g.addEventListener('mouseenter', () => focusNode(n.id));
  g.addEventListener('mouseleave', unfocus);
  g.addEventListener('mousemove', e => moveTip(e, n));
  g.addEventListener('click', () => show(n.id));
  g.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); show(n.id); } });
  g.addEventListener('focus', () => focusNode(n.id));
  g.addEventListener('blur', unfocus);
});

function focusNode(id) {
  const n = byId[id];
  const up = new Set([id, ...n.up]), down = new Set([id, ...n.down]);
  D.nodes.forEach(m => m.g.classList.toggle('dim', !up.has(m.id) && !down.has(m.id)));
  edges.forEach(e => {
    const on = (up.has(e.a) && up.has(e.b)) || (down.has(e.a) && down.has(e.b));
    e.p.classList.toggle('on', on); e.p.classList.toggle('dim', !on);
  });
}
function unfocus() {
  D.nodes.forEach(m => m.g.classList.remove('dim'));
  edges.forEach(e => e.p.classList.remove('on', 'dim'));
  tip.style.display = 'none';
}
function moveTip(e, n) {
  tip.innerHTML = `<b>${esc(n.name)}</b><br>${esc(n.status_label)} · ${esc(n.importance_label)}` + (n.desc ? `<br>${esc(n.desc)}` : '');
  tip.style.display = 'block';
  const x = Math.min(e.clientX + 14, window.innerWidth - tip.offsetWidth - 8);
  const y = Math.min(e.clientY + 14, window.innerHeight - tip.offsetHeight - 8);
  tip.style.left = x + 'px'; tip.style.top = y + 'px';
}

function chart(n) {
  const w = 288, h = 130, l = 24, r = 52, t = 10, b = 24;
  const k = n.dates.length;
  const X = i => k === 1 ? l + (w - l - r) / 2 : l + i * (w - l - r) / (k - 1);
  const Y = v => t + (h - t - b) * (1 - v / 3);
  let s = `<svg width="${w}" height="${h}" viewBox="0 0 ${w} ${h}" role="img" aria-label="分数趋势">`;
  for (let v = 0; v <= 3; v++) s += `<line class="gridline" x1="${l}" x2="${w - r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="axis-label" x="${l - 8}" y="${Y(v) + 3}" text-anchor="end">${v}</text>`;
  n.dates.forEach((d, i) => { if (k <= 6 || i === 0 || i === k - 1) s += `<text class="axis-label" x="${X(i)}" y="${h - 6}" text-anchor="middle">${d.slice(5)}</text>`; });
  const labels = [];
  D.modes.forEach(([m, label]) => {
    const pts = n.modes[m];
    if (!pts.length) return;
    if (pts.length > 1) s += `<polyline fill="none" stroke="${MODE_VAR[m]}" stroke-width="2" stroke-linejoin="round" points="${pts.map(([i, v]) => `${X(i)},${Y(v)}`).join(' ')}"/>`;
    pts.forEach(([i, v]) => { s += `<circle cx="${X(i)}" cy="${Y(v)}" r="4" fill="${MODE_VAR[m]}" stroke="var(--surface)" stroke-width="2"><title>${label} ${n.dates[i]}：${v}</title></circle>`; });
    labels.push({label, y: Y(pts[pts.length - 1][1])});
  });
  // 直接标签放在右侧留白，按最近一次的分数排位并错开，避免重叠
  labels.sort((a, b) => a.y - b.y);
  for (let i = 1; i < labels.length; i++) labels[i].y = Math.max(labels[i].y, labels[i - 1].y + 13);
  const over = labels.length ? labels[labels.length - 1].y - (h - b) : 0;
  if (over > 0) labels.forEach(l => { l.y -= over; });
  labels.forEach(l => { s += `<text class="dlabel" x="${w - r + 8}" y="${l.y + 4}">${l.label}</text>`; });
  return s + '</svg>';
}

function links(ids) {
  return ids.length ? ids.map(i => `<span class="link" data-id="${esc(i)}">${esc(byId[i].name)}</span>`).join('、') : '—';
}
function show(id) {
  const n = byId[id];
  let s = `<button class="close" aria-label="关闭">×</button><h2>${esc(n.name)}</h2><p class="meta">${esc(n.topic)} · ${esc(n.importance_label)}${n.foundation ? ' · 基础补充' : ''}</p>`;
  s += `<p><b>${esc(n.icon)} ${esc(n.status_label)}</b></p>`;
  if (n.desc) s += `<p>${esc(n.desc)}</p>`;
  if (n.due) s += `<p class="meta">下次复习：${esc(n.due)}</p>`;
  s += '<h3>分数趋势</h3>';
  if (n.dates.length) {
    s += '<div class="legend">' + D.modes.filter(([m]) => n.modes[m].length).map(([m, label]) => `<span><i style="background:${MODE_VAR[m]}"></i>${label}</span>`).join('') + '</div>';
    s += chart(n);
    s += '<table><tr><th>日期</th>' + D.modes.map(([, label]) => `<th>${label}</th>`).join('') + '<th>结论</th></tr>';
    n.dates.forEach((d, i) => {
      s += `<tr><td class="num">${d}</td>` + D.modes.map(([m]) => { const p = n.modes[m].find(([j]) => j === i); return `<td class="num">${p ? p[1] : '—'}</td>`; }).join('') + `<td>${esc(n.decisions[i])}</td></tr>`;
    });
    s += '</table>';
  } else {
    s += `<p class="hint">${n.measured ? '' : '还没有实测记录' + (n.status.startsWith('inferred') ? '，当前状态是推断出来的' : '')}</p>`;
  }
  if (n.miscon.length) s += '<h3>误解记录</h3><ul class="mis">' + n.miscon.map(m => `<li>${esc(m)}</li>`).join('') + '</ul>';
  s += `<h3>先修</h3><p>${links(n.prereqs)}</p><h3>依赖它的</h3><p>${links(n.children)}</p>`;
  const panel = document.getElementById('panel');
  panel.innerHTML = s;
  panel.classList.add('open');
  panel.querySelector('.close').addEventListener('click', () => panel.classList.remove('open'));
  panel.querySelectorAll('.link').forEach(a => a.addEventListener('click', () => show(a.dataset.id)));
}

document.addEventListener('keydown', e => { if (e.key === 'Escape') document.getElementById('panel').classList.remove('open'); });
sel.addEventListener('change', () => {
  D.nodes.forEach(n => n.g.classList.toggle('off', !!sel.value && n.topic !== sel.value));
});

const tbl = document.getElementById('tbl');
tbl.innerHTML = '<tr><th>主题</th><th>知识点</th><th>重要程度</th><th>状态</th>' + D.modes.map(([, l]) => `<th>${l}</th>`).join('') + '<th>下次复习</th></tr>' +
  [...D.nodes].sort((a, b) => a.topic.localeCompare(b.topic) || a.x - b.x).map(n =>
    `<tr><td>${esc(n.topic)}</td><td>${esc(n.name)}</td><td>${esc(n.importance_label)}</td><td>${esc(n.icon)} ${esc(n.status_label)}</td>` +
    n.table.map(v => `<td class="num">${esc(v)}</td>`).join('') + `<td class="num">${esc(n.due || '—')}</td></tr>`).join('');
</script>
</body>
</html>
"""

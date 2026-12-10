#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把行程表(TSV/CSV)转成可点击的 Google Maps 路线校验链接。

覆盖徒步、公共交通(公交/地铁/火车/长途汽车)、自驾、骑行。

用法:
    python gen_links.py routes.tsv                  # 生成 routes.html
    python gen_links.py routes.tsv -o out.html      # 指定输出
    python gen_links.py routes.tsv --print          # 同时在终端打印纯链接
    python gen_links.py routes.tsv --hl en --gl US  # 换页面语言/区域

只用标准库，不联网、不调用任何 API。生成的链接是 Google 官方文档化的
Maps URLs 形式(免 key)。出发/到达时间需要在页面上手动设置 —— Maps URLs
规范不支持时间参数,表格里会把日期和星期几列出来供你照着填。
"""

from __future__ import annotations

import argparse
import csv
import html
import sys
from datetime import date as _date
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode

MAPS_DIR = "https://www.google.com/maps/dir/"
MAPS_SEARCH = "https://www.google.com/maps/search/"

# 列名别名 -> 规范列名
ALIASES = {
    "id": "id", "编号": "id", "序号": "id", "no": "id",
    "origin": "origin", "from": "origin", "起点": "origin", "出发地": "origin", "出发": "origin",
    "destination": "destination", "dest": "destination", "to": "destination",
    "终点": "destination", "目的地": "destination", "到达地": "destination",
    "mode": "mode", "travelmode": "mode", "交通方式": "mode", "方式": "mode",
    "date": "date", "日期": "date",
    "time": "time", "时间": "time", "时刻": "time",
    "waypoints": "waypoints", "via": "waypoints", "途经": "waypoints", "经停": "waypoints",
    "note": "note", "备注": "note", "说明": "note",
}

# 交通方式别名 -> Maps URLs 的 travelmode 值
MODE_MAP = {
    "transit": "transit", "公共交通": "transit", "公交": "transit", "地铁": "transit",
    "火车": "transit", "train": "transit", "rail": "transit", "高铁": "transit",
    "新干线": "transit", "bus": "transit", "巴士": "transit", "客车": "transit",
    "ferry": "transit", "渡轮": "transit", "船": "transit",
    "driving": "driving", "drive": "driving", "car": "driving", "自驾": "driving",
    "开车": "driving", "打车": "driving", "taxi": "driving", "包车": "driving",
    "walking": "walking", "walk": "walking", "步行": "walking", "走路": "walking",
    "bicycling": "bicycling", "bike": "bicycling", "cycling": "bicycling",
    "骑行": "bicycling", "自行车": "bicycling", "单车": "bicycling",
    "two-wheeler": "two-wheeler", "摩托": "two-wheeler", "scooter": "two-wheeler",
}

MODE_LABEL = {
    "transit": "公共交通", "driving": "自驾", "walking": "步行",
    "bicycling": "骑行", "two-wheeler": "两轮车",
}

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]

DATE_FORMATS = ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d", "%Y年%m月%d日", "%m/%d/%Y", "%d/%m/%Y")


class Row:
    """一条待验证的行程。"""

    __slots__ = ("id", "origin", "destination", "mode", "raw_mode", "date",
                 "time", "waypoints", "note", "url", "warnings")

    def __init__(self) -> None:
        self.id = ""
        self.origin = ""
        self.destination = ""
        self.mode = "transit"
        self.raw_mode = ""
        self.date: _date | None = None
        self.time = ""
        self.waypoints: list[str] = []
        self.note = ""
        self.url = ""
        self.warnings: list[str] = []

    @property
    def date_label(self) -> str:
        if self.date is None:
            return ""
        return f"{self.date.isoformat()} {WEEKDAYS[self.date.weekday()]}"

    @property
    def when_label(self) -> str:
        """页面上需要手动填的时间，拼成一句提示。"""
        parts = [p for p in (self.date_label, self.time) if p]
        return " ".join(parts)


def sniff_delimiter(sample: str) -> str:
    """TSV 优先：地名里逗号很常见（"Paris, France"），制表符几乎不会出现。"""
    first = sample.splitlines()[0] if sample.splitlines() else ""
    if "\t" in first:
        return "\t"
    if ";" in first and "," not in first:
        return ";"
    return ","


def normalize_header(name: str) -> str:
    key = name.strip().lstrip("\ufeff").lower().replace(" ", "").replace("_", "")
    return ALIASES.get(key, key)


def parse_date(text: str) -> tuple[_date | None, str | None]:
    text = text.strip()
    if not text:
        return None, None
    # 允许 "2026-04-02 09:00" 这种带时间的写法，只取日期部分
    head = text.replace("T", " ").split()[0]
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(head, fmt).date(), None
        except ValueError:
            continue
    return None, f"日期 {text!r} 无法解析，已忽略"


def extract_time(date_cell: str, time_cell: str) -> str:
    """时间可以单列给，也可以混在 date 列里(如 2026-04-02T09:00)。"""
    time_cell = time_cell.strip()
    if time_cell:
        return time_cell
    parts = date_cell.replace("T", " ").split()
    return parts[1] if len(parts) > 1 else ""


def maps_dir_url(row: Row, hl: str, gl: str) -> str:
    params = {
        "api": "1",
        "origin": row.origin,
        "destination": row.destination,
        "travelmode": row.mode,
        "hl": hl,
        "gl": gl,
    }
    if row.waypoints:
        params["waypoints"] = "|".join(row.waypoints)
    # quote_via=quote 让空格变 %20、中文按 UTF-8 转义；千万别手工拼字符串
    return MAPS_DIR + "?" + urlencode(params, quote_via=quote)


def place_url(name: str, hl: str, gl: str) -> str:
    """单个地点的确认链接，用来排查地名歧义。"""
    return MAPS_SEARCH + "?" + urlencode(
        {"api": "1", "query": name, "hl": hl, "gl": gl}, quote_via=quote
    )


def load_rows(path: Path, hl: str, gl: str) -> list[Row]:
    text = path.read_text(encoding="utf-8-sig")
    if not text.strip():
        raise SystemExit(f"{path} 是空文件")
    delim = sniff_delimiter(text)
    reader = csv.DictReader(text.splitlines(), delimiter=delim)
    if reader.fieldnames is None:
        raise SystemExit(f"{path} 没有表头行")

    fieldmap = {name: normalize_header(name) for name in reader.fieldnames}
    canon = set(fieldmap.values())
    for required in ("origin", "destination"):
        if required not in canon:
            raise SystemExit(
                f"缺少必需列 {required!r}。当前表头: {reader.fieldnames}\n"
                f"可用别名见 gen_links.py 里的 ALIASES。"
            )

    rows: list[Row] = []
    for lineno, raw in enumerate(reader, start=2):
        cell = {}
        for src, value in raw.items():
            if src is None:
                continue
            cell[fieldmap[src]] = (value or "").strip()

        if not cell.get("origin") and not cell.get("destination"):
            continue  # 跳过空行

        row = Row()
        row.origin = cell.get("origin", "")
        row.destination = cell.get("destination", "")
        row.id = cell.get("id") or str(len(rows) + 1)
        row.note = cell.get("note", "")

        raw_mode = cell.get("mode", "")
        row.raw_mode = raw_mode
        if raw_mode:
            key = raw_mode.strip().lower()
            if key in MODE_MAP:
                row.mode = MODE_MAP[key]
            else:
                row.warnings.append(f"交通方式 {raw_mode!r} 不认识，按公共交通处理")

        date_cell = cell.get("date", "")
        row.date, date_warn = parse_date(date_cell)
        if date_warn:
            row.warnings.append(date_warn)
        row.time = extract_time(date_cell, cell.get("time", ""))

        wp = cell.get("waypoints", "")
        if wp:
            row.waypoints = [w.strip() for w in wp.replace("|", ";").split(";") if w.strip()]
            if len(row.waypoints) > 9:
                row.warnings.append("途经点超过 9 个，Google Maps 会截断")

        if not row.origin or not row.destination:
            row.warnings.append(f"第 {lineno} 行起点或终点为空")

        row.url = maps_dir_url(row, hl, gl)
        if row.mode == "transit" and row.date is not None:
            row.warnings.append("打开后需在页面时间面板手动设置出发/到达时间，否则按“现在”计算")

        rows.append(row)

    if not rows:
        raise SystemExit(f"{path} 里没有有效数据行")
    return rows


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
  :root { color-scheme: light dark; --bd: #d5dbdb; }
  body { font-family: "Segoe UI", "Microsoft YaHei", system-ui, sans-serif;
         margin: 0; padding: 24px; line-height: 1.5; color: #16191f; background: #fff; }
  h1 { font-size: 20px; margin: 0 0 4px; }
  .meta { color: #545b64; font-size: 13px; margin-bottom: 16px; }
  .tips { background: #f2f8fd; border-left: 4px solid #0972d3; padding: 12px 16px;
          font-size: 13px; margin-bottom: 20px; }
  .tips ul { margin: 6px 0 0; padding-left: 20px; }
  .tips summary { cursor: pointer; font-weight: 600; }
  .bar { display: flex; gap: 12px; align-items: center; flex-wrap: wrap; margin-bottom: 12px; }
  button { font: inherit; padding: 6px 14px; border: 1px solid #0972d3; background: #0972d3;
           color: #fff; border-radius: 4px; cursor: pointer; }
  button.ghost { background: #fff; color: #0972d3; }
  button:focus-visible { outline: 3px solid #f90; outline-offset: 2px; }
  #summary { font-size: 13px; color: #545b64; }
  table { border-collapse: collapse; width: 100%; font-size: 13px; }
  caption { text-align: left; font-size: 13px; color: #545b64; padding-bottom: 8px; }
  th, td { border: 1px solid var(--bd); padding: 8px 10px; text-align: left; vertical-align: top; }
  thead th { position: sticky; top: 0; background: #f2f3f3; z-index: 1; }
  tbody tr:nth-child(even) { background: #fafafa; }
  tr.done { background: #f0fbf4 !important; }
  tr.bad { background: #fdf3f1 !important; }
  a { color: #0972d3; }
  a.open { font-weight: 600; white-space: nowrap; }
  .sub { color: #656d78; font-size: 12px; }
  .warn { color: #8a5300; font-size: 12px; display: block; margin-top: 4px; }
  .when { font-variant-numeric: tabular-nums; white-space: nowrap; }
  input[type=text], select, textarea { font: inherit; padding: 4px 6px; border: 1px solid #aab7b8;
                             border-radius: 3px; background: #fff; color: inherit; width: 100%;
                             box-sizing: border-box; }
  input[type=text] { min-width: 90px; }
  textarea { min-height: 3.4em; line-height: 1.4; resize: vertical; display: block; }
  td.ck { min-width: 200px; }
  .u { font-size: 11px; color: #7d8998; word-break: break-all; display: block; margin-top: 4px; }
  @media (prefers-color-scheme: dark) {
    :root { --bd: #414d5c; }
    body { background: #16191f; color: #e9ebed; }
    .tips { background: #192534; border-color: #539fe5; }
    thead th { background: #232f3e; }
    tbody tr:nth-child(even) { background: #1b232d; }
    tr.done { background: #1c2b22 !important; }
    tr.bad { background: #2b1d1b !important; }
    a, button.ghost { color: #539fe5; }
    button.ghost { background: transparent; border-color: #539fe5; }
    input[type=text], select, textarea { background: #16191f; color: #e9ebed; border-color: #5f6b7a; }
  }

  /* 手机：表格拆成卡片，避免横向滚动 */
  @media (max-width: 640px) {
    body { padding: 12px; }
    h1 { font-size: 18px; }
    .meta { font-size: 12px; margin-bottom: 12px; }
    .tips { margin-bottom: 14px; padding: 10px 12px; }
    caption { display: none; }
    table, tbody, tr, td { display: block; width: auto; }
    thead { display: none; }
    tbody tr { border: 1px solid var(--bd); border-radius: 10px;
               padding: 12px 14px; margin: 0 0 14px; background: transparent; }
    tbody tr:nth-child(even) { background: transparent; }
    td { border: none; padding: 5px 0; }
    td::before { content: attr(data-label); display: block; font-size: 11px;
                 letter-spacing: .04em; color: #656d78; margin-bottom: 2px; }
    td.idx { display: inline-block; color: #656d78; font-size: 12px; padding: 0 0 4px; }
    td.idx::before { display: inline; content: "#"; margin: 0; font-size: inherit; }
    td.od::before { display: none; }
    td.od { font-size: 15px; font-weight: 600; line-height: 1.45; padding-bottom: 8px; }
    td.link a.open { display: block; text-align: center; text-decoration: none;
                     padding: 12px; margin-top: 2px; border: 1px solid #0972d3;
                     border-radius: 8px; white-space: normal; }
    .u { display: none; }
    /* 16px 以上可避免 iOS 聚焦时自动放大 */
    input[type=text], select, textarea { padding: 10px 8px; font-size: 16px; }
    textarea { min-height: 4.4em; }
    td.ck { min-width: 0; }
    .bar { gap: 8px; }
    button { padding: 10px 16px; }
  }
</style>
</head>
<body>
<h1>__TITLE__</h1>
<p class="meta">来源 <code>__SOURCE__</code> · 共 __COUNT__ 条 · 生成于 __GENERATED__</p>

<details class="tips" id="tips" open>
  <summary>验证流程</summary>
  <ul>
    <li>点“打开”查看路线。<strong>手机上会直接唤起 Google Maps App</strong>，在 App 里改出发日期时间比网页顺手。</li>
    <li>公共交通务必把日期改成“计划日期”的值，否则看到的是“现在出发”的班次。</li>
    <li>把结果填进“实际耗时”，在“结论”里选通过/存疑/失败。填写内容存在这台设备的浏览器本地，刷新不丢。</li>
    <li>地名有歧义时（同名城市、模糊路名），点路线里的起点或终点确认 Google 认成了哪里。</li>
    <li>中国大陆的铁路和长途汽车班次 Google Maps 基本没有数据，这类行程请用 12306 或客运官网核对。</li>
  </ul>
</details>

<div class="bar">
  <button type="button" id="export">导出结果 TSV</button>
  <button type="button" class="ghost" id="reset">清空填写</button>
  <span id="summary" role="status" aria-live="polite"></span>
</div>

<table>
  <caption>逐条核对行程；“实际耗时”填你在 Google 上看到的结果。</caption>
  <thead>
    <tr>
      <th scope="col">#</th>
      <th scope="col">起点 → 终点</th>
      <th scope="col">方式</th>
      <th scope="col">计划日期</th>
      <th scope="col">链接</th>
      <th scope="col">实际耗时</th>
      <th scope="col">结论</th>
      <th scope="col">核对备注</th>
    </tr>
  </thead>
  <tbody>
__ROWS__
  </tbody>
</table>

<script>
(function () {
  var KEY = "mapcheck:" + document.title;
  var state = {};
  try { state = JSON.parse(localStorage.getItem(KEY) || "{}"); } catch (e) { state = {}; }

  // 手机首屏别被说明占满，窄屏默认收起
  if (window.matchMedia("(max-width: 640px)").matches) {
    document.getElementById("tips").open = false;
  }

  var fields = Array.prototype.slice.call(document.querySelectorAll("[data-row]"));

  function save() {
    state = {};
    fields.forEach(function (el) {
      var id = el.dataset.row, k = el.dataset.field;
      if (!el.value) return;
      (state[id] = state[id] || {})[k] = el.value;
    });
    try { localStorage.setItem(KEY, JSON.stringify(state)); } catch (e) {}
  }

  function paint() {
    document.querySelectorAll("tr[data-id]").forEach(function (tr) {
      var sel = tr.querySelector("[data-field=status]");
      tr.classList.toggle("done", sel.value === "pass");
      tr.classList.toggle("bad", sel.value === "fail" || sel.value === "doubt");
    });
    var counts = { pass: 0, fail: 0, doubt: 0, "": 0 };
    document.querySelectorAll("[data-field=status]").forEach(function (s) {
      counts[s.value] = (counts[s.value] || 0) + 1;
    });
    document.getElementById("summary").textContent =
      "通过 " + counts.pass + " · 存疑 " + counts.doubt +
      " · 失败 " + counts.fail + " · 未验证 " + counts[""];
  }

  fields.forEach(function (el) {
    var saved = state[el.dataset.row];
    if (saved && saved[el.dataset.field] != null) el.value = saved[el.dataset.field];
    el.addEventListener("change", function () { save(); paint(); });
    el.addEventListener("input", save);
  });
  paint();

  document.getElementById("export").addEventListener("click", function () {
    var head = ["id", "origin", "destination", "mode", "date",
                "actual", "status", "check_note", "url"];
    var lines = [head.join("\\t")];
    document.querySelectorAll("tr[data-id]").forEach(function (tr) {
      function f(name) {
        var el = tr.querySelector("[data-field=" + name + "]");
        return (el ? el.value : "").replace(/[\\t\\r\\n]+/g, " ");
      }
      lines.push([tr.dataset.id, tr.dataset.origin, tr.dataset.destination,
                  tr.dataset.mode, tr.dataset.date,
                  f("actual"), f("status"), f("checknote"), tr.dataset.url].join("\\t"));
    });
    var blob = new Blob([lines.join("\\n")], { type: "text/tab-separated-values;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "verify_result.tsv";
    a.click();
    URL.revokeObjectURL(a.href);
  });

  document.getElementById("reset").addEventListener("click", function () {
    if (!confirm("清空所有已填写的实际耗时和结论？")) return;
    fields.forEach(function (el) { el.value = ""; });
    save(); paint();
  });
})();
</script>
</body>
</html>
"""

ROW_TEMPLATE = """    <tr data-id="{id_attr}" data-origin="{o_attr}" data-destination="{d_attr}" \
data-mode="{m_attr}" data-date="{date_attr}" data-url="{url_attr}">
      <td class="idx" data-label="#">{id}</td>
      <td class="od" data-label="路线">{od}{note}</td>
      <td data-label="方式">{mode}</td>
      <td class="when" data-label="计划日期">{when}</td>
      <td class="link" data-label="链接"><a class="open" href="{url}" target="_blank" rel="noopener noreferrer">打开 ↗</a>{warn}<span class="u">{url_text}</span></td>
      <td data-label="实际耗时"><input type="text" data-row="{id_attr}" data-field="actual" \
aria-label="第 {id} 条实际耗时" placeholder="如 2h40m"></td>
      <td data-label="结论"><select data-row="{id_attr}" data-field="status" aria-label="第 {id} 条结论">
        <option value="">未验证</option><option value="pass">通过</option>
        <option value="doubt">存疑</option><option value="fail">失败</option></select></td>
      <td class="ck" data-label="核对备注"><textarea data-row="{id_attr}" data-field="checknote" rows="2" \
aria-label="第 {id} 条核对备注" placeholder="班次/换乘/问题"></textarea></td>
    </tr>"""


def render_html(rows: list[Row], source: str, hl: str, gl: str, title: str) -> str:
    chunks = []
    for r in rows:
        od = (
            f'<a href="{html.escape(place_url(r.origin, hl, gl))}" target="_blank" '
            f'rel="noopener noreferrer">{html.escape(r.origin)}</a> → '
            f'<a href="{html.escape(place_url(r.destination, hl, gl))}" target="_blank" '
            f'rel="noopener noreferrer">{html.escape(r.destination)}</a>'
        )
        if r.waypoints:
            od += f'<span class="sub"><br>途经 {html.escape(" → ".join(r.waypoints))}</span>'
        note = f'<span class="sub"><br>{html.escape(r.note)}</span>' if r.note else ""
        warn = "".join(f'<span class="warn">⚠ {html.escape(w)}</span>' for w in r.warnings)
        mode_label = MODE_LABEL.get(r.mode, r.mode)
        if r.raw_mode and r.raw_mode.strip().lower() not in (r.mode, mode_label):
            mode_label += f'<span class="sub"><br>{html.escape(r.raw_mode)}</span>'

        chunks.append(
            ROW_TEMPLATE.format(
                id=html.escape(r.id),
                id_attr=html.escape(r.id, quote=True),
                o_attr=html.escape(r.origin, quote=True),
                d_attr=html.escape(r.destination, quote=True),
                m_attr=html.escape(r.mode, quote=True),
                date_attr=html.escape(r.date_label, quote=True),
                url_attr=html.escape(r.url, quote=True),
                od=od,
                note=note,
                mode=mode_label,
                when=html.escape(r.when_label) or '<span class="sub">未指定</span>',
                url=html.escape(r.url, quote=True),
                url_text=html.escape(r.url),
                warn=warn,
            )
        )

    return (
        HTML_TEMPLATE.replace("__ROWS__", "\n".join(chunks))
        .replace("__TITLE__", html.escape(title))
        .replace("__SOURCE__", html.escape(source))
        .replace("__COUNT__", str(len(rows)))
        .replace("__GENERATED__", datetime.now().strftime("%Y-%m-%d %H:%M"))
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        description="把行程 TSV/CSV 转成可点击的 Google Maps 路线校验链接。"
    )
    ap.add_argument("input", type=Path, help="输入的 TSV 或 CSV 文件")
    ap.add_argument("-o", "--output", type=Path, help="输出 HTML，默认与输入同名")
    ap.add_argument("--hl", default="zh-CN", help="页面语言，默认 zh-CN（可用 en）")
    ap.add_argument("--gl", default="US", help="区域偏好，默认 US")
    ap.add_argument("--title", help="报告标题，默认用输入文件名")
    ap.add_argument("--print", dest="do_print", action="store_true",
                    help="同时在终端打印纯链接列表")
    args = ap.parse_args(argv)

    if not args.input.is_file():
        raise SystemExit(f"找不到输入文件: {args.input}")

    rows = load_rows(args.input, args.hl, args.gl)
    out = args.output or args.input.with_suffix(".html")
    title = args.title or f"行程验证 · {args.input.stem}"
    out.write_text(render_html(rows, args.input.name, args.hl, args.gl, title),
                   encoding="utf-8")

    if args.do_print:
        for r in rows:
            when = r.when_label or "未指定日期"
            print(f"[{r.id}] {r.origin} → {r.destination} "
                  f"({MODE_LABEL.get(r.mode, r.mode)}, {when})")
            print(f"    {r.url}")

    warned = sum(1 for r in rows if r.warnings)
    print(f"\n已生成 {out}  ({len(rows)} 条，{warned} 条带提示)", file=sys.stderr)
    print(f"用浏览器打开: {out.resolve()}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

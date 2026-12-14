"""Нормализация assets/russia_raw.svg под 82 региона РФ из backend/app/data/regions.json.

Москва, Санкт-Петербург и Севастополь объединены со своими окружающими регионами
(RU-MOS, RU-LEN, RU-CR).

Генерирует:
  1) frontend/src/data/russiaMapData.json — геометрия 82 регионов, центроиды,
     озёра и полосы триколора.
  2) assets/map_preview.html — автономная интерактивная страница для визуальной проверки
     точности сопоставления всех 82 регионов.

Запуск:
  python backend/scripts/normalize_svg.py
"""

from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[2]
RAW_SVG_PATH = ROOT_DIR / "assets" / "russia_raw.svg"
REGIONS_JSON_PATH = ROOT_DIR / "backend" / "app" / "data" / "regions.json"
OUT_MAP_JSON_PATH = ROOT_DIR / "frontend" / "src" / "data" / "russiaMapData.json"
OUT_PREVIEW_HTML_PATH = ROOT_DIR / "assets" / "map_preview.html"

# Специальные виртуальные ID полигонов, извлекаемые разбиением контуров:
# - 999: Чукотский АО (внутренний контур poly=99[:389], слившийся с внешней границей из-за 1px разрыва)
# - 1491: Липецкая область (восточная часть poly=149[27:84])
# - 1492: Курская область (западная часть poly=149[83:] + poly=149[:28])
CHUKOTKA_POLY_ID = 999
LIPETSK_POLY_ID = 1491
KURSK_POLY_ID = 1492

# Точная таблица соответствия полигонов <g id="borders"> субъектам РФ (проверена графовым изоморфизмом)
REGION_POLYGON_MAP: dict[str, list[int]] = {
    # СЗФО
    "RU-KGD": [40],
    "RU-MUR": [183],
    "RU-KR": [180],
    "RU-LEN": [177],
    "RU-PSK": [172],
    "RU-NGR": [168],
    "RU-VLG": [167],
    "RU-ARK": [175, 53, 93, 95, 76, 78, 80, 91],  # материк + Новая Земля + Земля Франца-Иосифа
    "RU-NEN": [178, 32, 24],  # материк + о. Колгуев + о. Вайгач
    "RU-KO": [166],
    # ЦФО
    "RU-SMO": [164],
    "RU-TVE": [165],
    "RU-YAR": [162],
    "RU-KOS": [158],
    "RU-IVA": [154],
    "RU-VLA": [155],
    "RU-MOS": [161, 20],  # Московская область вместе с территорией Москвы
    "RU-KLU": [157],
    "RU-BRY": [159],
    "RU-ORL": [152],
    "RU-TUL": [153],
    "RU-RYA": [148],
    "RU-KRS": [KURSK_POLY_ID],
    "RU-LIP": [LIPETSK_POLY_ID],
    "RU-BEL": [145],
    "RU-TAM": [144],
    "RU-VOR": [141],
    # ЮФО и СКФО
    "RU-CR": [15],
    "RU-KDA": [127],
    "RU-AD": [7],
    "RU-ROS": [131],
    "RU-VGG": [133],
    "RU-AST": [118],
    "RU-KL": [119],
    "RU-STA": [117],
    "RU-KC": [114],
    "RU-KB": [111],
    "RU-SE": [107, 108],  # основная часть + Моздокский район
    "RU-IN": [103],
    "RU-CE": [106],
    "RU-DA": [109],
    # ПФО
    "RU-NIZ": [150],
    "RU-KIR": [156],
    "RU-ME": [146],
    "RU-CU": [140],
    "RU-MO": [143],
    "RU-PNZ": [138],
    "RU-ULY": [136],
    "RU-SAR": [134],
    "RU-SAM": [129],
    "RU-TA": [137],
    "RU-UD": [142],
    "RU-PER": [151],
    "RU-BA": [132],
    "RU-ORE": [126],
    # УФО
    "RU-CHE": [124],
    "RU-KGN": [121],
    "RU-SVE": [147],
    "RU-TYU": [130],
    "RU-KHM": [160],
    "RU-YAN": [174, 37],  # материк + о. Белый
    # СФО
    "RU-OMS": [122],
    "RU-TOM": [128],
    "RU-NVS": [115],
    "RU-ALT": [102],
    "RU-AL": [100],
    "RU-KEM": [113],
    "RU-KK": [105],
    "RU-TY": [101],
    "RU-KYA": [182, 71, 72, 74, 59, 42, 176],  # материк + Северная Земля + прибрежные о-ва
    "RU-IRK": [139],
    # ДФО
    "RU-BU": [116],
    "RU-ZAB": [120],
    "RU-SA": [184, 61, 65, 49, 51],  # материк + Новосибирские о-ва
    "RU-AMU": [123],
    "RU-YEV": [104],
    "RU-KHA": [163, 13],  # материк + Шантарские о-ва
    "RU-PRI": [112],
    "RU-SAK": [135, 18, 9, 3, 1],  # Сахалин + Курильские о-ва
    "RU-MAG": [179],
    "RU-KAM": [185, 34, 22],  # Камчатка + о. Карагинский + Командорские о-ва
    "RU-CHU": [CHUKOTKA_POLY_ID, 97],  # Чукотка + о. Врангеля
}

# Крупные озёра (декоративный слой воды поверх карты)
LAKE_POLY_IDS = {
    "baikal": 110,
    "ladoga": 173,
    "onega": 171,
}

# Выноски не используются: Москва, СПб и Севастополь объединены со своими регионами
FEDERAL_CITY_CALLOUTS: dict[str, dict] = {}


def parse_points(points_str: str) -> list[tuple[float, float]]:
    pts: list[tuple[float, float]] = []
    for pair in points_str.strip().split():
        x_s, y_s = pair.split(",")
        pts.append((float(x_s), float(y_s)))
    return pts


def polygon_area_and_centroid(pts: list[tuple[float, float]]) -> tuple[float, float, float]:
    """Точная площадь и центр масс простого многоугольника по формуле Гаусса."""
    n = len(pts)
    if n < 3:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return 0.0, sum(xs) / max(n, 1), sum(ys) / max(n, 1)

    twice_area = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        cross = x0 * y1 - x1 * y0
        twice_area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross

    if abs(twice_area) < 1e-6:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return 0.0, sum(xs) / n, sum(ys) / n

    area = abs(twice_area) * 0.5
    return area, cx / (3.0 * twice_area), cy / (3.0 * twice_area)


def points_to_svg_path(pts: list[tuple[float, float]]) -> str:
    if not pts:
        return ""
    coords = [f"{int(x) if x.is_integer() else round(x, 1)},{int(y) if y.is_integer() else round(y, 1)}" for x, y in pts]
    return "M " + coords[0] + " L " + " ".join(coords[1:]) + " Z"


def circle_to_svg_path(cx: float, cy: float, r: float, segments: int = 16) -> str:
    pts = [
        (round(cx + r * math.cos(2 * math.pi * k / segments), 1), round(cy + r * math.sin(2 * math.pi * k / segments), 1))
        for k in range(segments)
    ]
    return points_to_svg_path(pts)


def compute_tricolor_band(cy: float, y_min: float, y_max: float) -> str:
    """Распределяет регионы по 3 горизонтальным полосам флага РФ (белый / синий / красный)."""
    span = max(y_max - y_min, 1.0)
    norm = (cy - y_min) / span
    if norm < 1.0 / 3.0:
        return "white"
    if norm < 2.0 / 3.0:
        return "blue"
    return "red"


def extract_polygons() -> dict[int, list[tuple[float, float]]]:
    tree = ET.parse(RAW_SVG_PATH)
    root = tree.getroot()
    borders_group = None
    for child in root:
        if child.attrib.get("id") == "borders":
            borders_group = child
            break
    if borders_group is None:
        raise RuntimeError("В russia_raw.svg не найдена группа <g id='borders'>")

    polys: dict[int, list[tuple[float, float]]] = {}
    for idx, elem in enumerate(borders_group):
        if elem.tag.endswith("polygon") and "points" in elem.attrib:
            polys[idx] = parse_points(elem.attrib["points"])

    # Разбиение слившихся контуров:
    # 1) Чукотка из poly=99[:389]
    polys[CHUKOTKA_POLY_ID] = polys[99][:389]
    # 2) Липецк и Курск из poly=149 (разрыв в 2px между вершинами 27 и 83)
    p149 = polys[149]
    polys[LIPETSK_POLY_ID] = p149[27:84]
    polys[KURSK_POLY_ID] = p149[83:] + p149[:28]

    return polys


def build_map_data() -> dict:
    regions_meta = json.loads(REGIONS_JSON_PATH.read_text(encoding="utf-8"))
    meta_by_id = {r["id"]: r for r in regions_meta}

    if set(REGION_POLYGON_MAP.keys()) != set(meta_by_id.keys()):
        missing = set(meta_by_id.keys()) - set(REGION_POLYGON_MAP.keys())
        extra = set(REGION_POLYGON_MAP.keys()) - set(meta_by_id.keys())
        raise RuntimeError(f"Несовпадение списков регионов: missing={missing}, extra={extra}")

    polys = extract_polygons()

    # Первый проход: вычисляем пути и центроиды
    raw_regions: dict[str, dict] = {}
    all_cys: list[float] = []

    for rid, meta in meta_by_id.items():
        poly_ids = REGION_POLYGON_MAP[rid]
        paths: list[str] = []
        primary_cx, primary_cy = 0.0, 0.0
        best_area = -1.0

        for pid in poly_ids:
            pts = polys[pid]
            area, cx, cy = polygon_area_and_centroid(pts)
            paths.append(points_to_svg_path(pts))
            if area > best_area:
                best_area = area
                primary_cx, primary_cy = cx, cy

        callout = FEDERAL_CITY_CALLOUTS.get(rid)
        if not paths and callout is not None:
            ax, ay = callout["anchor"]
            paths.append(circle_to_svg_path(ax, ay, callout["marker_radius"]))
            primary_cx, primary_cy = ax, ay

        if not paths:
            raise RuntimeError(f"У региона {rid} нет геометрии!")

        all_cys.append(primary_cy)
        raw_regions[rid] = {
            "id": rid,
            "name": meta["name"],
            "federal_district": meta["federal_district"],
            "paths": paths,
            "centroid": [round(primary_cx, 1), round(primary_cy, 1)],
            "callout": callout,
        }

    # Диапазон Y по центроидам для ровного визуального триколора РФ
    y_min = min(all_cys)
    y_max = max(all_cys)
    for rid, item in raw_regions.items():
        item["tricolor_band"] = compute_tricolor_band(item["centroid"][1], y_min, y_max)

    lakes = [
        {"id": lake_name, "path": points_to_svg_path(polys[pid])}
        for lake_name, pid in LAKE_POLY_IDS.items()
    ]

    return {
        "viewBox": "0 0 1344 756",
        "width": 1344,
        "height": 756,
        "regions_count": len(raw_regions),
        "regions": raw_regions,
        "lakes": lakes,
    }


def generate_preview_html(map_data: dict, regions_meta: list[dict]) -> str:
    """Создаёт автономную HTML-страницу превью со всеми 85 подписанными регионами."""
    neighbors_by_id = {r["id"]: r["neighbors"] for r in regions_meta}
    payload_json = json.dumps(
        {"map": map_data, "neighbors": neighbors_by_id}, ensure_ascii=False
    )

    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Превью карты РФ (82 региона) — Проверка нормализации</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      background: #0f172a;
      color: #f8fafc;
      display: grid;
      grid-template-columns: 320px 1fr;
      height: 100vh;
      overflow: hidden;
    }}
    aside {{
      background: #1e293b;
      border-right: 1px solid #334155;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}
    .sidebar-header {{
      padding: 14px;
      border-bottom: 1px solid #334155;
    }}
    .sidebar-header h1 {{
      margin: 0 0 8px;
      font-size: 16px;
    }}
    .controls {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 10px;
    }}
    button {{
      background: #334155;
      color: #f8fafc;
      border: 1px solid #475569;
      border-radius: 6px;
      padding: 5px 9px;
      font-size: 12px;
      cursor: pointer;
    }}
    button.active {{
      background: #2563eb;
      border-color: #3b82f6;
    }}
    input[type="search"] {{
      width: 100%;
      padding: 7px 10px;
      border-radius: 6px;
      border: 1px solid #475569;
      background: #0f172a;
      color: #f8fafc;
      font-size: 13px;
    }}
    .region-list {{
      overflow-y: auto;
      flex: 1;
      padding: 6px;
    }}
    .region-item {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      padding: 6px 8px;
      border-radius: 6px;
      cursor: pointer;
      font-size: 12px;
      gap: 8px;
    }}
    .region-item:hover, .region-item.active {{
      background: #334155;
    }}
    .region-code {{
      font-family: ui-monospace, monospace;
      font-size: 11px;
      color: #93c5fd;
      flex-shrink: 0;
    }}
    main {{
      position: relative;
      display: flex;
      flex-direction: column;
      overflow: hidden;
    }}
    .info-bar {{
      padding: 10px 16px;
      background: #1e293b;
      border-bottom: 1px solid #334155;
      font-size: 13px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 16px;
    }}
    .map-stage {{
      flex: 1;
      overflow: auto;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 12px;
    }}
    svg {{
      width: 100%;
      height: 100%;
      max-height: calc(100vh - 70px);
      background: #0b1220;
      border-radius: 10px;
      border: 1px solid #1e293b;
    }}
    .region-group path {{
      stroke: #1e293b;
      stroke-width: 0.9;
      cursor: pointer;
      transition: fill 0.15s ease, opacity 0.15s ease;
    }}
    .region-group:hover path, .region-group.selected path {{
      stroke: #facc15;
      stroke-width: 2;
    }}
    .region-group.neighbor path {{
      stroke: #38bdf8;
      stroke-width: 1.6;
      filter: brightness(1.18);
    }}
    .region-label {{
      font-size: 7.5px;
      font-weight: 700;
      fill: #0f172a;
      paint-order: stroke;
      stroke: rgba(255,255,255,0.85);
      stroke-width: 2px;
      pointer-events: none;
      text-anchor: middle;
      dominant-baseline: central;
    }}
    .callout-pill {{
      cursor: pointer;
    }}
    .callout-line {{
      stroke: #e2e8f0;
      stroke-width: 1.1;
      stroke-dasharray: 2,2;
      pointer-events: none;
    }}
  </style>
</head>
<body>
  <aside>
    <div class="sidebar-header">
      <h1>Проверка карты (82 региона)</h1>
      <div class="controls">
        <button id="btn-id" class="active">ID (RU-*)</button>
        <button id="btn-name">Названия</button>
        <button id="btn-none">Без подписей</button>
        <button id="btn-tricolor">Триколор РФ</button>
      </div>
      <input id="search" type="search" placeholder="Поиск по ID или названию..." />
    </div>
    <div id="region-list" class="region-list"></div>
  </aside>
  <main>
    <div class="info-bar">
      <div id="hover-info">Наведите или кликните по любому из 82 регионов, чтобы проверить ID, название и соседей.</div>
      <div id="stats">Всего регионов: 82</div>
    </div>
    <div class="map-stage">
      <svg id="map-svg" viewBox="0 0 1344 756" xmlns="http://www.w3.org/2000/svg"></svg>
    </div>
  </main>

  <script>
    const DATA = {payload_json};
    const DISTRICT_COLORS = {{
      "ЦФО": "#93c5fd",
      "СЗФО": "#86efac",
      "ЮФО": "#fdba74",
      "СКФО": "#fca5a5",
      "ПФО": "#fde047",
      "УФО": "#d8b4fe",
      "СФО": "#67e8f9",
      "ДФО": "#f9a8d4"
    }};
    const TRICOLOR = {{
      "white": "#f8fafc",
      "blue": "#0039a6",
      "red": "#d52b1e"
    }};

    let labelMode = "id";
    let tricolorMode = false;
    let selectedId = null;

    const svg = document.getElementById("map-svg");
    const listEl = document.getElementById("region-list");
    const hoverInfo = document.getElementById("hover-info");
    const searchEl = document.getElementById("search");

    const regions = Object.values(DATA.map.regions).sort((a, b) => a.name.localeCompare(b.name, "ru"));
    const NS = "http://www.w3.org/2000/svg";

    function el(tag, attrs = {{}}) {{
      const node = document.createElementNS(NS, tag);
      for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
      return node;
    }}

    function regionFill(r) {{
      if (tricolorMode) return TRICOLOR[r.tricolor_band];
      if (r.id === "RU-KGD") return "#f59e0b";
      return DISTRICT_COLORS[r.federal_district] || "#cbd5e1";
    }}

    function renderMap() {{
      svg.innerHTML = "";
      const regionsLayer = el("g", {{ id: "regions-layer" }});
      const lakesLayer = el("g", {{ id: "lakes-layer" }});
      const calloutsLayer = el("g", {{ id: "callouts-layer" }});
      const labelsLayer = el("g", {{ id: "labels-layer" }});

      for (const r of regions) {{
        const g = el("g", {{ class: "region-group", "data-id": r.id }});
        for (const d of r.paths) {{
          const p = el("path", {{ d, fill: regionFill(r) }});
          g.appendChild(p);
        }}
        g.addEventListener("mouseenter", () => highlight(r.id, false));
        g.addEventListener("mouseleave", () => highlight(selectedId, false));
        g.addEventListener("click", () => {{
          selectedId = selectedId === r.id ? null : r.id;
          highlight(selectedId, true);
        }});
        regionsLayer.appendChild(g);

        if (labelMode !== "none" && !r.callout) {{
          const [cx, cy] = r.centroid;
          const t = el("text", {{ class: "region-label", x: cx, y: cy }});
          t.textContent = labelMode === "id" ? r.id.replace("RU-", "") : r.name.replace(" область", "").replace("Республика ", "");
          labelsLayer.appendChild(t);
        }}

        if (r.callout) {{
          const [ax, ay] = r.callout.anchor;
          const [lx, ly] = r.callout.label_pos;
          calloutsLayer.appendChild(el("line", {{ class: "callout-line", x1: ax, y1: ay, x2: lx, y2: ly }}));
          const pillG = el("g", {{ class: "callout-pill region-group", "data-id": r.id }});
          pillG.appendChild(el("circle", {{ cx: ax, cy: ay, r: r.callout.marker_radius, fill: regionFill(r), stroke: "#0f172a", "stroke-width": 1 }}));
          pillG.appendChild(el("rect", {{ x: lx - 36, y: ly - 10, width: 72, height: 20, rx: 10, fill: regionFill(r), stroke: "#0f172a", "stroke-width": 1.2 }}));
          const txt = el("text", {{ x: lx, y: ly + 0.5, "font-size": 9, "font-weight": 700, fill: "#0f172a", "text-anchor": "middle", "dominant-baseline": "central" }});
          txt.textContent = labelMode === "id" ? r.id : r.callout.short_label;
          pillG.appendChild(txt);
          pillG.addEventListener("mouseenter", () => highlight(r.id, false));
          pillG.addEventListener("mouseleave", () => highlight(selectedId, false));
          pillG.addEventListener("click", () => {{
            selectedId = selectedId === r.id ? null : r.id;
            highlight(selectedId, true);
          }});
          calloutsLayer.appendChild(pillG);
        }}
      }}

      for (const lake of DATA.map.lakes) {{
        lakesLayer.appendChild(el("path", {{ d: lake.path, fill: "#1e3a5f", stroke: "#38bdf8", "stroke-width": 0.6, "pointer-events": "none" }}));
      }}

      svg.appendChild(regionsLayer);
      svg.appendChild(lakesLayer);
      svg.appendChild(labelsLayer);
      svg.appendChild(calloutsLayer);
      highlight(selectedId, false);
    }}

    function highlight(rid, scrollList) {{
      document.querySelectorAll(".region-group").forEach(n => n.classList.remove("selected", "neighbor"));
      document.querySelectorAll(".region-item").forEach(n => n.classList.remove("active"));
      if (!rid) {{
        hoverInfo.textContent = "Наведите или кликните по любому из 82 регионов, чтобы проверить ID, название и соседей.";
        return;
      }}
      const r = DATA.map.regions[rid];
      const nbs = DATA.neighbors[rid] || [];
      document.querySelectorAll(`[data-id="${{rid}}"]`).forEach(n => n.classList.add("selected"));
      for (const nb of nbs) {{
        document.querySelectorAll(`[data-id="${{nb}}"]`).forEach(n => n.classList.add("neighbor"));
      }}
      const item = document.querySelector(`.region-item[data-item-id="${{rid}}"]`);
      if (item) {{
        item.classList.add("active");
        if (scrollList) item.scrollIntoView({{ block: "nearest" }});
      }}
      const nbNames = nbs.length ? nbs.map(id => `${{DATA.map.regions[id].name}} (${{id}})`).join(", ") : "нет (разыгрывается в ивенте)";
      hoverInfo.innerHTML = `<strong>${{r.name}}</strong> [<code>${{r.id}}</code>, ${{r.federal_district}}] — Соседи (${{nbs.length}}): ${{nbNames}}`;
    }}

    function renderList(filter = "") {{
      const q = filter.trim().toLowerCase();
      listEl.innerHTML = "";
      for (const r of regions) {{
        if (q && !r.name.toLowerCase().includes(q) && !r.id.toLowerCase().includes(q) && !r.federal_district.toLowerCase().includes(q)) continue;
        const div = document.createElement("div");
        div.className = "region-item" + (selectedId === r.id ? " active" : "");
        div.dataset.itemId = r.id;
        div.innerHTML = `<span>${{r.name}}</span><span class="region-code">${{r.id}}</span>`;
        div.addEventListener("mouseenter", () => highlight(r.id, false));
        div.addEventListener("click", () => {{
          selectedId = selectedId === r.id ? null : r.id;
          highlight(selectedId, false);
        }});
        listEl.appendChild(div);
      }}
    }}

    document.getElementById("btn-id").onclick = (e) => {{ labelMode = "id"; setLabelBtn(e.target); renderMap(); }};
    document.getElementById("btn-name").onclick = (e) => {{ labelMode = "name"; setLabelBtn(e.target); renderMap(); }};
    document.getElementById("btn-none").onclick = (e) => {{ labelMode = "none"; setLabelBtn(e.target); renderMap(); }};
    document.getElementById("btn-tricolor").onclick = (e) => {{
      tricolorMode = !tricolorMode;
      e.target.classList.toggle("active", tricolorMode);
      renderMap();
    }};
    function setLabelBtn(activeEl) {{
      ["btn-id", "btn-name", "btn-none"].forEach(id => document.getElementById(id).classList.remove("active"));
      activeEl.classList.add("active");
    }}
    searchEl.addEventListener("input", () => renderList(searchEl.value));

    renderList();
    renderMap();
  </script>
</body>
</html>
"""


def main() -> None:
    map_data = build_map_data()
    regions_meta = json.loads(REGIONS_JSON_PATH.read_text(encoding="utf-8"))

    OUT_MAP_JSON_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_MAP_JSON_PATH.write_text(
        json.dumps(map_data, ensure_ascii=False, separators=(",", ":")),
        encoding="utf-8",
    )

    preview_html = generate_preview_html(map_data, regions_meta)
    OUT_PREVIEW_HTML_PATH.write_text(preview_html, encoding="utf-8")

    print(f"OK: сгенерировано {map_data['regions_count']} субъектов -> {OUT_MAP_JSON_PATH}")
    print(f"OK: HTML-превью карты -> {OUT_PREVIEW_HTML_PATH}")


if __name__ == "__main__":
    main()

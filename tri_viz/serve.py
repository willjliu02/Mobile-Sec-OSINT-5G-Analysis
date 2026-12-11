"""Localhost page that draws a short window of samples on a Leaflet map."""
from __future__ import annotations

import json
import math
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse
import webbrowser

from tri_viz.legend import LEGEND
from tri_viz.load import format_detail

CHUNK_SIZE = 100
LEAD_SECONDS = 3
MAX_CHUNK_LIMIT = 500

_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>tri_viz</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
  html, body { margin: 0; height: 100%; }
  #map { height: 100%; }
  .panel {
    position: absolute; z-index: 500; background: #fff; color: #1a1a1a;
    padding: 8px 10px; border-radius: 4px; box-shadow: 0 1px 4px rgba(0,0,0,.25);
    font: 13px/1.35 sans-serif; max-width: 360px;
  }
  #title { top: 10px; left: 50%; transform: translateX(-50%); font-weight: 650; font-size: 16px; }
  #readout { top: 10px; right: 10px; white-space: pre-line; }
  #legend { bottom: 18px; right: 10px; }
  #legend div { margin: 2px 0; }
  .swatch { display: inline-block; width: 10px; height: 10px; border-radius: 50%; margin-right: 6px; }
  #detail {
    top: 52px; left: 10px; bottom: 18px; overflow: auto; white-space: pre-wrap;
    font: 12px/1.4 ui-monospace, monospace; max-width: 340px;
  }
</style>
</head>
<body>
<div id="map"></div>
<div id="title" class="panel"></div>
<div id="readout" class="panel"></div>
<div id="legend" class="panel"></div>
<pre id="detail" class="panel" hidden></pre>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const CFG = __CFG__;
const COLORS = {
  A: "#1a73e8", "A+": "#8ab4f8",
  B: "#e37400", "B+": "#f9ab00",
  C: "#7b1fa2", "C+": "#ce93d8",
  R: "#0d9488", "R+": "#5eead4",
  truth: "#1b8a3e", default: "#888888"
};
function methodColor(name) { return COLORS[name] || COLORS.default; }
let STOPS = [];
const loadedChunks = new Set();
const loadingChunks = new Map();

const map = L.map("map", { zoomControl: true });
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: '&copy; OpenStreetMap contributors',
  maxZoom: 19
}).addTo(map);
const drawn = L.layerGroup().addTo(map);

const titleEl = document.getElementById("title");
const readoutEl = document.getElementById("readout");
const detailEl = document.getElementById("detail");
const legendEl = document.getElementById("legend");
CFG.legend.forEach(function (line) {
  const row = document.createElement("div");
  const swatch = document.createElement("span");
  swatch.className = "swatch";
  const color = line.startsWith("green") ? COLORS.truth
    : line.startsWith("sky") ? COLORS["A+"]
    : line.startsWith("gold") ? COLORS["B+"]
    : line.startsWith("lavender") ? COLORS["C+"]
    : line.startsWith("mint") ? COLORS["R+"]
    : line.startsWith("blue") ? COLORS.A
    : line.startsWith("orange") ? COLORS.B
    : line.startsWith("purple") ? COLORS.C
    : line.startsWith("teal") ? COLORS.R
    : COLORS.default;
  swatch.style.background = color;
  if (line.startsWith("line")) { swatch.style.borderRadius = "0"; swatch.style.height = "3px"; }
  row.appendChild(swatch);
  row.appendChild(document.createTextNode(line.replace(/^\\S+\\s+/, "")));
  legendEl.appendChild(row);
});
if (CFG.interactive) detailEl.hidden = false;

let head = 0;
let done = false;
let streamTimer = null;
const chunkViews = {};
let appliedChunkOffset = null;

function chunkStart(i) {
  return Math.floor(i / CFG.chunkSize) * CFG.chunkSize;
}
function leadSamples() {
  if (CFG.interactive) return 25;
  return Math.max(10, Math.ceil(CFG.speed * CFG.leadSeconds));
}
function fetchChunk(offset) {
  if (offset >= CFG.total) return Promise.resolve();
  if (loadedChunks.has(offset)) return Promise.resolve();
  if (loadingChunks.has(offset)) return loadingChunks.get(offset);
  const url = "/stops?offset=" + offset + "&limit=" + CFG.chunkSize;
  const pending = fetch(url).then(function (response) {
    if (!response.ok) throw new Error("stops " + response.status);
    return response.json();
  }).then(function (data) {
    data.stops.forEach(function (stop, i) {
      STOPS[data.offset + i] = stop;
    });
    loadedChunks.add(offset);
    chunkViews[offset] = { center: data.center, bounds: data.bounds };
    loadingChunks.delete(offset);
    schedulePrefetch();
  }).catch(function (err) {
    loadingChunks.delete(offset);
    throw err;
  });
  loadingChunks.set(offset, pending);
  return pending;
}
function ensureIndex(i) {
  if (i < 0 || i >= CFG.total) return Promise.resolve();
  if (STOPS[i]) return Promise.resolve();
  return fetchChunk(chunkStart(i)).then(function () {
    if (!STOPS[i]) throw new Error("missing sample " + (i + 1));
  });
}
function schedulePrefetch() {
  const start = chunkStart(head);
  const chunkEnd = Math.min(start + CFG.chunkSize, CFG.total);
  const runway = chunkEnd - 1 - head;
  const lead = leadSamples();
  const nextOffset = start + CFG.chunkSize;
  if (runway <= lead && nextOffset < CFG.total) {
    fetchChunk(nextOffset);
    if (lead > CFG.chunkSize) fetchChunk(nextOffset + CFG.chunkSize);
  }
}

function metersToLat(meters) { return meters / 111320; }
function metersToLon(meters, lat) {
  return meters / (111320 * Math.cos(lat * Math.PI / 180));
}
function circleRing(lat, lon, radiusM) {
  const pts = [];
  for (let i = 0; i <= 64; i++) {
    const bearing = 2 * Math.PI * i / 64;
    pts.push([
      lat + metersToLat(radiusM * Math.cos(bearing)),
      lon + metersToLon(radiusM * Math.sin(bearing), lat)
    ]);
  }
  return pts;
}
function add(layer) { drawn.addLayer(layer); return layer; }

function applyChunkViewIfNeeded() {
  const off = chunkStart(head);
  if (off === appliedChunkOffset) return;
  const view = chunkViews[off];
  if (!view || !view.bounds) {
    appliedChunkOffset = off;
    return;
  }
  map.fitBounds(view.bounds, { padding: [8, 8], maxZoom: 16 });
  appliedChunkOffset = off;
}

function drawMethod(method, truth, fade) {
  const color = methodColor(method.name);
  const style = { color: color, weight: 2, opacity: fade };
  if (method.kind === "point") {
    if ((method.name === "C" || method.name === "C+") && method.r_max_m) {
      const outer = circleRing(method.lat, method.lon, method.r_max_m);
      const rings = method.r_min_m ? [outer, circleRing(method.lat, method.lon, method.r_min_m).reverse()] : [outer];
      add(L.polygon(rings, Object.assign({ fillColor: color, fillOpacity: 0.15 * fade }, style)));
    } else if (method.uncertainty_m) {
      add(L.circle([method.lat, method.lon], Object.assign({
        radius: method.uncertainty_m, fillColor: color, fillOpacity: 0.12 * fade
      }, style)));
    }
    add(L.circleMarker([method.lat, method.lon], {
      radius: 6, color: color, fillColor: color, fillOpacity: fade, weight: 2, opacity: fade
    }));
    return;
  }
  let pts = null;
  if (method.kind === "line_lat" && method.anchor_lon != null) {
    const dlon = metersToLon(method.half_m, method.lat);
    pts = [[method.lat, method.anchor_lon - dlon], [method.lat, method.anchor_lon + dlon]];
  } else if (method.kind === "line_lon" && method.anchor_lat != null) {
    const dlat = metersToLat(method.half_m);
    pts = [[method.anchor_lat - dlat, method.lon], [method.anchor_lat + dlat, method.lon]];
  } else if (method.kind === "line_lat" || method.kind === "line_lon") {
    const bounds = map.getBounds();
    if (bounds && bounds.isValid()) {
      pts = method.kind === "line_lat"
        ? [[method.lat, bounds.getWest()], [method.lat, bounds.getEast()]]
        : [[bounds.getSouth(), method.lon], [bounds.getNorth(), method.lon]];
    }
  }
  if (pts) add(L.polyline(pts, Object.assign({ weight: 3 }, style)));
}

function render() {
  drawn.clearLayers();
  const current = STOPS[head];
  if (!current) {
    titleEl.textContent = "loading…";
    document.title = "tri_viz";
    readoutEl.textContent = "loading sample " + (head + 1) + " / " + CFG.total;
    if (CFG.interactive) detailEl.textContent = "";
    return;
  }
  const start = Math.max(0, head - CFG.memory + 1);
  const visible = [];
  for (let i = start; i <= head; i++) {
    if (STOPS[i]) visible.push(STOPS[i]);
  }
  visible.forEach(function (stop, i) {
    const fade = visible.length === 1 ? 1 : 0.35 + 0.65 * ((i + 1) / visible.length);
    const truth = { lat: stop.truth_lat, lon: stop.truth_lon };
    Object.keys(stop.methods).forEach(function (name) {
      const method = stop.methods[name];
      if (!method.show) return;
      method.name = name;
      drawMethod(method, truth, fade);
    });
    if (truth.lat != null && truth.lon != null) {
      add(L.circleMarker([truth.lat, truth.lon], {
        radius: 7, color: COLORS.truth, fillColor: COLORS.truth,
        fillOpacity: fade, weight: 2, opacity: fade
      }));
    }
  });
  titleEl.textContent = current.title;
  document.title = current.title;
  const bits = [(head + 1) + " / " + CFG.total, current.gps_quality || ""];
  Object.keys(current.methods).forEach(function (name) {
    const method = current.methods[name];
    let text = name + " " + (method.lookup_status || method.kind);
    if (method.error_m) text += " error " + method.error_m + " m";
    if (method.inside_range) text += " inside " + method.inside_range;
    bits.push(text);
  });
  if (done) bits.push("done");
  if (CFG.interactive) bits.push("space/enter next, left back");
  readoutEl.textContent = bits.filter(Boolean).join("\\n");
  if (CFG.interactive) detailEl.textContent = current.detail;
  applyChunkViewIfNeeded();
  map.invalidateSize();
}

function advanceOnce() {
  if (head >= CFG.total - 1) {
    done = true;
    if (streamTimer) { clearTimeout(streamTimer); streamTimer = null; }
    render();
    return;
  }
  head += 1;
  render();
  schedulePrefetch();
}
function streamTick() {
  if (done) return;
  const next = head + 1;
  const step = function () {
    schedulePrefetch();
    advanceOnce();
    if (!done) streamTimer = setTimeout(streamTick, 1000 / CFG.speed);
  };
  if (next < CFG.total) {
    ensureIndex(next).then(step).catch(function () { render(); });
  } else {
    step();
  }
}
function advanceInteractive() {
  if (done) return;
  const next = head + 1;
  if (next >= CFG.total) {
    done = true;
    render();
    return;
  }
  ensureIndex(next).then(function () {
    advanceOnce();
  }).catch(function () { render(); });
}
function backInteractive() {
  if (!CFG.interactive || head === 0) return;
  done = false;
  const prev = head - 1;
  ensureIndex(prev).then(function () {
    head = prev;
    render();
    schedulePrefetch();
  }).catch(function () { render(); });
}
document.addEventListener("keydown", function (event) {
  if (event.key === " " || event.key === "Enter") {
    if (!CFG.interactive) return;
    event.preventDefault();
    advanceInteractive();
  } else if (event.key === "ArrowLeft") {
    event.preventDefault();
    backInteractive();
  }
});
function startup() {
  fetchChunk(0).then(function () {
    render();
    schedulePrefetch();
    if (!CFG.interactive && leadSamples() >= CFG.chunkSize / 2) {
      fetchChunk(CFG.chunkSize);
    }
    if (!CFG.interactive) streamTick();
  }).catch(function () { render(); });
}
startup();
</script>
</body>
</html>
"""


def _public_method(method: dict, truth_lat: float | None, truth_lon: float | None) -> dict:
    return {
        "kind": method["kind"],
        "show": method["show"],
        "lat": method["lat"],
        "lon": method["lon"],
        "anchor_lat": truth_lat,
        "anchor_lon": truth_lon,
        "half_m": method["half_m"],
        "uncertainty_m": method["uncertainty_m"],
        "r_min_m": method["r_min_m"],
        "r_max_m": method["r_max_m"],
        "lookup_status": method["lookup_status"],
        "error_m": method["error_m"],
        "inside_range": method["inside_range"],
    }


_M_PER_DEG_LAT = 111_320.0
_EARTH_RADIUS_M = 6_371_000.0
VIEW_MARGIN_SCALE = 1.5
_VIEW_MIN_RADIUS_M = 1.0


def _meters_to_lat(meters: float) -> float:
    return meters / _M_PER_DEG_LAT


def _meters_to_lon(meters: float, lat: float) -> float:
    return meters / (_M_PER_DEG_LAT * math.cos(math.radians(lat)))


def _haversine_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * _EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def _append_point(
    points: list[tuple[float, float]], lat: float | None, lon: float | None
) -> None:
    if lat is None or lon is None:
        return
    if not math.isfinite(lat) or not math.isfinite(lon):
        return
    points.append((lat, lon))


def _view_points_for_stop(stop: dict) -> list[tuple[float, float]]:
    points: list[tuple[float, float]] = []
    truth_lat = stop.get("truth_lat")
    truth_lon = stop.get("truth_lon")
    _append_point(points, truth_lat, truth_lon)
    for method in stop["methods"].values():
        if not method["show"]:
            continue
        kind = method["kind"]
        if kind == "point":
            _append_point(points, method["lat"], method["lon"])
        elif kind == "line_lat":
            _append_point(points, method["lat"], truth_lon)
        elif kind == "line_lon":
            _append_point(points, truth_lat, method["lon"])
    return points


def _centroid_view_bounds(
    points: list[tuple[float, float]], scale: float
) -> tuple[dict | None, list | None]:
    if not points:
        return None, None
    center_lat = sum(p[0] for p in points) / len(points)
    center_lon = sum(p[1] for p in points) / len(points)
    max_dist_m = max(
        _haversine_m(center_lat, center_lon, lat, lon) for lat, lon in points
    )
    view_half_m = scale * max(max_dist_m, _VIEW_MIN_RADIUS_M)
    dlat = _meters_to_lat(view_half_m)
    dlon = _meters_to_lon(view_half_m, center_lat)
    center = {"lat": center_lat, "lon": center_lon}
    bounds = [
        [center_lat - dlat, center_lon - dlon],
        [center_lat + dlat, center_lon + dlon],
    ]
    return center, bounds


def predicted_chunk_view(stops: list[dict], offset: int, end: int, memory: int) -> tuple[dict | None, list | None]:
    view_start = max(0, offset - memory + 1)
    points: list[tuple[float, float]] = []
    for stop in stops[view_start:end]:
        points.extend(_view_points_for_stop(stop))
    return _centroid_view_bounds(points, VIEW_MARGIN_SCALE)


def public_stop(stop: dict, global_index: int, total: int) -> dict:
    return {
        "title": stop["title"],
        "gps_quality": stop["gps_quality"],
        "truth_lat": stop["truth_lat"],
        "truth_lon": stop["truth_lon"],
        "detail": format_detail(stop, global_index, total),
        "methods": {
            name: _public_method(method, stop["truth_lat"], stop["truth_lon"])
            for name, method in stop["methods"].items()
        },
    }


def stops_chunk(stops: list[dict], offset: int, limit: int, memory: int = 1) -> dict:
    total = len(stops)
    if offset < 0:
        raise ValueError("offset must be >= 0")
    if memory < 1:
        raise ValueError("memory must be >= 1")
    limit = max(1, min(limit, MAX_CHUNK_LIMIT))
    end = min(offset + limit, total)
    slice_stops = stops[offset:end]
    items = [
        public_stop(stop, offset + i + 1, total) for i, stop in enumerate(slice_stops)
    ]
    center, bounds = predicted_chunk_view(stops, offset, end, memory)
    return {
        "total": total,
        "offset": offset,
        "center": center,
        "bounds": bounds,
        "stops": items,
    }


def _json_dumps(data: object) -> bytes:
    return json.dumps(data).replace("<", "\\u003c").encode("utf-8")


def page(interactive: bool, memory: int, speed: float, total: int) -> str:
    config = json.dumps(
        {
            "interactive": interactive,
            "memory": memory,
            "speed": speed,
            "legend": list(LEGEND),
            "total": total,
            "chunkSize": CHUNK_SIZE,
            "leadSeconds": LEAD_SECONDS,
        }
    ).replace("<", "\\u003c")
    return _PAGE.replace("__CFG__", config)


def _parse_stops_query(query: str) -> tuple[int, int]:
    params = parse_qs(query)
    try:
        offset = int(params.get("offset", ["0"])[0])
        limit = int(params.get("limit", [str(CHUNK_SIZE)])[0])
    except ValueError as exc:
        raise ValueError("bad query") from exc
    if offset < 0:
        raise ValueError("bad offset")
    return offset, limit


def _safe_write(wfile, data: bytes) -> None:
    try:
        wfile.write(data)
    except (BrokenPipeError, ConnectionResetError):
        pass


def serve(stops: list[dict], interactive: bool, memory: int, speed: float) -> None:
    html = page(interactive=interactive, memory=memory, speed=speed, total=len(stops)).encode(
        "utf-8"
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            if path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(html)))
                self.end_headers()
                _safe_write(self.wfile, html)
                return
            if path == "/stops":
                try:
                    offset, limit = _parse_stops_query(parsed.query)
                    payload = stops_chunk(stops, offset, limit, memory=memory)
                except ValueError:
                    self.send_error(400)
                    return
                body = _json_dumps(payload)
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                _safe_write(self.wfile, body)
                return
            self.send_error(404)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    url = f"http://{host}:{port}/"
    print(url, flush=True)
    webbrowser.open(url)
    server.serve_forever()
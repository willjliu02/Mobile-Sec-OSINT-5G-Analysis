"""Localhost page that draws a short window of samples on a Leaflet map."""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import webbrowser

from tri_viz.legend import LEGEND
from tri_viz.load import format_detail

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
const STOPS = __STOPS__;
const CFG = __CFG__;
const COLORS = { A: "#1a73e8", B: "#e37400", C: "#7b1fa2", truth: "#1b8a3e" };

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
    : line.startsWith("blue") ? COLORS.A
    : line.startsWith("orange") ? COLORS.B
    : line.startsWith("purple") ? COLORS.C
    : "#555";
  swatch.style.background = color;
  if (line.startsWith("line")) { swatch.style.borderRadius = "0"; swatch.style.height = "3px"; }
  row.appendChild(swatch);
  row.appendChild(document.createTextNode(line.replace(/^\\S+\\s+/, "")));
  legendEl.appendChild(row);
});
if (CFG.interactive) detailEl.hidden = false;

let head = 0;
let done = false;
let timer = null;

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

function drawMethod(method, truth, fade) {
  const color = COLORS[method.name];
  const style = { color: color, weight: 2, opacity: fade };
  if (method.kind === "point") {
    if (method.name === "C" && method.r_max_m) {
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
  const start = Math.max(0, head - CFG.memory + 1);
  const visible = STOPS.slice(start, head + 1);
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
  const current = STOPS[head];
  titleEl.textContent = current.title;
  document.title = current.title;
  const bits = [(head + 1) + " / " + STOPS.length, current.gps_quality || ""];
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
  const bounds = L.latLngBounds([]);
  function include(lat, lon) {
    if (lat != null && lon != null && isFinite(lat) && isFinite(lon)) bounds.extend([lat, lon]);
  }
  function includeRadius(lat, lon, meters) {
    include(lat, lon);
    if (!meters) return;
    const dlat = metersToLat(meters);
    const dlon = metersToLon(meters, lat);
    include(lat - dlat, lon - dlon);
    include(lat + dlat, lon + dlon);
  }
  visible.forEach(function (stop) {
    include(stop.truth_lat, stop.truth_lon);
    Object.keys(stop.methods).forEach(function (name) {
      const method = stop.methods[name];
      if (!method.show) return;
      if (method.kind === "point") {
        const radius = method.name === "C" ? method.r_max_m : method.uncertainty_m;
        includeRadius(method.lat, method.lon, radius);
      } else if (method.kind === "line_lat") {
        include(method.lat, method.anchor_lon);
        includeRadius(method.lat, method.anchor_lon, method.half_m);
      } else if (method.kind === "line_lon") {
        include(method.anchor_lat, method.lon);
        includeRadius(method.anchor_lat, method.lon, method.half_m);
      }
    });
  });
  if (bounds.isValid()) {
    map.fitBounds(bounds, { padding: [28, 28], maxZoom: 16 });
  }
  map.invalidateSize();
}

function advance() {
  if (head >= STOPS.length - 1) {
    done = true;
    if (timer) { clearInterval(timer); timer = null; }
    render();
    return;
  }
  head += 1;
  render();
}
function back() {
  if (!CFG.interactive || head === 0) return;
  done = false;
  head -= 1;
  render();
}
document.addEventListener("keydown", function (event) {
  if (event.key === " " || event.key === "Enter") {
    if (!CFG.interactive) return;
    event.preventDefault();
    advance();
  } else if (event.key === "ArrowLeft") {
    event.preventDefault();
    back();
  }
});
render();
if (!CFG.interactive) timer = setInterval(advance, 1000 / CFG.speed);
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


def page(stops: list[dict], interactive: bool, memory: int, speed: float) -> str:
    total = len(stops)
    payload = []
    for index, stop in enumerate(stops, start=1):
        payload.append(
            {
                "title": stop["title"],
                "gps_quality": stop["gps_quality"],
                "truth_lat": stop["truth_lat"],
                "truth_lon": stop["truth_lon"],
                "detail": format_detail(stop, index, total),
                "methods": {
                    name: _public_method(method, stop["truth_lat"], stop["truth_lon"])
                    for name, method in stop["methods"].items()
                },
            }
        )
    data = json.dumps(payload).replace("<", "\\u003c")
    config = json.dumps(
        {
            "interactive": interactive,
            "memory": memory,
            "speed": speed,
            "legend": list(LEGEND),
        }
    ).replace("<", "\\u003c")
    return _PAGE.replace("__STOPS__", data).replace("__CFG__", config)


def serve(stops: list[dict], interactive: bool, memory: int, speed: float) -> None:
    html = page(stops, interactive=interactive, memory=memory, speed=speed).encode("utf-8")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path != "/":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    url = f"http://{host}:{port}/"
    print(url, flush=True)
    webbrowser.open(url)
    server.serve_forever()

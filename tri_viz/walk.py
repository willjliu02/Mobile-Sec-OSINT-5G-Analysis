"""Whole-walk map: full GNSS track against every method's estimates at once."""
from __future__ import annotations

import json
import statistics
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from approx_dev_loc.gnss import load_gps_fixes
from tri_viz.load import METHOD_ORDER

WALK_FILENAME = "walk.html"


def gnss_paths_from_checkpoint(run_dir: Path) -> list[Path]:
    """GnssLogger files recorded in the run's checkpoint.json (non-CSV traces that still exist)."""
    checkpoint = run_dir / "checkpoint.json"
    if not checkpoint.is_file():
        return []
    try:
        data = json.loads(checkpoint.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    paths: list[Path] = []
    for entry in data.get("trace_fingerprints") or []:
        raw = entry.get("path") if isinstance(entry, dict) else None
        if not raw:
            continue
        path = Path(raw)
        if path.suffix.lower() == ".csv" or not path.is_file():
            continue
        paths.append(path)
    return paths


def load_track(paths: list[Path]) -> list[list[float]]:
    """[lat, lon, unix_ms] for every Fix,GPS row, sorted by time."""
    return [[f.latitude, f.longitude, f.unix_time_ms] for f in load_gps_fixes(paths)]


def _num(value) -> float | None:
    if value is None or str(value).strip() == "":
        return None
    try:
        return float(value)
    except ValueError:
        return None


def walk_payload(stops: list[dict], track: list[list[float]]) -> dict:
    """Everything the page draws: track, per-sample truth and estimates, per-method summary."""
    samples = []
    errors: dict[str, list[float]] = {}
    hits: dict[str, int] = {}
    names: list[str] = []
    for stop in stops:
        first = next(iter(stop["rows"].values()))
        methods = {}
        for name in METHOD_ORDER:
            method = stop["methods"].get(name)
            if method is None:
                continue
            if name not in names:
                names.append(name)
            point = method["kind"] == "point"
            err = _num(method["error_m"])
            if point:
                hits[name] = hits.get(name, 0) + 1
                if err is not None:
                    errors.setdefault(name, []).append(err)
            methods[name] = {
                "lat": method["lat"] if point else None,
                "lon": method["lon"] if point else None,
                "error_m": err,
                "uncertainty_m": method["uncertainty_m"],
                "lookup_status": method["lookup_status"],
            }
        samples.append(
            {
                "time": stop["title"],
                "truth": (
                    [stop["truth_lat"], stop["truth_lon"]]
                    if stop["truth_lat"] is not None and stop["truth_lon"] is not None
                    else None
                ),
                "gps_quality": stop["gps_quality"],
                "technology": first.get("technology", ""),
                "gci_hex": first.get("gci_hex", ""),
                "pci": first.get("pci", ""),
                "methods": methods,
            }
        )
    summary = {}
    for name in names:
        errs = sorted(errors.get(name, []))
        summary[name] = {
            "hits": hits.get(name, 0),
            "total": len(stops),
            "median_error_m": round(statistics.median(errs)) if errs else None,
            "p90_error_m": round(errs[min(len(errs) - 1, int(0.9 * len(errs)))]) if errs else None,
        }
    return {
        "track": [[lat, lon] for lat, lon, _ in track],
        "track_source": "gnss" if track else "truth",
        "samples": samples,
        "methods": names,
        "summary": summary,
    }


_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>__TITLE__</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>
  html, body { margin: 0; height: 100%; }
  #map { height: 100%; }
  .panel {
    position: absolute; z-index: 500; background: #fff; color: #1a1a1a;
    padding: 8px 10px; border-radius: 4px; box-shadow: 0 1px 4px rgba(0,0,0,.25);
    font: 13px/1.4 sans-serif;
  }
  #controls { top: 10px; right: 10px; min-width: 230px; }
  #controls h1 { font-size: 14px; margin: 0 0 6px; }
  #controls label { display: flex; align-items: center; gap: 6px; margin: 3px 0; cursor: pointer; }
  #controls .stat { margin-left: auto; color: #555; font-variant-numeric: tabular-nums; font-size: 12px; }
  #controls hr { border: 0; border-top: 1px solid #ddd; margin: 6px 0; }
  .swatch { display: inline-block; width: 10px; height: 10px; border-radius: 50%; flex: none; }
  .swatch.line { border-radius: 0; height: 3px; }
  #note { bottom: 18px; left: 10px; color: #555; font-size: 12px; max-width: 420px; }
  .leaflet-popup-content { font: 12px/1.45 ui-monospace, monospace; }
</style>
</head>
<body>
<div id="map"></div>
<div id="controls" class="panel"></div>
<div id="note" class="panel"></div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const DATA = __DATA__;
const COLORS = { A: "#1a73e8", B: "#e37400", C: "#7b1fa2", R: "#0d9488", truth: "#1b8a3e", link: "#888" };
const NAMES = { A: "A serving cell", B: "B weighted cells", C: "C timing advance", R: "R radio table" };

const map = L.map("map", { preferCanvas: true });
L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
  attribution: "&copy; OpenStreetMap contributors", maxZoom: 19
}).addTo(map);

function esc(s) {
  return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) {
    return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c];
  });
}
function popupFor(sample, focus) {
  const lines = [
    "<b>" + esc(sample.time) + "</b>",
    esc(sample.technology) + " gci " + esc(sample.gci_hex) + " pci " + esc(sample.pci),
    "gps_quality " + esc(sample.gps_quality || "-")
  ];
  DATA.methods.forEach(function (name) {
    const m = sample.methods[name];
    if (!m) return;
    let t = (name === focus ? "<b>" + name + "</b>" : name) + " ";
    t += m.lat == null ? esc(m.lookup_status || "miss") : (m.error_m == null ? "no truth" : Math.round(m.error_m) + " m off");
    lines.push(t);
  });
  return lines.join("<br>");
}

const bounds = L.latLngBounds([]);
const truthPath = DATA.track.length ? DATA.track
  : DATA.samples.filter(function (s) { return s.truth; }).map(function (s) { return s.truth; });

const trackLayer = L.layerGroup().addTo(map);
if (truthPath.length) {
  L.polyline(truthPath, { color: COLORS.truth, weight: 4, opacity: 0.85 }).addTo(trackLayer);
  truthPath.forEach(function (p) { bounds.extend(p); });
}
const truthLayer = L.layerGroup().addTo(map);
DATA.samples.forEach(function (s) {
  if (!s.truth) return;
  L.circleMarker(s.truth, { radius: 3, color: COLORS.truth, fillColor: "#fff", fillOpacity: 1, weight: 2 })
    .bindPopup(popupFor(s, null)).addTo(truthLayer);
});

const methodLayers = {};
const linkLayers = {};
DATA.methods.forEach(function (name) {
  const pts = L.layerGroup();
  const links = L.layerGroup();
  DATA.samples.forEach(function (s) {
    const m = s.methods[name];
    if (!m || m.lat == null) return;
    const p = [m.lat, m.lon];
    if (s.truth) {
      L.polyline([s.truth, p], { color: COLORS[name], weight: 1, opacity: 0.45, dashArray: "3 4" }).addTo(links);
    }
    L.circleMarker(p, { radius: 5, color: COLORS[name], fillColor: COLORS[name], fillOpacity: 0.75, weight: 1 })
      .bindPopup(popupFor(s, name)).addTo(pts);
    bounds.extend(p);
  });
  methodLayers[name] = pts;
  linkLayers[name] = links;
});

// Path the estimates trace out over time, per method.
const pathLayers = {};
DATA.methods.forEach(function (name) {
  const seq = DATA.samples.map(function (s) { return s.methods[name]; })
    .filter(function (m) { return m && m.lat != null; })
    .map(function (m) { return [m.lat, m.lon]; });
  pathLayers[name] = L.polyline(seq, { color: COLORS[name], weight: 2, opacity: 0.6 });
});

const controls = document.getElementById("controls");
function row(label, swatchColor, lineSwatch, checked, onChange, stat) {
  const el = document.createElement("label");
  const box = document.createElement("input");
  box.type = "checkbox"; box.checked = checked;
  box.addEventListener("change", function () { onChange(box.checked); });
  const sw = document.createElement("span");
  sw.className = "swatch" + (lineSwatch ? " line" : "");
  sw.style.background = swatchColor;
  el.appendChild(box); el.appendChild(sw); el.appendChild(document.createTextNode(label));
  if (stat) { const st = document.createElement("span"); st.className = "stat"; st.textContent = stat; el.appendChild(st); }
  controls.appendChild(el);
}
function toggle(layer, on) { if (on) layer.addTo(map); else map.removeLayer(layer); }

const h = document.createElement("h1");
h.textContent = "GPS vs LTE estimates";
controls.appendChild(h);
row(DATA.track_source === "gnss" ? "GPS track" : "GPS at samples", COLORS.truth, true, true,
  function (on) { toggle(trackLayer, on); });
row("GPS at each LTE sample", COLORS.truth, false, true, function (on) { toggle(truthLayer, on); });
controls.appendChild(document.createElement("hr"));
DATA.methods.forEach(function (name, i) {
  const s = DATA.summary[name];
  const stat = s.hits + "/" + s.total + (s.median_error_m == null ? "" : " · med " + s.median_error_m + " m");
  const on = name === "A" || name === "R";
  row(NAMES[name] || name, COLORS[name], false, on, function (v) {
    toggle(methodLayers[name], v); toggle(linkLayers[name], v && linksOn);
    toggle(pathLayers[name], v && pathsOn);
  }, stat);
  if (on) { methodLayers[name].addTo(map); linkLayers[name].addTo(map); }
});
controls.appendChild(document.createElement("hr"));
let linksOn = true, pathsOn = false;
function visible(name) { return map.hasLayer(methodLayers[name]); }
row("error lines (estimate → GPS)", COLORS.link, true, true, function (on) {
  linksOn = on;
  DATA.methods.forEach(function (n) { toggle(linkLayers[n], on && visible(n)); });
});
row("connect estimates in time order", COLORS.link, true, false, function (on) {
  pathsOn = on;
  DATA.methods.forEach(function (n) { toggle(pathLayers[n], on && visible(n)); });
});

document.getElementById("note").textContent =
  DATA.samples.length + " LTE samples" +
  (DATA.track_source === "gnss" ? ", " + DATA.track.length + " GPS fixes" : " (no GnssLogger file found; path drawn through sample GPS points)") +
  ". Counts are hits/samples and median error vs GPS. Click any dot for details.";

if (bounds.isValid()) map.fitBounds(bounds, { padding: [20, 20] });
else map.setView([0, 0], 2);
</script>
</body>
</html>
"""


def walk_page(payload: dict, title: str = "tri_viz walk") -> str:
    data = json.dumps(payload).replace("<", "\\u003c")
    safe_title = title.replace("&", "&amp;").replace("<", "&lt;")
    return _PAGE.replace("__TITLE__", safe_title).replace("__DATA__", data)


def write_walk(
    run_dir: Path,
    stops: list[dict],
    gnss_paths: list[Path] | None = None,
    out: Path | None = None,
) -> tuple[Path, dict]:
    paths = gnss_paths if gnss_paths else gnss_paths_from_checkpoint(run_dir)
    track = load_track(paths) if paths else []
    payload = walk_payload(stops, track)
    out = out or (run_dir / WALK_FILENAME)
    out.write_text(walk_page(payload, f"walk · {run_dir.name}"), encoding="utf-8")
    return out, payload


def serve_walk(path: Path, open_browser: bool = True) -> None:
    """Serve walk.html from localhost until Ctrl-C.

    OpenStreetMap's tile servers reject requests without a Referer (HTTP 403), and a page
    opened as file:// sends none, so the page has to come from an http:// origin.
    """
    html = path.read_bytes()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if urlparse(self.path).path not in ("/", "/" + WALK_FILENAME):
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            try:
                self.wfile.write(html)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def log_message(self, fmt: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    host, port = server.server_address
    url = f"http://{host}:{port}/"
    print(f"{url}  (Ctrl-C to stop)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    finally:
        server.server_close()

"""OpenCelliD MCC download, cache, and index."""
from __future__ import annotations

import gzip
import hashlib
import shutil
import ssl
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

DOWNLOAD_HOST = "opencellid.org"
DOWNLOAD_PATH = "/ocid/downloads"
CHUNK = 1 << 20

# OpenCelliD cell_towers export order (see https://docs.opencellid.org/docs/downloads/database-format)
OPENCELLID_ROW_LEN = 14


def _parse_opencellid_row(parts: list[str]) -> CellEntry | None:
    if len(parts) < OPENCELLID_ROW_LEN:
        return None
    try:
        radio = parts[0].strip().upper()
        mcc = int(parts[1])
        net = int(parts[2])
        area = int(parts[3])
        cell = int(parts[4])
        unit_raw = parts[5].strip()
        unit = int(unit_raw) if unit_raw else None
        lon = float(parts[6])
        lat = float(parts[7])
        range_raw = parts[8].strip()
        rng = int(range_raw) if range_raw else None
        samples = int(parts[9]) if parts[9].strip() else 0
    except (ValueError, IndexError):
        return None
    return CellEntry(radio, mcc, net, area, cell, unit, lon, lat, rng, samples)


def _iter_opencellid_rows(lines: object) -> object:
    first = True
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if first:
            first = False
            if stripped.split(",", 1)[0].strip().lower() == "radio":
                continue
        yield stripped.split(",")


@dataclass(frozen=True)
class CellEntry:
    radio: str
    mcc: int
    net: int
    area: int
    cell: int
    unit: int | None
    lon: float
    lat: float
    range_m: int | None
    samples: int


def default_cache_dir() -> Path:
    return Path(__file__).resolve().parent / ".cache"


def mcc_paths(cache: Path, mcc: int) -> tuple[Path, Path]:
    return cache / f"{mcc}.csv.gz", cache / f"{mcc}.csv.gz.partial"


def is_gzip_file(path: Path) -> bool:
    if not path.is_file() or path.stat().st_size < 2:
        return False
    with open(path, "rb") as f:
        head = f.read(2)
    return head == b"\x1f\x8b"


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            block = f.read(CHUNK)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def build_download_url(token: str, mcc: int) -> str:
    if mcc < 200 or mcc > 999:
        raise ValueError(f"invalid mcc {mcc}")
    q = urllib.parse.urlencode(
        {"token": token, "type": "mcc", "file": f"{mcc}.csv.gz"}
    )
    return f"https://{DOWNLOAD_HOST}{DOWNLOAD_PATH}?{q}"


def _request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    timeout: float = 120.0,
) -> urllib.request.addinfourl:
    req = urllib.request.Request(url, method=method, headers=headers or {})
    ctx = ssl.create_default_context()
    return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def probe_mcc(token: str, mcc: int) -> None:
    """HEAD or tiny GET; raises urllib.error.HTTPError or ValueError on bad body."""
    url = build_download_url(token, mcc)
    try:
        resp = _request(url, method="HEAD", timeout=60.0)
        code = resp.status
        resp.close()
        if code in (401, 403):
            raise PermissionError(f"OpenCelliD refused token for MCC {mcc} (HTTP {code})")
        if code == 404:
            raise FileNotFoundError(f"OpenCelliD has no MCC file for {mcc}")
        if code >= 400:
            raise OSError(f"MCC {mcc} probe failed with HTTP {code}")
        return
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError(f"OpenCelliD refused token for MCC {mcc}") from e
        if e.code == 404:
            raise FileNotFoundError(f"OpenCelliD has no MCC file for {mcc}") from e
        if e.code in (405, 501):
            pass
        else:
            raise OSError(f"MCC {mcc} probe failed with HTTP {e.code}") from e
    except urllib.error.URLError as e:
        raise OSError(f"network error probing MCC {mcc}") from e

    req = urllib.request.Request(
        url,
        headers={"Range": "bytes=0-1023"},
        method="GET",
    )
    ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=60.0, context=ctx) as resp:
            body = resp.read(1024)
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            raise PermissionError(f"OpenCelliD refused token for MCC {mcc}") from e
        if e.code == 404:
            raise FileNotFoundError(f"OpenCelliD has no MCC file for {mcc}") from e
        raise OSError(f"MCC {mcc} probe failed with HTTP {e.code}") from e
    if len(body) >= 2 and body[:2] == b"\x1f\x8b":
        return
    if body[:1] == b"<" or body.startswith(b"<!") or b"limit" in body.lower():
        raise ValueError(f"MCC {mcc}: rate limit or HTML response instead of gzip")
    if body[:2] != b"\x1f\x8b":
        raise ValueError(f"MCC {mcc}: response is not gzip")


def download_mcc(
    token: str,
    mcc: int,
    cache: Path,
    *,
    resume_byte: int = 0,
    stop_flag: callable | None = None,
) -> str:
    """Download or resume; return sha256 of final file."""
    cache.mkdir(parents=True, exist_ok=True)
    final_path, partial_path = mcc_paths(cache, mcc)
    if is_gzip_file(final_path):
        return sha256_file(final_path)

    url = build_download_url(token, mcc)
    headers: dict[str, str] = {}
    mode = "ab" if resume_byte > 0 and partial_path.is_file() else "wb"
    if resume_byte > 0 and partial_path.is_file():
        headers["Range"] = f"bytes={resume_byte}-"
    else:
        partial_path.unlink(missing_ok=True)
        resume_byte = 0
        mode = "wb"

    ctx = ssl.create_default_context()
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=300.0, context=ctx) as resp:
            with open(partial_path, mode) as out:
                while True:
                    if stop_flag and stop_flag():
                        return ""
                    chunk = resp.read(CHUNK)
                    if not chunk:
                        break
                    out.write(chunk)
                    out.flush()
    except urllib.error.HTTPError as e:
        if resume_byte > 0 and e.code in (416, 404):
            partial_path.unlink(missing_ok=True)
            return download_mcc(token, mcc, cache, resume_byte=0, stop_flag=stop_flag)
        raise

    if not is_gzip_file(partial_path):
        snippet = partial_path.read_bytes()[:200]
        partial_path.unlink(missing_ok=True)
        if b"limit" in snippet.lower():
            raise ValueError(f"MCC {mcc}: download rate limit or error text")
        raise ValueError(f"MCC {mcc}: downloaded file is not gzip")

    with gzip.open(partial_path, "rb") as g:
        while g.read(CHUNK):
            pass
    os_replace = shutil.move
    if final_path.exists():
        final_path.unlink()
    partial_path.rename(final_path)
    return sha256_file(final_path)


def load_mcc_index(
    cache: Path, mccs: set[int]
) -> dict[tuple[str, int, int, int, int], list[CellEntry]]:
    index: dict[tuple[str, int, int, int, int], list[CellEntry]] = {}
    for mcc in sorted(mccs):
        final_path, _ = mcc_paths(cache, mcc)
        if not is_gzip_file(final_path):
            raise FileNotFoundError(f"missing cached MCC {mcc} at {final_path}")
        with gzip.open(final_path, "rt", encoding="utf-8", errors="replace") as gz:
            for parts in _iter_opencellid_rows(gz):
                entry = _parse_opencellid_row(parts)
                if entry is None:
                    continue
                key = (entry.radio, entry.mcc, entry.net, entry.area, entry.cell)
                index.setdefault(key, []).append(entry)
    return index
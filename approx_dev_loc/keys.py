"""PLMN, GCI, and OpenCelliD radio mapping."""
from __future__ import annotations


def parse_plmn(plmn: str) -> tuple[int, int]:
    digits = plmn.strip()
    if not digits.isdigit() or len(digits) not in (5, 6):
        raise ValueError(f"invalid plmn {plmn!r}")
    if len(digits) == 6:
        return int(digits[:3]), int(digits[3:])
    return int(digits[:3]), int(digits[3:5])


def parse_gci_hex(gci: str) -> int:
    raw = gci.strip().lower().removeprefix("0x")
    if not raw:
        raise ValueError("empty gci")
    return int(raw, 16)


def technology_to_radio(technology: str) -> str:
    t = technology.strip().lower()
    if t == "lte":
        return "LTE"
    if t == "nr":
        return "NR"
    raise ValueError(f"unsupported technology {technology!r}")


def split_gnb_id(nci: int, gnb_bits: int) -> int:
    mask = (1 << (36 - gnb_bits)) - 1
    return nci >> (36 - gnb_bits)


def lte_cell_low8(eci: int) -> int:
    return eci & 0xFF
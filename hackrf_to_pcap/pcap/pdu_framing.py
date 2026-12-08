"""Wireshark UDP framing for mac-nr and pdcp-nr (see packet-mac-nr.h / packet-pdcp-nr.h)."""
from __future__ import annotations

import struct

# mac-nr
MAC_NR_START = b"mac-nr"
MAC_NR_PAYLOAD_TAG = 0x01
MAC_NR_RNTI_TAG = 0x02
MAC_NR_UEID_TAG = 0x03
TDD_RADIO = 2
DIRECTION_DOWNLINK = 1
SI_RNTI = 4
C_RNTI = 3

# pdcp-nr
PDCP_NR_START = b"pdcp-nr"
PDCP_NR_PAYLOAD_TAG = 0x01
PDCP_NR_SEQNUM_LENGTH_TAG = 0x02
PDCP_NR_DIRECTION_TAG = 0x03
PDCP_NR_BEARER_TYPE_TAG = 0x04
PDCP_NR_BEARER_ID_TAG = 0x05
PDCP_NR_UEID_TAG = 0x06
PDCP_NR_MACI_PRES_TAG = 0x0F
PDCP_NR_CIPHER_DISABLED_TAG = 0x11
NR_SIGNALING_PLANE = 1
NR_USER_PLANE = 2
PDCP_NR_DIRECTION_DOWNLINK = 1
Bearer_DCCH = 1
Bearer_BCCH_BCH = 2
Bearer_BCCH_DL_SCH = 3
PDCP_NR_SN_LENGTH_12_BITS = 12


def wrap_mac_nr_pdu(
    pdu: bytes,
    *,
    direction: int = DIRECTION_DOWNLINK,
    rnti: int = 0xFFFF,
    ueid: int = 1,
    rnti_type: int = C_RNTI,
) -> bytes:
    out = bytearray(MAC_NR_START)
    out += struct.pack("<BBB", TDD_RADIO, direction, rnti_type)
    out.append(MAC_NR_RNTI_TAG)
    out += struct.pack(">H", rnti & 0xFFFF)
    out.append(MAC_NR_UEID_TAG)
    out += struct.pack(">H", ueid & 0xFFFF)
    out.append(MAC_NR_PAYLOAD_TAG)
    out += pdu
    return bytes(out)


def wrap_pdcp_nr_pdu(
    pdcp_pdu: bytes,
    *,
    ueid: int,
    direction: int = PDCP_NR_DIRECTION_DOWNLINK,
    plane: int = NR_SIGNALING_PLANE,
    bearer_type: int = Bearer_DCCH,
    bearer_id: int = 1,
    sn_bits: int = PDCP_NR_SN_LENGTH_12_BITS,
    maci_present: bool = True,
    ciphered: bool = True,
) -> bytes:
    out = bytearray(PDCP_NR_START)
    out.append(plane)
    if plane == NR_USER_PLANE:
        out.append(PDCP_NR_SEQNUM_LENGTH_TAG)
        out.append(sn_bits)
    out.append(PDCP_NR_DIRECTION_TAG)
    out.append(direction)
    out.append(PDCP_NR_BEARER_TYPE_TAG)
    out.append(bearer_type)
    out.append(PDCP_NR_BEARER_ID_TAG)
    out.append(bearer_id)
    out.append(PDCP_NR_UEID_TAG)
    out += struct.pack(">H", ueid & 0xFFFF)
    if maci_present:
        out.append(PDCP_NR_MACI_PRES_TAG)
    if not ciphered:
        out.append(PDCP_NR_CIPHER_DISABLED_TAG)
    out.append(PDCP_NR_PAYLOAD_TAG)
    out += pdcp_pdu
    return bytes(out)


def wrap_mac_nr_pdu_legacy(pdu: bytes) -> bytes:
    """Older test helper; prefer wrap_mac_nr_pdu."""
    hdr = b"mac-nr\x00"
    hdr += struct.pack("<BBBBI", 1, 2, 1, 0, 0)
    return hdr + pdu
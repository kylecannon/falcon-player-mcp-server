"""Read an .fseq file's header from disk, without touching the channel data.

Returns the same dict FPP's GET /api/sequence/{name}/meta does (fsequtils -j,
src/fseq/FSEQUtils.cpp), so the tool answers alike for a file on disk and a
file on the player.

Layout (FPP's FSEQFile.cpp):
  v2 (major 2): 0 "PSEQ", 4 u16 data offset, 6 minor, 7 major, 8 u16 fixed
     header length, 10 u32 channels per frame, 14 u32 frames, 18 step ms,
     19 flags, 20 compression (low nibble), 21 compression blocks,
     22 sparse range count, 24 u64 id; then 8-byte block entries, 6-byte
     sparse ranges (u24 start, u24 length), then variable headers.
  v1 (major 1): 4 u16 data offset, 6 minor, 7 major, 8 u16 header length,
     10 u32 channels per frame, 14 u32 frames, 18 u16 step ms; variable
     headers start at 28.
  A variable header is u16 length (counting these 4 bytes), 2 code bytes, data.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Any

MAX_HEADER_BYTES = 64 * 1024
COMPRESSION = {0: "none", 1: "zstd", 2: "zlib"}


class FseqError(Exception):
    """The file is not a readable .fseq; the message is one sentence."""


def _text(raw: bytes) -> str:
    raw = raw.split(b"\0", 1)[0]
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        # The wording fsequtils uses for a header that is not text.
        return f"<binary data of length {len(raw)}>"


def read_fseq_header(path: Path) -> dict[str, Any]:
    try:
        with path.open("rb") as f:
            fixed = f.read(32)
            if len(fixed) < 28 or fixed[:4] != b"PSEQ":
                raise FseqError(f"{path.name} is not an .fseq file (no PSEQ header).")
            offset = struct.unpack_from("<H", fixed, 4)[0]
            f.seek(0)
            head = f.read(min(max(offset, 32), MAX_HEADER_BYTES))
    except OSError as err:
        raise FseqError(f"Could not read {path.name}: {err.strerror or err}.") from None
    minor, major = head[6], head[7]
    try:
        if major == 2:
            return _v2(head, path.name, minor)
        if major == 1:
            return _v1(head, path.name, minor)
    except struct.error:
        raise FseqError(f"{path.name} has a truncated .fseq header.") from None
    raise FseqError(f"{path.name} is .fseq version {major}.{minor}, which is not supported (1 and 2 are).")


def _variable_headers(head: bytes, pos: int, end: int) -> dict[str, str]:
    out: dict[str, str] = {}
    while pos + 4 <= min(end, len(head)):
        (size,) = struct.unpack_from("<H", head, pos)
        if size < 4 or pos + size > len(head):
            break
        code = head[pos + 2 : pos + 4].decode("latin-1")
        out[code] = _text(head[pos + 4 : pos + size])
        pos += size
    return out


def _v2(head: bytes, name: str, minor: int) -> dict[str, Any]:
    (offset,) = struct.unpack_from("<H", head, 4)
    channels, frames = struct.unpack_from("<II", head, 10)
    step = head[18]
    comp = head[20] & 0x0F
    blocks, nranges = head[21], head[22]
    (uid,) = struct.unpack_from("<Q", head, 24)
    pos = 32 + blocks * 8
    ranges = []
    for i in range(nranges):
        start = int.from_bytes(head[pos + i * 6 : pos + i * 6 + 3], "little")
        length = int.from_bytes(head[pos + i * 6 + 3 : pos + i * 6 + 6], "little")
        if pos + i * 6 + 6 > len(head):
            raise struct.error("short")
        ranges.append({"Start": start, "Length": length})
    pos += nranges * 6
    maxc = max((r["Start"] + r["Length"] for r in ranges), default=channels)
    meta: dict[str, Any] = {
        "Name": name,
        "Version": f"2.{minor}",
        "ID": str(uid),
        "StepTime": step,
        "NumFrames": frames,
        "MaxChannel": maxc,
        "ChannelCount": channels,
        "variableHeaders": _variable_headers(head, pos, offset),
    }
    if ranges:
        meta["Ranges"] = ranges
    meta["CompressionType"] = comp
    meta["CompressionTypeString"] = COMPRESSION.get(comp, f"unknown ({comp})")
    return meta


def _v1(head: bytes, name: str, minor: int) -> dict[str, Any]:
    (offset,) = struct.unpack_from("<H", head, 4)
    (hdrlen,) = struct.unpack_from("<H", head, 8)
    channels, frames = struct.unpack_from("<II", head, 10)
    (step,) = struct.unpack_from("<H", head, 18)
    return {
        "Name": name,
        "Version": f"1.{minor}",
        "StepTime": step,
        "NumFrames": frames,
        "MaxChannel": channels,
        "ChannelCount": channels,
        "variableHeaders": _variable_headers(head, 28, hdrlen or offset),
        "CompressionType": 0,
        "CompressionTypeString": "none",
    }

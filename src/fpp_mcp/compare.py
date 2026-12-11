"""Compare a folder on this Mac with a media folder on the player.

Shared by fpp_compare and the upload tool, so both agree on what "up to date"
means. A file is the same when its size matches and the copy on disk is not
newer; FPP prints modification times to the minute, so both sides are cut to
the minute before they are compared.
"""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from fpp_mcp.tools.common import PlayerClock


@dataclass
class Comparison:
    same: list[str] = field(default_factory=list)
    differs: list[list[Any]] = field(default_factory=list)  # [name, reason, local_bytes, fpp_bytes]
    missing_on_fpp: list[str] = field(default_factory=list)
    only_on_fpp: list[str] = field(default_factory=list)

    @property
    def up_to_date(self) -> bool:
        return not self.differs and not self.missing_on_fpp


def local_files(folder: Path, pattern: str | None = None) -> dict[str, tuple[int, float]]:
    """name -> (bytes, modified as epoch seconds) for the plain files directly in `folder`."""
    out: dict[str, tuple[int, float]] = {}
    for entry in folder.iterdir():
        if entry.name.startswith(".") or not entry.is_file():
            continue
        if pattern and not fnmatch.fnmatch(entry.name.casefold(), pattern.casefold()):
            continue
        st = entry.stat()
        out[entry.name] = (st.st_size, st.st_mtime)
    return dict(sorted(out.items(), key=lambda kv: kv[0].casefold()))


def fpp_time(text: Any, clock: PlayerClock) -> datetime | None:
    """FPP's mtime, PHP date('m/d/y  h:i A') in the player's zone."""
    try:
        return clock.local(datetime.strptime(str(text), "%m/%d/%y  %I:%M %p"))
    except ValueError:
        return None


def compare_folders(
    local: dict[str, tuple[int, float]], remote_files: list[Any], clock: PlayerClock, pattern: str | None = None
) -> Comparison:
    remote: dict[str, tuple[Any, datetime | None]] = {}
    for f in remote_files:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str) or f.get("isDirectory"):
            continue
        if pattern and not fnmatch.fnmatch(f["name"].casefold(), pattern.casefold()):
            continue
        remote[f["name"]] = (f.get("sizeBytes"), fpp_time(f.get("mtime"), clock))
    result = Comparison()
    for name, (size, mtime) in local.items():
        if name not in remote:
            result.missing_on_fpp.append(name)
            continue
        fpp_size, fpp_mtime = remote[name]
        if fpp_size != size:
            result.differs.append([name, "size", size, fpp_size])
            continue
        local_minute = datetime.fromtimestamp(mtime, clock.local(datetime(2000, 1, 1)).tzinfo).replace(second=0, microsecond=0)
        if fpp_mtime is not None and local_minute > fpp_mtime:
            result.differs.append([name, "newer on disk", size, fpp_size])
        else:
            result.same.append(name)
    result.only_on_fpp = sorted((n for n in remote if n not in local), key=str.casefold)
    return result

"""Read-only questions about the player: files, playlists, schedule, sequences, logs, health.

Each tool answers in one call, in under 2 KB unless `verbose` returns FPP's raw
reply. Reply shapes are FPP 10.4's; the test fixtures cite the code that
produces each one.
"""

from __future__ import annotations

import asyncio
import fnmatch
import re
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.client import FppClient, FppError
from fpp_mcp.config import show_folder
from fpp_mcp.connect import make_client
from fpp_mcp.fseq import FseqError, read_fseq_header
from fpp_mcp.tools.common import (
    capped,
    dump,
    fpp_errors,
    path_name,
    read_clock,
    seconds_text,
)
from fpp_mcp.tools.registry import tool

SECTIONS = (("leadIn", "lead-in"), ("mainPlaylist", "main"), ("leadOut", "lead-out"))
MAX_PLAYLISTS_CHECKED = 25
MAX_SEQUENCES_CHECKED = 40
PARALLEL_READS = 4


def _num(value: Any) -> float | None:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- files


@tool("player", title="FPP files")
async def fpp_files(dir: str, pattern: str | None = None, host: str | None = None, verbose: bool = False) -> str:
    """List files in one FPP media folder (Sequences, Music, Videos, Images, Scripts,
    Logs, Effects). Each row is [name, bytes, modified]; modified is ISO 8601 with
    the player's own UTC offset. The reply also gives the Mac's clock and the
    player's, so clock drift shows. `pattern` is a case-insensitive wildcard such as
    *.fseq. verbose=true returns FPP's raw reply."""
    if not re.fullmatch(r"[A-Za-z0-9_]+", dir or ""):
        raise ToolError("The folder must be a plain FPP folder name such as Sequences or Music.")
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json(f"/api/files/{dir}")
        if verbose:
            return dump(raw)
        files = raw.get("files") if isinstance(raw, dict) else raw
        if not isinstance(files, list):
            status = raw.get("status") if isinstance(raw, dict) else None
            raise ToolError(f"FPP at {client.host} has no folder {dir!r} ({status or 'unexpected reply'}).")
        clock = await read_clock(client)
    rows: list[list[Any]] = []
    for f in files:
        if not isinstance(f, dict) or not isinstance(f.get("name"), str):
            continue
        name = f["name"]
        if pattern and not fnmatch.fnmatch(name.casefold(), pattern.casefold()):
            continue
        try:
            # FPP prints mtime with PHP's date('m/d/y  h:i A'): the player's local time, no offset.
            when = clock.local(datetime.strptime(f.get("mtime", ""), "%m/%d/%y  %I:%M %p")).isoformat()
        except ValueError:
            when = f.get("mtime")
        isdir = bool(f.get("isDirectory"))
        rows.append([name + "/" if isdir else name, f.get("sizeBytes"), when])
    out: dict[str, Any] = {"dir": dir, "count": len(rows)}
    out["mac_time"] = clock.mac_now.isoformat(timespec="seconds")
    if clock.player_now is not None:
        out["player_time"] = clock.player_now.isoformat(timespec="seconds")
        out["drift_s"] = clock.drift_seconds
    else:
        out["player_time"] = None
    out["cols"] = ["name", "bytes", "modified"]
    out["files"] = rows
    return capped(out, [rows])


# ------------------------------------------------------------ playlists


@tool("player", title="FPP playlists")
async def fpp_playlists(host: str | None = None, verbose: bool = False) -> str:
    """Every playlist with its item count and running time, and whether FPP's own
    check found a problem. verbose=true returns FPP's raw reply."""
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json("/api/playlists/validate")
    if verbose:
        return dump(raw)
    if not isinstance(raw, list):
        raise ToolError(f"FPP at {client.host} returned an unexpected playlist list; check the player's version.")
    rows = [
        [p.get("name"), p.get("total_items"), seconds_text(p.get("total_duration")), bool(p.get("valid"))]
        for p in raw
        if isinstance(p, dict)
    ]
    return capped({"count": len(rows), "cols": ["name", "items", "length", "valid"], "playlists": rows}, [rows])


def _item_row(n: int, e: dict[str, Any]) -> list[Any]:
    kind = e.get("type")
    seq = e.get("sequenceName") or None
    media = e.get("mediaName") or None
    if kind == "pause":
        seq = "(pause)"
    elif kind not in ("sequence", "media", "both"):
        detail = next((e[k] for k in ("name", "command", "scriptName", "imagePath", "url") if e.get(k)), "")
        seq = f"({kind}: {detail})" if detail else f"({kind})"
    row: list[Any] = [n, seq, media, seconds_text(e.get("duration"))]
    if e.get("enabled") in (0, "0", False):
        row.append("off")
    return row


@tool("player", title="FPP playlist")
async def fpp_playlist_get(name: str, host: str | None = None, verbose: bool = False) -> str:
    """One playlist as short rows [item number, sequence, media, length] per section
    (lead-in, main, lead-out; "off" marks a disabled item), with repeat, random and
    totals. verbose=true returns FPP's raw reply."""
    path = f"/api/playlist/{path_name(name, 'playlist')}"
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json(path)
    if verbose:
        return dump(raw)
    if not isinstance(raw, dict):
        raise ToolError(f"FPP at {client.host} returned an unexpected playlist; check the player's version.")
    info = raw.get("playlistInfo") if isinstance(raw.get("playlistInfo"), dict) else {}
    out: dict[str, Any] = {"name": raw.get("name") or name}
    if raw.get("desc"):
        out["desc"] = raw["desc"]
    out.update(
        repeat=bool(raw.get("repeat")),
        random=bool(raw.get("random")),
        pause_ms=raw.get("globalPauseBetweenSequencesMS") or 0,
        items=info.get("total_items"),
        length=seconds_text(info.get("total_duration")),
        cols=["n", "sequence", "media", "length", "off?"],
    )
    lists: list[list[Any]] = []
    for key, label in SECTIONS:
        entries = raw.get(key)
        if isinstance(entries, list) and entries:
            rows = [_item_row(i + 1, e) for i, e in enumerate(entries) if isinstance(e, dict)]
            out[label] = rows
            lists.append(rows)
    return capped(out, lists)


def _media_seconds(text: Any) -> float | None:
    """Seconds from FPP's human_playtime(), such as 03m:04s or 01h:03m:04s."""
    m = re.fullmatch(r"(?:(\d+)h:)?(\d+)m:(\d+)s", str(text or ""))
    return int(m[1] or 0) * 3600 + int(m[2]) * 60 + int(m[3]) if m else None


def _seq_seconds(meta: Any) -> float | None:
    if not isinstance(meta, dict):
        return None
    step, frames = _num(meta.get("StepTime")), _num(meta.get("NumFrames"))
    return step * frames / 1000 if step and step > 0 and frames and frames > 0 else None


@tool("player", title="FPP playlist check")
async def fpp_playlist_validate(name: str | None = None, host: str | None = None, verbose: bool = False) -> str:
    """Check one playlist, or all of them: every item's sequence and media exist,
    item, sequence and media lengths agree (within a second or two), and no item is
    disabled or empty. verbose=true returns FPP's raw validation reply."""
    with fpp_errors():
        client = make_client(host)
        checks = await client.get_json("/api/playlists/validate")
        if verbose:
            return dump(checks)
        if not isinstance(checks, list):
            raise ToolError(f"FPP at {client.host} returned an unexpected validation reply; check the player's version.")
        chosen = [c for c in checks if isinstance(c, dict) and (name is None or c.get("name") == name)]
        if not chosen:
            raise ToolError(f"FPP at {client.host} has no playlist named {name!r}; list them with fpp_playlists.")
        notes: list[str] = []
        skipped: set[str] = set()  # playlists whose lengths could not all be checked
        if len(chosen) > MAX_PLAYLISTS_CHECKED:
            for c in chosen[MAX_PLAYLISTS_CHECKED:]:
                skipped.add(c["name"])
            notes.append(
                f"{len(chosen) - MAX_PLAYLISTS_CHECKED} of {len(chosen)} playlists were not checked "
                f"(limit {MAX_PLAYLISTS_CHECKED} per call); name one to check it"
            )
            chosen = chosen[:MAX_PLAYLISTS_CHECKED]
        gate = asyncio.Semaphore(PARALLEL_READS)  # the version check already ran on the call above

        async def read_one(path: str) -> Any:
            async with gate:
                try:
                    return await client.get_json(path)
                except FppError as err:
                    return err

        lists = await asyncio.gather(
            *(read_one(f"/api/playlist/{path_name(str(c['name']), 'playlist')}") for c in chosen)
        )
        playlists = {c["name"]: p for c, p in zip(chosen, lists) if isinstance(p, dict)}
        wanted = sorted(
            {
                e["sequenceName"]
                for p in playlists.values()
                for key, _ in SECTIONS
                for e in p.get(key) or []
                if isinstance(e, dict) and e.get("sequenceName") and e.get("enabled") not in (0, "0", False)
            }
        )
        sequences = wanted[:MAX_SEQUENCES_CHECKED]
        metas = await asyncio.gather(
            *(read_one(f"/api/sequence/{path_name(s, 'sequence')}/meta") for s in sequences)
        )
        seq_len = {s: _seq_seconds(m) for s, m in zip(sequences, metas)}
        unread_seq: dict[str, Any] = {s: m for s, m in zip(sequences, metas) if isinstance(m, FppError)}
        # FPP answers 200 with StepTime and NumFrames of -1 when fsequtils cannot read the file.
        unread_seq.update(
            {s: "FPP could not read its header" for s in sequences if s not in unread_seq and seq_len[s] is None}
        )
        unread_seq.update({s: "over the per-call limit" for s in wanted[MAX_SEQUENCES_CHECKED:]})
        try:
            music = await client.get_json("/api/files/Music")
            media_known = True
        except FppError:
            music, media_known = {}, False
        if not media_known:
            notes.append("the Music folder could not be read, so media lengths were not checked")
    media_len = {
        f["name"]: _media_seconds(f.get("playtimeSeconds"))
        for f in (music.get("files") if isinstance(music, dict) else None) or []
        if isinstance(f, dict) and "name" in f
    }
    if unread_seq:
        notes.append(
            "sequence lengths not read for: "
            + ", ".join(f"{n} ({str(why)[:60]})" for n, why in list(unread_seq.items())[:5])
            + ("..." if len(unread_seq) > 5 else "")
        )
    problems: list[str] = []
    ok: list[str] = []
    unchecked: list[str] = sorted(skipped)
    for c in chosen:
        pname = c["name"]
        found = [f"{m}" for m in c.get("messages") or []]
        pl = playlists.get(pname)
        if pl is None:
            found.append("could not be read, so its items and lengths were not checked")
            unchecked.append(pname)
        else:
            total = 0
            for key, label in SECTIONS:
                for i, e in enumerate(pl.get(key) or []):
                    if not isinstance(e, dict):
                        continue
                    total += 1
                    where = f"{label} #{i + 1}"
                    if e.get("enabled") in (0, "0", False):
                        found.append(f"{where}: disabled")
                        continue
                    kind = e.get("type")
                    if (kind in ("sequence", "both") and not e.get("sequenceName")) or (
                        kind == "media" and not e.get("mediaName")
                    ):
                        found.append(f"{where}: empty")
                    if kind != "both":
                        continue
                    if e.get("sequenceName") in unread_seq or not media_known:
                        if pname not in unchecked:
                            unchecked.append(pname)
                        found.append(f"{where}: lengths not checked")
                        continue
                    sl = seq_len.get(e.get("sequenceName"))
                    item = _num(e.get("duration"))
                    ml = media_len.get(e.get("mediaName"))
                    if ml is None:
                        # Not in the Music listing (video, say) or FPP has not measured it yet.
                        if pname not in unchecked:
                            unchecked.append(pname)
                        found.append(f"{where}: media length not known, so it was not compared")
                    if sl and item is not None and abs(sl - item) > 1:
                        found.append(
                            f"{where}: item says {seconds_text(item)} but sequence is {seconds_text(sl)}"
                        )
                    if sl and ml is not None and abs(sl - ml) > 2:
                        found.append(f"{where}: sequence {seconds_text(sl)} but media {seconds_text(ml)}")
            if total == 0:
                found.append("has no items")
        if found:
            problems += [f"{pname}: {f}" for f in found]
        else:
            ok.append(pname)
    out: dict[str, Any] = {"checked": len(chosen) - len([u for u in unchecked if u not in skipped]), "ok": ok,
                           "problems": problems}
    if unchecked:
        out["not_fully_checked"] = unchecked
    if notes:
        out["notes"] = notes
    return capped(out, [ok, problems])


# ------------------------------------------------------------- sequence


def resolve_local(path: str, what: str) -> Path:
    """A file or folder under the show folder (FPP_SHOW_DIR, else the default show folder); relative paths start there."""
    show = show_folder()
    try:
        root = show.resolve(strict=True)
        target = (root / Path(path).expanduser()).resolve(strict=True)
    except OSError:
        raise ToolError(f"The {what} {path!r} does not exist in the show folder {show}.") from None
    if target != root and root not in target.parents:
        raise ToolError(f"The {what} {path!r} is outside the show folder {show}; only the show folder is read.")
    return target


@tool("player", title="FPP sequence info")
async def fpp_fseq_info(
    name: str | None = None, path: str | None = None, host: str | None = None, verbose: bool = False
) -> str:
    """What an .fseq says about itself: channel count, frames, step time, length,
    sparse channel ranges, and the media file named inside the file (its `mf` header,
    not its file name). Give `name` for a sequence on the player, or `path` for a file
    in the show folder on this Mac (absolute, or relative to the show folder); the
    local file is read from its header only. verbose=true returns the raw header."""
    if bool(name) == bool(path):
        raise ToolError("Give either name (a sequence on the player) or path (a file in the show folder).")
    if path:
        file = resolve_local(path, "sequence file")
        try:
            raw = read_fseq_header(file)
        except FseqError as err:
            raise ToolError(str(err)) from None
        where, name = "the file", file.name
    else:
        with fpp_errors():
            client = make_client(host)
            raw = await client.get_json(f"/api/sequence/{path_name(name, 'sequence')}/meta")
        where = f"FPP at {client.host}"
    if verbose:
        return dump(raw)
    if not isinstance(raw, dict):
        raise ToolError(f"{where} returned an unexpected sequence reply; check the player's version.")
    if raw.get("NumFrames") in (-1, None) or raw.get("StepTime") in (-1, None):
        raise ToolError(f"{where} could not read {name!r} as a sequence; check the file is a valid .fseq.")
    headers = raw.get("variableHeaders") if isinstance(raw.get("variableHeaders"), dict) else {}
    mf = headers.get("mf")
    # fsequtils prints a header that is not text as "<binary data of length N>"; that is not a file name.
    binary = isinstance(mf, str) and re.fullmatch(r"<binary data of length \d+>", mf) is not None
    media_file = None if binary or not mf else re.split(r"[\\/]", str(mf))[-1]
    step = _num(raw.get("StepTime"))
    length = _seq_seconds(raw)
    out: dict[str, Any] = {
        "name": raw.get("Name") or name,
        "version": raw.get("Version"),
        "channels": raw.get("ChannelCount"),
        "max_channel": raw.get("MaxChannel"),
        "frames": raw.get("NumFrames"),
        "step_ms": raw.get("StepTime"),
        "fps": round(1000 / step, 1) if step else None,
        "length": seconds_text(length),
        "length_s": round(length, 2) if length is not None else None,
        # Ranges come from fsequtils as {Start, Length}; shown as [start, length].
        "sparse_ranges": [[r.get("Start"), r.get("Length")] for r in raw.get("Ranges") or [] if isinstance(r, dict)],
        "compression": raw.get("CompressionTypeString"),
        "media_file": media_file,
        "media_header": mf or None,
    }
    if binary:
        out["media_header"] = None
        out["note"] = "the media header holds binary data, so the media file is unknown"
    return capped(out, [out["sparse_ranges"]])


# ------------------------------------------------------------- schedule

DAYS = {
    0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat", 7: "Every day", 8: "Weekdays",
    9: "Weekends", 10: "Mon/Wed/Fri", 11: "Tue-Thu", 12: "Sun-Thu", 13: "Fri/Sat", 14: "Odd days", 15: "Even days",
}  # ScheduleEntry.h INX_*
STOP = {0: "graceful", 1: "hard", 2: "graceful loop"}


def _day_text(index: Any) -> Any:
    if isinstance(index, int) and index & 0x10000:  # INX_DAY_MASK: one bit per weekday
        bits = [(0x04000, "Su"), (0x02000, "M"), (0x01000, "Tu"), (0x00800, "W"), (0x00400, "Th"), (0x00200, "F"), (0x00100, "Sa")]
        return "/".join(label for bit, label in bits if index & bit)
    return DAYS.get(index, index)


@tool("player", title="FPP schedule")
async def fpp_schedule_get(host: str | None = None, verbose: bool = False) -> str:
    """The schedule entries in priority order (the first row wins over later ones),
    with days, times, dates, repeat and stop type. verbose=true returns FPP's raw reply."""
    with fpp_errors():
        client = make_client(host)
        raw = await client.get_json("/api/schedule")
    if verbose:
        return dump(raw)
    if not isinstance(raw, list):
        raise ToolError(f"FPP at {client.host} returned an unexpected schedule; check the player's version.")
    rows = []
    for i, e in enumerate(raw):
        if not isinstance(e, dict):
            continue
        what = e.get("playlist") or f"command: {e.get('command', '?')}"
        rows.append(
            [
                i + 1,
                what,
                "on" if e.get("enabled") else "off",
                _day_text(e.get("day")),
                f"{e.get('startTime')}-{e.get('endTime')}",
                f"{e.get('startDate')}..{e.get('endDate')}",
                "repeat" if e.get("repeat") else "once",
                STOP.get(e.get("stopType"), e.get("stopType")),
            ]
        )
    cols = ["priority", "what", "enabled", "days", "times", "dates", "repeat", "stop"]
    return capped({"count": len(rows), "cols": cols, "entries": rows}, [rows])


def _subtract(span: tuple[float, float], busy: list[tuple[float, float]]) -> list[tuple[float, float]]:
    pieces = [span]
    for b0, b1 in busy:
        nxt = []
        for s0, s1 in pieces:
            if b1 <= s0 or b0 >= s1:
                nxt.append((s0, s1))
                continue
            if s0 < b0:
                nxt.append((s0, b0))
            if b1 < s1:
                nxt.append((b1, s1))
        pieces = nxt
    return pieces


@tool("player", title="FPP schedule preview")
async def fpp_schedule_preview(days: int = 7, host: str | None = None, verbose: bool = False) -> str:
    """What the schedule plays over the next 1 to 31 days, per day, after priorities:
    a higher entry takes the time it covers from the ones below it, and an entry
    with dates appears only on those dates. Windows are the scheduled start and end;
    a playlist that is not set to repeat may finish sooner. Uses FPP's own expansion
    of the schedule rules. verbose=true returns FPP's raw reply."""
    days = max(1, min(31, int(days)))
    with fpp_errors():
        client = make_client(host)
        clock = await read_clock(client)
        start = int(clock.mac_now.timestamp())
        raw = await client.get_json(
            "/api/fppd/schedule/range", params={"start": start, "end": start + days * 86400}
        )
    if verbose:
        return dump(raw)
    sched = raw.get("schedule") if isinstance(raw, dict) else None
    if not isinstance(sched, dict) or not isinstance(sched.get("items"), list):
        message = raw.get("Message") if isinstance(raw, dict) else None
        raise ToolError(f"FPP at {client.host} could not preview the schedule ({message or 'unexpected reply'}).")
    tz = clock.tz or clock.mac_now.tzinfo
    first = _num(sched.get("rangeStart")) or start
    last = _num(sched.get("rangeEnd")) or start + days * 86400
    # Entries run in priority order. FPP flags a lower entry `overridden` while a higher one
    # covers its start, yet fppd still starts it once the higher one ends, so the
    # subtraction below decides what plays, not that flag.
    items = sorted(
        (i for i in sched["items"] if isinstance(i, dict) and i.get("enabled") and i.get("type") != "command"),
        key=lambda i: (i.get("priority", 0), i.get("startTime", 0)),
    )
    busy: list[tuple[float, float]] = []
    plays: list[tuple[float, float, str]] = []
    for it in items:
        span = (float(it["startTime"]), float(it["endTime"]))
        for s0, s1 in _subtract(span, busy):
            plays.append((max(s0, first), min(s1, last), str(it.get("playlist") or it.get("command"))))
        busy.append(span)
    by_day: dict[str, list[tuple[datetime, datetime, str]]] = {}
    for s0, s1, label in plays:
        if s1 <= s0:
            continue
        cur = datetime.fromtimestamp(s0, tz)
        end = datetime.fromtimestamp(s1, tz)
        while cur < end:
            midnight = datetime.combine(cur.date() + timedelta(days=1), datetime.min.time(), tzinfo=tz)
            seg_end = min(end, midnight)
            by_day.setdefault(cur.strftime("%Y-%m-%d %a"), []).append((cur, seg_end, label))
            cur = seg_end
    out_days: list[list[Any]] = []
    day = datetime.fromtimestamp(first, tz).date()
    for _ in range(days):
        key = datetime.combine(day, datetime.min.time(), tzinfo=tz).strftime("%Y-%m-%d %a")
        segs = sorted(by_day.get(key, []), key=lambda s: s[0])
        text = [
            f"{a:%H:%M}-{'24:00' if b.date() > a.date() else b.strftime('%H:%M')} {label}" for a, b, label in segs
        ]
        out_days.append([key, text])
        day += timedelta(days=1)
    out: dict[str, Any] = {"days": days, "scheduler": "on" if sched.get("enabled") else "off", "plan": out_days}
    if not clock.tz:
        out["note"] = "the player's time zone could not be read, so times are in the Mac's zone"
    return capped(out, [out_days])


# ----------------------------------------------------------------- logs


@tool("player", title="FPP logs")
async def fpp_logs(lines: int = 50, grep: str | None = None, host: str | None = None, verbose: bool = False) -> str:
    """The newest lines of fppd's log (logs/fppd.log), with the current log level
    per channel. `grep` keeps only lines containing that text (case-insensitive),
    searched in the last 2000 lines. verbose=true returns the raw log text."""
    lines = max(1, min(1000, int(lines)))
    window = 2000 if grep else lines
    with fpp_errors():
        client = make_client(host)
        text = await client.get_text("/api/file/Logs/fppd.log", params={"tail": window})
        if verbose:
            return text
        try:
            settings = await client.get_json("/api/fppd/log")
        except FppError:
            settings = None
    found = text.splitlines()[-window:]
    if grep:
        found = [ln for ln in found if grep.casefold() in ln.casefold()]
    found = [ln if len(ln) <= 240 else ln[:239] + "…" for ln in found[-lines:]]
    out: dict[str, Any] = {"file": "fppd.log", "count": len(found)}
    levels = settings.get("log") if isinstance(settings, dict) else None
    if isinstance(levels, dict) and levels:
        distinct = set(levels.values())
        out["levels"] = next(iter(distinct)) if len(distinct) == 1 else levels
    out["lines"] = found
    return capped(out, [found], from_start=True)


# --------------------------------------------------------------- health

DISK_FULL_PCT = 90
HOT_C = 75
DRIFT_S = 5


def _celsius(sensor: dict[str, Any]) -> float | None:
    value = _num(sensor.get("value"))
    if value is None:
        return None
    return (value - 32) * 5 / 9 if str(sensor.get("postfix", "")).upper().endswith("F") else value


@tool("player", title="FPP health")
async def fpp_health(host: str | None = None, verbose: bool = False) -> str:
    """One health check: whether fppd runs, its warnings, disk use, temperature, CPU
    and memory, pending restart or reboot, and how far the player's clock is from
    the Mac's. `problems` lists anything that needs attention. verbose=true returns
    FPP's raw replies."""
    with fpp_errors():
        client = make_client(host)
        status = await client.get_json("/api/system/status")
        try:
            warnings = await client.get_json("/api/fppd/warnings")  # fppd must be running
        except FppError:
            warnings = None
        clock = await read_clock(client)
    if verbose:
        return dump({"system_status": status, "warnings": warnings, "time": clock.player_now and clock.player_now.isoformat()})
    if not isinstance(status, dict):
        raise ToolError(f"FPP at {client.host} returned an unexpected system status; check the player's version.")
    if not isinstance(warnings, list):
        warnings = status.get("warnings") or []
    problems: list[str] = []
    fppd = status.get("fppd")
    if fppd != "running":
        problems.append(f"fppd is {fppd or 'not reporting'}")
    problems += [str(w) for w in warnings]
    util = (status.get("advancedView") or {}).get("Utilization") or {}
    disk: dict[str, Any] = {}
    for key, label in (("Media", "media"), ("Root", "root")):
        d = (util.get("Disk") or {}).get(key) or {}
        free, total = _num(d.get("Free")), _num(d.get("Total"))
        if free is not None and total:
            used = round(100 * (1 - free / total))
            disk[label] = {"free_gb": round(free / 1e9, 1), "used_pct": used}
            if used >= DISK_FULL_PCT:
                problems.append(f"{label} disk is {used}% full")
    temps = []
    for s in status.get("sensors") or []:
        if isinstance(s, dict) and s.get("valueType") == "Temperature":
            c = _celsius(s)
            if c is not None:
                temps.append({"label": s.get("label"), "c": round(c, 1)})
                if c >= HOT_C:
                    problems.append(f"{s.get('label')} is {c:.0f} C")
    drift = clock.drift_seconds
    if drift is not None and abs(drift) > DRIFT_S:
        problems.append(f"the player's clock is {abs(drift)} s {'ahead of' if drift > 0 else 'behind'} the Mac's")
    if status.get("rebootFlag"):
        problems.append("a reboot is pending")
    if status.get("restartFlag"):
        problems.append("an fppd restart is pending")
    if (status.get("fppdRestartBlocked") or {}).get("blocked"):
        problems.append("systemd is holding fppd back after repeated restarts")
    out: dict[str, Any] = {
        "ok": not problems,
        "fppd": fppd,
        "state": status.get("status_name"),
        "version": status.get("version"),
        "cpu_pct": util.get("CPU"),
        "mem_pct": util.get("Memory"),
        "temps": temps,
        "disk": disk,
        "player_time": clock.player_now.isoformat(timespec="seconds") if clock.player_now else None,
        "mac_time": clock.mac_now.isoformat(timespec="seconds"),
        "drift_s": drift,
        "problems": problems,
    }
    return capped(out, [problems])

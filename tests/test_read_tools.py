"""The read tools against the fake FPP.

Reply fixtures under tests/fixtures/replies/ are built from FPP 10.4's code:
- files: GetFiles/GetFilesHelper, www/api/controllers/files.php (mtime is PHP
  date('m/d/y  h:i A') in the player's zone); playtimeSeconds is human_playtime()
  in www/common.php.
- playlists: playlist_list_validate() and playlist_get(), www/api/controllers/playlist.php.
- sequence meta: GetSequenceMetaData() and `fsequtils -j`, src/fseq/FSEQUtils.cpp.
- schedule: GetSchedule() in www/api/controllers/schedule.php; the range is
  Scheduler::GetScheduleRange()/BuildScheduleRangeItem(), src/Scheduler.cpp.
- logs: GET /api/fppd/log only returns log levels (GetLogSettings, src/httpAPI.cpp),
  so lines come from GET /api/file/Logs/fppd.log (GetFileImpl, files.php), whose
  line prefix is built in src/log.cpp.
- health: SystemGetStatus()/finalizeStatusJson() in www/api/controllers/system.php,
  GetSystemInfoJsonInternal() in www/common.php, /api/fppd/warnings in src/httpAPI.cpp,
  /api/time (settings.php) and the TimeZone setting (GetSetting()).
"""

import json
import os
from datetime import datetime, timezone

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import common, read
from fpp_mcp.tools.registry import _registry, load_all

# The fake player's /api/time is Fri Dec 11 15:30:12 EST 2026 = 20:30:12 UTC.
PLAYER_NOW = datetime(2026, 12, 11, 20, 30, 12, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def mac_clock(monkeypatch):
    monkeypatch.setattr(common, "mac_now", lambda: PLAYER_NOW.astimezone())


def under_2kb(text: str) -> dict:
    assert len(text.encode()) < 2048, len(text.encode())
    return json.loads(text)


def test_every_read_tool_is_in_the_player_group_and_read_only():
    load_all()
    names = {fn.__name__: opts["annotations"] for fn, opts in _registry["player"]}
    for n in ("fpp_files", "fpp_playlists", "fpp_playlist_get", "fpp_playlist_validate", "fpp_fseq_info",
              "fpp_schedule_get", "fpp_schedule_preview", "fpp_logs", "fpp_health"):
        assert names[n].read_only_hint is True and names[n].destructive_hint is False


# -- fpp_files

async def test_files_mtime_is_iso_with_the_players_offset_and_the_mac_clock_is_shown(fake_fpp):
    out = under_2kb(await read.fpp_files("Sequences", host=fake_fpp.address))
    rows = {r[0]: r for r in out["files"]}
    assert rows["Carol of the Bells.fseq"] == ["Carol of the Bells.fseq", 12345678, "2026-12-09T19:47:00-05:00"]
    assert rows["Grand Finale.fseq"][2] == "2026-12-10T11:05:00-05:00"
    assert rows["old/"][1] == 0
    assert out["player_time"] == "2026-12-11T15:30:12-05:00"
    assert out["mac_time"].startswith("2026-12-11T") and out["drift_s"] == 0


async def test_files_shows_drift_when_the_clocks_differ(fake_fpp, monkeypatch):
    monkeypatch.setattr(common, "mac_now", lambda: PLAYER_NOW.replace(second=2).astimezone())
    out = json.loads(await read.fpp_files("Sequences", host=fake_fpp.address))
    assert out["drift_s"] == 10


async def test_files_pattern_and_summer_offset(fake_fpp):
    fake_fpp.set_reply("GET", "/api/settings/TimeZone", {"value": "America/Chicago"})
    out = json.loads(await read.fpp_files("Sequences", "*.FSEQ", host=fake_fpp.address))
    assert [r[0] for r in out["files"]] == ["Carol of the Bells.fseq", "Grand Finale.fseq"]
    assert out["files"][0][2] == "2026-12-09T19:47:00-06:00"


async def test_files_without_a_readable_zone_still_answers(fake_fpp):
    fake_fpp.set_reply("GET", "/api/settings/TimeZone", {"status": "ERROR"})
    out = json.loads(await read.fpp_files("Music", host=fake_fpp.address))
    assert out["player_time"] is None and out["files"][0][2].startswith("2026-12-09T19:46:00")


async def test_files_verbose_is_the_raw_reply(fake_fpp):
    raw = json.loads(await read.fpp_files("Sequences", host=fake_fpp.address, verbose=True))
    assert raw["status"] == "ok" and raw["files"][0]["mtime"] == "12/09/26  07:47 PM"


async def test_files_size_cap(fake_fpp):
    many = [{"name": f"Sequence number {i:03d}.fseq", "mtime": "12/09/26  07:47 PM", "sizeBytes": i, "sizeHuman": "x"}
            for i in range(300)]
    fake_fpp.set_reply("GET", "/api/files/Sequences", {"status": "ok", "files": many})
    out = under_2kb(await read.fpp_files("Sequences", host=fake_fpp.address))
    assert out["count"] == 300 and out["omitted"] > 0 and len(out["files"]) + out["omitted"] == 300
    verbose = await read.fpp_files("Sequences", host=fake_fpp.address, verbose=True)
    assert len(verbose.encode()) > 2048


async def test_files_refuses_a_folder_that_is_not_a_plain_name(fake_fpp):
    with pytest.raises(ToolError):
        await read.fpp_files("../etc", host=fake_fpp.address)
    assert fake_fpp.requests == []


async def test_files_unknown_folder_is_one_sentence(fake_fpp):
    fake_fpp.set_reply("GET", "/api/files/Nope", {"status": "Invalid Directory"})
    with pytest.raises(ToolError, match="Invalid Directory"):
        await read.fpp_files("Nope", host=fake_fpp.address)


# -- playlists

async def test_playlists_list_counts_and_running_times(fake_fpp):
    out = under_2kb(await read.fpp_playlists(host=fake_fpp.address))
    assert out["playlists"] == [["Grand Finale", 1, "4:30", True], ["Upbeat Christmas", 4, "8:52", False]]
    raw = json.loads(await read.fpp_playlists(host=fake_fpp.address, verbose=True))
    assert raw[1]["issues"][0]["index"] == 2


async def test_playlist_get_rows_and_totals(fake_fpp):
    out = under_2kb(await read.fpp_playlist_get("Upbeat Christmas", host=fake_fpp.address))
    assert out["repeat"] is True and out["random"] is False and out["items"] == 4 and out["length"] == "8:52"
    assert out["main"][0] == [1, "Carol of the Bells.fseq", "Carol of the Bells.mp3", "3:04"]
    assert out["main"][1] == [2, "(pause)", None, "0:08"]
    assert out["main"][3][-1] == "off"
    assert "lead-in" not in out
    assert ("GET", "/api/playlist/Upbeat%20Christmas") in fake_fpp.requests


async def test_playlist_get_verbose_and_missing_playlist(fake_fpp):
    raw = json.loads(await read.fpp_playlist_get("Upbeat Christmas", host=fake_fpp.address, verbose=True))
    assert raw["mainPlaylist"][0]["sequenceName"] == "Carol of the Bells.fseq"
    with pytest.raises(ToolError, match="HTTP 404"):
        await read.fpp_playlist_get("Nope", host=fake_fpp.address)
    with pytest.raises(ToolError):
        await read.fpp_playlist_get("a/b", host=fake_fpp.address)


async def test_playlist_get_size_cap(fake_fpp):
    items = [{"type": "both", "enabled": 1, "sequenceName": f"A fairly long sequence name {i}.fseq",
              "mediaName": f"A fairly long media name {i}.mp3", "duration": 200} for i in range(80)]
    fake_fpp.set_reply("GET", "/api/playlist/Big", {"name": "Big", "mainPlaylist": items,
                                                     "playlistInfo": {"total_items": 80, "total_duration": 16000}})
    out = under_2kb(await read.fpp_playlist_get("Big", host=fake_fpp.address))
    assert out["items"] == 80 and out["omitted"] == 80 - len(out["main"])


async def test_playlist_validate_reports_missing_media_length_and_disabled_items(fake_fpp):
    out = under_2kb(await read.fpp_playlist_validate(host=fake_fpp.address))
    assert out["checked"] == 1 and out["ok"] == ["Grand Finale"]
    assert out["not_fully_checked"] == ["Upbeat Christmas"]
    text = "\n".join(out["problems"])
    assert "Media 'Missing Song.mp3' not found" in text
    assert "media length not known" in text
    assert "main #3: item says 5:30 but sequence is 4:30" in text
    assert "main #4: disabled" in text


async def test_playlist_validate_one_playlist_and_unknown_name(fake_fpp):
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out == {"checked": 1, "ok": ["Grand Finale"], "problems": []}
    with pytest.raises(ToolError, match="no playlist named 'Nope'"):
        await read.fpp_playlist_validate("Nope", host=fake_fpp.address)


async def test_playlist_validate_flags_sequence_and_media_that_disagree(fake_fpp):
    fake_fpp.set_reply("GET", "/api/files/Music", {"status": "ok", "files": [
        {"name": "Grand Finale.mp3", "playtimeSeconds": "05m:30s"}]})
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out["problems"] == ["Grand Finale: main #1: sequence 4:30 but media 5:30"]


async def test_playlist_validate_flags_an_empty_playlist(fake_fpp):
    fake_fpp.set_reply("GET", "/api/playlist/Grand Finale", {"name": "Grand Finale", "mainPlaylist": []})
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out["problems"] == ["Grand Finale: has no items"]


async def test_playlist_validate_never_counts_an_unread_item_as_ok(fake_fpp):
    fake_fpp.set_reply("GET", "/api/sequence/Grand Finale.fseq/meta", {"status": "ERROR"})
    fake_fpp.refuse = {"/api/sequence/Grand Finale.fseq/meta": 500}
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out["ok"] == [] and out["not_fully_checked"] == ["Grand Finale"]
    assert "lengths not checked" in "\n".join(out["problems"]) and "Grand Finale.fseq" in "\n".join(out["notes"])


async def test_playlist_validate_does_not_count_an_unreadable_header_as_ok(fake_fpp):
    # FPP answers 200 with StepTime and NumFrames of -1 when fsequtils cannot read the file.
    fake_fpp.set_reply("GET", "/api/sequence/Grand Finale.fseq/meta",
                       {"Name": "Grand Finale.fseq", "StepTime": -1, "NumFrames": -1})
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out["ok"] == [] and out["not_fully_checked"] == ["Grand Finale"]
    assert "could not read its header" in "\n".join(out["notes"])


async def test_playlist_validate_does_not_count_unknown_media_length_as_ok(fake_fpp):
    fake_fpp.set_reply("GET", "/api/files/Music", {"files": []})
    out = json.loads(await read.fpp_playlist_validate("Grand Finale", host=fake_fpp.address))
    assert out["ok"] == [] and out["not_fully_checked"] == ["Grand Finale"]
    assert "media length not known" in "\n".join(out["problems"])


async def test_playlist_validate_names_playlists_beyond_the_limit(fake_fpp, monkeypatch):
    monkeypatch.setattr(read, "MAX_PLAYLISTS_CHECKED", 1)
    out = json.loads(await read.fpp_playlist_validate(host=fake_fpp.address))
    assert out["not_fully_checked"] == ["Upbeat Christmas"] and "Upbeat Christmas" not in out["ok"]
    assert "not checked" in out["notes"][0]


async def test_playlist_validate_verbose_is_the_raw_reply(fake_fpp):
    raw = json.loads(await read.fpp_playlist_validate(host=fake_fpp.address, verbose=True))
    assert raw[1]["valid"] is False


# -- fpp_fseq_info

async def test_fseq_info_names_the_media_from_the_header_not_the_file_name(fake_fpp):
    out = under_2kb(await read.fpp_fseq_info("Carol of the Bells.fseq", host=fake_fpp.address))
    assert out["media_file"] == "Lindsey Stirling - Carol of the Bells.mp3"
    assert out["media_file"] != "Carol of the Bells.mp3"
    assert out["media_header"].startswith("/Users/kyle/Music/")
    assert (out["channels"], out["frames"], out["step_ms"], out["fps"]) == (7700, 7360, 25, 40.0)
    assert out["length"] == "3:04" and out["sparse_ranges"] == [[0, 4000], [5000, 2701]]
    assert out["compression"] == "zstd"


async def test_fseq_info_binary_media_header_is_unknown_media(fake_fpp):
    meta = json.load(open(fake_fpp.replies_dir / "GET__api_sequence_Carol of the Bells.fseq_meta.json"))
    meta["variableHeaders"]["mf"] = "<binary data of length 12>"
    fake_fpp.set_reply("GET", "/api/sequence/Carol of the Bells.fseq/meta", meta)
    out = json.loads(await read.fpp_fseq_info("Carol of the Bells.fseq", host=fake_fpp.address))
    assert out["media_file"] is None and out["media_header"] is None and "binary" in out["note"]


async def test_read_tools_send_the_ui_password(fake_fpp, monkeypatch):
    fake_fpp.password = "secret-pw-123"
    monkeypatch.setenv("FPP_PASSWORD", "secret-pw-123")
    monkeypatch.setenv("FPP_HOST", fake_fpp.address)
    out = json.loads(await read.fpp_schedule_get(host=fake_fpp.address))
    assert out["count"] > 0


async def test_fseq_info_without_a_media_header_and_verbose(fake_fpp):
    fake_fpp.set_reply("GET", "/api/sequence/Plain.fseq/meta", {"Name": "Plain.fseq", "Version": "2.0", "StepTime": 50,
                                                                  "NumFrames": 100, "MaxChannel": 10, "ChannelCount": 10})
    out = json.loads(await read.fpp_fseq_info("Plain.fseq", host=fake_fpp.address))
    assert out["media_file"] is None and out["sparse_ranges"] == []
    raw = json.loads(await read.fpp_fseq_info("Carol of the Bells.fseq", host=fake_fpp.address, verbose=True))
    assert raw["variableHeaders"]["mf"].endswith("Carol of the Bells.mp3")


async def test_fseq_info_unreadable_file_is_one_sentence(fake_fpp):
    # GetSequenceMetaData() answers with -1 fields when fsequtils prints nothing.
    fake_fpp.set_reply("GET", "/api/sequence/Bad.fseq/meta", {"Name": "Bad.fseq", "Version": "?.?", "ID": "",
                                                               "StepTime": -1, "NumFrames": -1, "MaxChannel": -1, "ChannelCount": -1})
    with pytest.raises(ToolError, match="could not read 'Bad.fseq'"):
        await read.fpp_fseq_info("Bad.fseq", host=fake_fpp.address)


# -- schedule

async def test_schedule_get_is_in_priority_order(fake_fpp):
    out = under_2kb(await read.fpp_schedule_get(host=fake_fpp.address))
    assert [r[1] for r in out["entries"]] == ["Grand Finale", "Upbeat Christmas"]
    assert out["entries"][0][0] == 1
    assert out["entries"][1][3:] == ["Every day", "16:43:00-23:00:00", "2026-12-01..2026-12-31", "repeat", "graceful loop"]
    assert json.loads(await read.fpp_schedule_get(host=fake_fpp.address, verbose=True))[0]["playlist"] == "Grand Finale"


def test_schedule_day_mask_text():
    assert read._day_text(0x10000 | 0x02000 | 0x00200) == "M/F"
    assert read._day_text(5) == "Fri"


async def test_schedule_preview_shows_the_dated_entry_only_on_its_dates(fake_fpp):
    out = under_2kb(await read.fpp_schedule_preview(7, host=fake_fpp.address))
    plan = {d.split()[0]: plays for d, plays in out["plan"]}
    assert len(plan) == 7 and list(plan)[0] == "2026-12-11"
    dated = {d for d, plays in plan.items() if any("Grand Finale" in p for p in plays)}
    assert dated == {"2026-12-12", "2026-12-13"}
    # the daily 4:43 PM entry runs every day, and gives way to the dated one above it
    assert plan["2026-12-11"] == ["16:43-23:00 Upbeat Christmas"]
    assert plan["2026-12-12"] == ["16:43-18:00 Upbeat Christmas", "18:00-21:00 Grand Finale", "21:00-23:00 Upbeat Christmas"]
    assert plan["2026-12-14"] == ["16:43-23:00 Upbeat Christmas"]
    start = next(q for m, q in fake_fpp.requests if "schedule/range" in q)
    assert "start=" in start and "end=" in start


async def test_schedule_preview_keeps_a_lower_entry_flagged_overridden_for_the_time_left_after_the_higher_one(fake_fpp):
    raw = json.load(open(fake_fpp.replies_dir / "GET__api_fppd_schedule_range.json"))
    for item in raw["schedule"]["items"]:
        if item["playlist"] == "Upbeat Christmas":
            item["overridden"] = True
    fake_fpp.set_reply("GET", "/api/fppd/schedule/range", raw)
    out = json.loads(await read.fpp_schedule_preview(7, host=fake_fpp.address))
    plan = {d.split()[0]: plays for d, plays in out["plan"]}
    assert plan["2026-12-12"] == ["16:43-18:00 Upbeat Christmas", "18:00-21:00 Grand Finale", "21:00-23:00 Upbeat Christmas"]


async def test_schedule_preview_skips_disabled_items(fake_fpp):
    raw = json.load(open(fake_fpp.replies_dir / "GET__api_fppd_schedule_range.json"))
    for item in raw["schedule"]["items"]:
        if item["playlist"] == "Grand Finale":
            item["enabled"] = 0
    fake_fpp.set_reply("GET", "/api/fppd/schedule/range", raw)
    out = json.loads(await read.fpp_schedule_preview(7, host=fake_fpp.address))
    assert all(plays == ["16:43-23:00 Upbeat Christmas"] for _, plays in out["plan"])


async def test_schedule_preview_verbose_and_error(fake_fpp):
    raw = json.loads(await read.fpp_schedule_preview(7, host=fake_fpp.address, verbose=True))
    assert raw["schedule"]["rangeEnd"] > raw["schedule"]["rangeStart"]
    fake_fpp.set_reply("GET", "/api/fppd/schedule/range", {"Status": "ERROR", "Message": "range may not exceed 420 days"})
    with pytest.raises(ToolError, match="range may not exceed"):
        await read.fpp_schedule_preview(7, host=fake_fpp.address)


async def test_schedule_preview_size_cap(fake_fpp):
    out = under_2kb(await read.fpp_schedule_preview(31, host=fake_fpp.address))
    assert len(out["plan"]) <= 31


# -- logs

async def test_logs_newest_lines_and_levels(fake_fpp):
    out = under_2kb(await read.fpp_logs(2, host=fake_fpp.address))
    assert out["count"] == 2 and out["lines"][-1].endswith("Low disk space on media partition")
    assert out["levels"] == {"Channel": "warn", "Command": "warn", "Control": "warn", "HTTP": "warn",
                             "Schedule": "debug", "Sync": "warn"}
    assert ("GET", "/api/file/Logs/fppd.log?tail=2") in fake_fpp.requests


async def test_logs_grep_is_case_insensitive(fake_fpp):
    out = json.loads(await read.fpp_logs(10, "PLAYLIST", host=fake_fpp.address))
    assert [ln[24:] for ln in out["lines"]] == [
        "fppd(1234) [Schedule] Scheduler.cpp:812: Starting playlist Upbeat Christmas",
        "fppd(1234) [Player] Playlist.cpp:301: Playlist starting: Upbeat Christmas",
    ]


async def test_logs_size_cap_keeps_the_newest_lines(fake_fpp):
    text = "\n".join(f"2026-12-11 15:00:{i % 60:02d}.000 fppd(1) [HTTP] x.cpp:1: line {i} " + "y" * 100 for i in range(500))
    fake_fpp.set_reply("GET", "/api/file/Logs/fppd.log", text)
    out = under_2kb(await read.fpp_logs(500, host=fake_fpp.address))
    assert "line 499" in out["lines"][-1] and out["omitted"] > 0
    raw = await read.fpp_logs(500, host=fake_fpp.address, verbose=True)
    assert raw == text


async def test_logs_without_level_info_still_answers(fake_fpp):
    fake_fpp.set_reply("GET", "/api/fppd/log", {"Status": "OK", "log": {}})
    out = json.loads(await read.fpp_logs(1, host=fake_fpp.address))
    assert "levels" not in out


# -- health

async def test_health_lists_what_needs_attention(fake_fpp):
    out = under_2kb(await read.fpp_health(host=fake_fpp.address))
    assert out["ok"] is False and out["fppd"] == "running" and out["state"] == "playing"
    assert out["temps"] == [{"label": "CPU Temp", "c": 48.2}]
    assert out["disk"] == {"media": {"free_gb": 2.0, "used_pct": 94}, "root": {"free_gb": 9.0, "used_pct": 44}}
    assert "Low disk space on media partition" in out["problems"] and "media disk is 94% full" in out["problems"]
    assert out["drift_s"] == 0 and out["cpu_pct"] == 12.5


async def test_health_reports_clock_drift_heat_and_a_stopped_fppd(fake_fpp, monkeypatch):
    monkeypatch.setattr(common, "mac_now", lambda: PLAYER_NOW.replace(minute=20).astimezone())
    st = json.load(open(fake_fpp.replies_dir / "GET__api_system_status.json"))
    st.update(fppd="Not Running", sensors=[{"label": "CPU Temp", "postfix": "F", "value": 190.0, "valueType": "Temperature"}],
              rebootFlag=1)
    fake_fpp.set_reply("GET", "/api/system/status", st)
    fake_fpp.set_reply("GET", "/api/fppd/warnings", [])
    out = json.loads(await read.fpp_health(host=fake_fpp.address))
    text = "; ".join(out["problems"])
    assert "fppd is Not Running" in text and "CPU Temp is 88 C" in text
    assert "600 s ahead of the Mac's" in text and "reboot is pending" in text
    assert out["temps"][0]["c"] == 87.8


async def test_health_verbose_is_the_raw_replies(fake_fpp):
    raw = json.loads(await read.fpp_health(host=fake_fpp.address, verbose=True))
    assert raw["system_status"]["advancedView"]["Utilization"]["Disk"]["Media"]["Total"] == 32000000000
    assert raw["warnings"] == ["Low disk space on media partition"]


# -- shared behaviour

async def test_a_player_with_a_ui_password_gives_one_sentence_with_the_next_step(fake_fpp):
    fake_fpp.refuse = {"/api/schedule": 401, "/api/playlists/validate": 401}
    with pytest.raises(ToolError, match="has a UI password"):
        await read.fpp_schedule_get(host=fake_fpp.address)
    with pytest.raises(ToolError, match="has a UI password"):
        await read.fpp_playlists(host=fake_fpp.address)


async def test_tools_over_mcp_give_compact_replies(fake_fpp):
    from mcp import ClientSession, StdioServerParameters
    import sys
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "fpp_mcp"],
                                   env={"FPP_HOST": fake_fpp.address, "FPP_TIMEOUT": "5", "FPP_MCP_KEYCHAIN": "off",
                                        "PYTHONPATH": os.environ.get("PYTHONPATH", "")})
    calls = {"fpp_files": {"dir": "Sequences"}, "fpp_playlists": {}, "fpp_playlist_get": {"name": "Upbeat Christmas"},
             "fpp_playlist_validate": {}, "fpp_fseq_info": {"name": "Carol of the Bells.fseq"}, "fpp_schedule_get": {},
             "fpp_schedule_preview": {"days": 7}, "fpp_logs": {"lines": 5}, "fpp_health": {}}
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            listed = {t.name: t for t in (await session.list_tools()).tools}
            for name, args in calls.items():
                assert listed[name].annotations.read_only_hint is True
                result = await session.call_tool(name, args)
                assert not result.is_error, (name, result.content)
                assert len(result.content[0].text.encode()) < 2048, name

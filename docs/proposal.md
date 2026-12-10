# FPP MCP server: proposal and build brief

Written 2026-12-10 for the agent that will build it. Everything marked VERIFIED was observed on Kyle's player that day. Everything marked TO CONFIRM is from memory of the FPP source and must be checked against the code before it is relied on.

## Why this is needed

Claude runs the show's sequencing from a cloud session that reaches Kyle's Mac through a bridge. The Mac can reach the show player (Falcon Player, FPP) on the LAN; Claude's own shells cannot. Today the only FPP tools are five inside the xLights MCP server: `fpp_status`, `fpp_list_playlists`, `fpp_start_playlist`, `fpp_stop`, `fpp_upload_sequence`. Everything else has to go through a browser pane that allows one page load per approval and blocks `fetch` from page scripts.

What that cost in two days of real work:

- **Creating a playlist was impossible.** FPP only accepts a playlist as a JSON POST. A browser form cannot send that content type. An attempt with a `text/plain` form created two empty playlists that then could not be deleted from the session. Kyle had to run a shell script by hand.
- **Reading one playlist took four tool calls** (request access, load, request access, read), and the same again for each file list.
- **Stale-file mistakes.** Claude told Kyle that 21 sequences on FPP were rendered on an old channel layout. They were not: he had re-rendered and uploaded them himself. Claude had no cheap way to compare what is on FPP with what is on disk, so it inferred, and was wrong.
- **Layout mismatch went unseen.** The xLights layout changed (null pixels added, floods moved). Whether FPP's outputs had the new layout could only be read from one field buried in a 4 KB status reply.
- **Uploading 28 files took 28 tool calls.**
- **`fpp_status` returns about 4 KB** of network interfaces and stream slots when the question is usually "what is playing and what plays next".

## Goal

One MCP server, running on the Mac, that gives an agent complete, safe and compact control of an FPP player through FPP's REST API, so that no FPP task needs a browser, a hand-run script or a guess.

Non-goals: sequencing or rendering (xLights does that), controlling the HinksPix controller directly, a web UI.

## The environment it must work in

| Item | Value |
|---|---|
| Player | FPP 10.4 on a Raspberry Pi 5, `192.168.2.5`, player mode, MultiSync on (VERIFIED) |
| Controller | HinksPix PRO V3 at `192.168.2.133`, DDP, 7,701 channels, driven by FPP (VERIFIED from `xlights_networks.xml`) |
| Mac | Runs xLights 2026.21 and the xLights MCP server; show folder `/Users/kyle/Dropbox/xLights 3D` |
| Sequences on disk | `Sequences/Music/<Artist> - <Title>.fseq` (27), `Sequences/Light Shows/<Name>.fseq` (26, no audio) |
| Audio on FPP | Named by title only, e.g. `Carol of the Bells.mp3`; one exception: `Huntrx How its done.mp3` (VERIFIED) |
| Client | Claude desktop app on the Mac; the server is reached from cloud sessions through its device bridge, so tools appear as `mcp__remote-devices__fpp__*` |

Transport: stdio. Configuration by environment variable or a small config file: `FPP_HOST` (default: the controller with Vendor "FPP" in `xlights_networks.xml`, else `fpp.local`), `FPP_SHOW_DIR`, `FPP_TIMEOUT`. Support more than one player by an optional `host` argument on every tool.

## What is known about the FPP API

| Call | Status | Notes |
|---|---|---|
| `GET /api/fppd/status` | VERIFIED (via the existing tool) | Fields used: `status_name`, `mode_name`, `current_playlist`, `current_sequence`, `seconds_played`, `seconds_remaining`, `next_playlist`, `scheduler`, `volume`, `testMode`, `uptimeTotalSeconds` (fppd uptime), `version`, `scheduler.nextPlaylist.playlistName`. Not in fppd status (checked against FPP 10.4 source): `advancedView`; the channel range comes from `GET /api/system/info` (`channelRanges`). `testMode` is present only while a test runs |
| `GET /api/playlists` | VERIFIED | Returns an array of names |
| `GET /api/playlist/:name` | VERIFIED | Format below; `playlistInfo` is filled in by FPP |
| `POST /api/playlist/:name` | VERIFIED in part | Creates the file. Body must be JSON sent with `Content-Type: application/json`; a `text/plain` body produced an empty playlist |
| `DELETE /api/playlist/:name` | TO CONFIRM | |
| `GET /api/files/sequences`, `GET /api/files/music` | VERIFIED | `files[]` with `name`, `sizeBytes`, `mtime` (text, player local time), and `playtimeSeconds` for music |
| Upload a file | TO CONFIRM | The existing `fpp_upload_sequence` works; read how it does it |
| `GET /api/schedule`, `POST /api/schedule`, reload | TO CONFIRM | |
| `GET /api/command`, `POST /api/command` | TO CONFIRM | FPP's command list (start playlist, volume, test mode and so on) |
| Test mode get and set | TO CONFIRM | Status shows `testMode` with `mode`, `channelSet`, `cycleMS` |
| Channel outputs, settings, logs, backups, restart, reboot | TO CONFIRM | |
| `/apihelp.php`, `/api/endpoints.json` | VERIFIED absent on 10.4 | Take the endpoint list from the FPP source (`www/api/index.php` and `www/api/controllers/`) on GitHub, branch v10.4 |

Playlist format as stored on this player (VERIFIED, version 4):

```json
{
  "name": "Upbeat Christmas", "version": 4, "repeat": 0, "loopCount": 0, "desc": "", "random": 0,
  "globalPauseBetweenSequencesMS": 0, "empty": false,
  "leadIn": [], "leadOut": [],
  "mainPlaylist": [
    {"type": "both", "enabled": 1, "playOnce": 0,
     "sequenceName": "Lindsey Stirling - Carol of the Bells.fseq", "mediaName": "Carol of the Bells.mp3",
     "videoOut": "--Default--", "streamSlot": 1, "extraMediaName": "", "extraMediaOut": "--Default--",
     "extraMediaSlot": 2, "displayMode": "argsOnly", "timecode": "Default", "duration": 166.138776}
  ],
  "playlistInfo": {"mainPlaylist_items": 9, "mainPlaylist_duration": 1756.94, "total_items": 9, "total_duration": 1756.94}
}
```

A sequence with no audio is `{"type": "sequence", "enabled": 1, "playOnce": 0, "sequenceName": "Arcade.fseq", "timecode": "Default", "duration": 300}` (TO CONFIRM against a playlist saved from the FPP page).

## Tools

Names are suggestions. Every tool returns compact JSON; nothing returns more than about 2 KB unless asked with `verbose: true`.

### Read

| Tool | Returns |
|---|---|
| `fpp_status` | One screen: version, mode, idle or playing, playlist and item with elapsed and remaining time, next scheduled playlist and time, volume, test mode on or off, channel range, uptime, warnings. `verbose` gives the raw reply |
| `fpp_files(dir, pattern?)` | Name, size, modified time (as ISO, converted from the player's clock) for sequences, music, videos, images, scripts, logs |
| `fpp_compare(local_dir, dir)` | For each local file: same, differs (size or newer on disk), missing on FPP; and files on FPP that are not on disk. This is the answer to "is FPP up to date" and must not need a second call |
| `fpp_fseq_info(name or local path)` | Header of an `.fseq`: channel count, frames, step, length, the media file it names, sparse ranges. Used to check a render against the layout |
| `fpp_playlists` | Names with item counts and running times |
| `fpp_playlist_get(name)` | Sections as short rows: sequence, media, length; plus repeat, random and totals |
| `fpp_playlist_validate(name?)` | Every item's sequence and media exist on FPP, lengths agree, no disabled or empty items |
| `fpp_schedule_get` | Entries in priority order with dates, days, start and end, repeat, stop type, enabled |
| `fpp_schedule_preview(days)` | What will actually play, hour by hour, for the next N days after priorities are applied |
| `fpp_outputs` | Configured outputs and channel ranges, and a comparison with `xlights_networks.xml`: same channel count or not |
| `fpp_logs(lines, grep?)` | Tail of the fppd log |
| `fpp_health` | Warnings FPP reports, disk space, temperature, time drift against the Mac |

### Write

| Tool | Does |
|---|---|
| `fpp_upload(paths or glob, only_changed=true)` | Uploads many files in one call, skips files that already match, puts audio in music and sequences in sequences, reports per file |
| `fpp_file_delete(dir, name)` | Deletes one file |
| `fpp_playlist_save(name, main, lead_in?, lead_out?, repeat?, random?, desc?)` | Takes plain lists of sequence names. The server looks up each item's media and length on FPP (media from the `.fseq` header, never by guessing from the name), builds the full JSON, posts it, reads it back and returns the stored result. Refuses if any file is missing |
| `fpp_playlist_delete(name)` | Deletes a playlist |
| `fpp_schedule_set(entries)` / `fpp_schedule_entry_add` / `_remove` | Edits the schedule and reloads it; returns the new preview |
| `fpp_play(playlist or sequence, repeat?, start_item?)` | Starts a playlist or one sequence |
| `fpp_stop(mode)` | Graceful, after loop, or now |
| `fpp_next`, `fpp_prev`, `fpp_pause`, `fpp_resume` | Transport |
| `fpp_volume(level?)` | Reads or sets volume |
| `fpp_test_mode(on, pattern?, channels?, colour?)` | The display test: RGB cycle, chase, solid colour, a channel range or a named model |
| `fpp_command(name, args)` | Any FPP command, for whatever the tools above do not cover |
| `fpp_backup` | Downloads the player's configuration backup to the show folder and returns the path |
| `fpp_restart_fppd`, `fpp_reboot` | Restarts |

## Safety rules

FPP drives a real house, often with people watching. The server must make the safe thing the default.

1. Mark every tool with MCP annotations: read tools `readOnlyHint`, the rest `destructiveHint` where they change what plays or delete something.
2. Every write tool takes `dry_run` and, with it, returns exactly what it would send and change.
3. Before the first change to a playlist or the schedule in a session, save a copy of the current one under `FPP backups/<date>/` in the show folder and say where.
4. A write that would interrupt a show (start, stop now, test mode, restart, reboot, overwriting the sequence that is playing) is refused while a playlist is playing unless `force: true` is passed. The refusal names what is playing and until when.
5. Every write reads the result back from FPP and returns what is stored, not what was sent.
6. Never invent a file name. If a media file cannot be resolved, stop and list the candidates.
7. Errors say what failed, the HTTP status, and the next step. No stack traces.

## Build notes

- Language: Python 3.11 or later with the official MCP SDK (FastMCP), `httpx` for HTTP. One package, `fpp-mcp`, installable with `uv` or `pipx`. No other services.
- Read the FPP source for branch v10.4 before writing any endpoint. Do not trust this document's TO CONFIRM rows.
- Detect the FPP version at start and refuse politely below 8.
- Reading an `.fseq` header on FPP: fetch only the first kilobytes with a range request, or use FPP's own metadata call if there is one (TO CONFIRM).
- Times: FPP reports local times as text. Return ISO 8601 with the player's offset and include the Mac's clock so drift is visible.
- Tests: a mock FPP built from recorded replies (the VERIFIED shapes above are a start), unit tests for the playlist builder and the compare logic, and an opt-in live test that only reads.
- Deliver: source, tests, a README with the Claude desktop configuration block, and a one-page tool reference.

## Acceptance tests

Each is one or two tool calls from an agent, on Kyle's player.

1. "What is playing and what is next?" answered from one `fpp_status` reply under 1 KB.
2. "Is FPP up to date with `Sequences/Music`?" answered by one `fpp_compare` call that lists The Kill as differing after it is re-rendered on disk.
3. Upload all changed files in `Sequences/Light Shows` in one call; a second call uploads nothing.
4. Create a 13-song playlist from 13 sequence names in one call; the reply shows 13 items, each with its media file and length, and a total near 40 minutes. `Huntrx How its done.mp3` is resolved correctly for "HUNTRX - How Its Done".
5. Delete the two empty playlists left on 2026-12-10 if they are still empty.
6. `fpp_schedule_preview(7)` shows Upbeat Christmas at 4:43 PM daily; adding a dated entry above it changes the preview for those dates only; `dry_run` changes nothing.
7. With a playlist playing, `fpp_test_mode(on)` is refused with the name of what is playing; with `force` it runs.
8. `fpp_outputs` reports 7,701 channels and "matches xLights".
9. Pull the network cable from the Pi: every tool fails within the timeout with one clear sentence.

## Open questions for Kyle

These do not block a first version; the defaults in brackets are what the builder should assume.

1. Should the five `fpp_*` tools in the xLights server be removed once this exists? [Leave them; this server uses the same names where they overlap so either works.]
2. May the agent change the schedule without asking each time? [No: schedule writes always need `dry_run` shown to Kyle first, enforced by the agent's rules, not the server.]
3. Is there a second player or a remote to support? [No, one player, but keep the `host` argument.]
4. Should it also talk to the HinksPix (status, test)? [Not in version one.]

"""fpp_outputs against the fake FPP and a copy of Kyle's xlights_networks.xml.

The output file is FPP's co-universes configuration, read with
GET /api/channel/output/{file} (openapi: GetChannelOutput); universe `type` 4 is
DDP (www/co-universes.php).
"""

import json
import shutil
from pathlib import Path

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from fpp_mcp.tools import local

FIXTURES = Path(__file__).parent / "fixtures"


def ddp(count, start=1):
    return {"channelOutputs": [{"type": "universes", "enabled": 1, "timeout": 1000, "universes": [
        {"active": 1, "address": "192.168.2.133", "description": "Megatree", "id": 1, "startChannel": start,
         "channelCount": count, "type": 4, "priority": 0, "universeCount": 1}]}]}


@pytest.fixture
def show(tmp_path, monkeypatch):
    shutil.copy(FIXTURES / "xlights_networks.xml", tmp_path / "xlights_networks.xml")
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    return tmp_path


async def test_7701_channel_ddp_output_matches_xlights(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/co-universes", ddp(7701))
    text = await local.fpp_outputs(host=fake_fpp.address)
    assert len(text.encode()) < 2048
    out = json.loads(text)
    assert out["fpp_channels"] == 7701 and out["xlights_channels"] == 7701 and out["matches"] is True
    assert out["outputs"] == [["DDP raw", "192.168.2.133", 1, 7701]] and "difference" not in out
    assert out["xlights_controllers"] == [["Megatree Controller", "192.168.2.133", "DDP", 7701]]


async def test_mismatch_says_by_how_much(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/co-universes", ddp(7000))
    out = json.loads(await local.fpp_outputs(host=fake_fpp.address))
    assert out["matches"] is False and out["difference"] == -701 and out["fpp_channels"] == 7000


async def test_inactive_outputs_are_ignored_and_ranges_summed(fake_fpp, show):
    doc = ddp(5000)
    doc["channelOutputs"][0]["universes"].append(
        {"active": 1, "address": "192.168.2.133", "startChannel": 5001, "channelCount": 2701, "type": 4})
    doc["channelOutputs"][0]["universes"].append(
        {"active": 0, "address": "x", "startChannel": 9000, "channelCount": 512, "type": 0})
    fake_fpp.set_reply("GET", "/api/channel/output/co-universes", doc)
    out = json.loads(await local.fpp_outputs(host=fake_fpp.address))
    assert out["fpp_channels"] == 7701 and out["fpp_last_channel"] == 7701 and out["matches"] is True


async def test_falls_back_to_universe_outputs_on_404(fake_fpp, show):
    fake_fpp.set_reply("GET", "/api/channel/output/universeOutputs", ddp(7701))
    assert json.loads(await local.fpp_outputs(host=fake_fpp.address))["matches"] is True


async def test_no_output_file_is_one_sentence(fake_fpp, show):
    with pytest.raises(ToolError, match="no channel output file"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_missing_xlights_networks(fake_fpp, tmp_path, monkeypatch):
    monkeypatch.setenv("FPP_SHOW_DIR", str(tmp_path))
    fake_fpp.set_reply("GET", "/api/channel/output/co-universes", ddp(7701))
    with pytest.raises(ToolError, match="no xlights_networks.xml"):
        await local.fpp_outputs(host=fake_fpp.address)


async def test_outputs_with_ui_password(fake_fpp, show, monkeypatch):
    fake_fpp.password = "secret-pw-123"
    monkeypatch.setenv("FPP_PASSWORD", "secret-pw-123")
    monkeypatch.setenv("FPP_HOST", fake_fpp.address)
    fake_fpp.set_reply("GET", "/api/channel/output/co-universes", ddp(7701))
    assert json.loads(await local.fpp_outputs(host=fake_fpp.address))["matches"] is True

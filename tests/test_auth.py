import json
import logging
import sys

import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from fpp_mcp import auth
from fpp_mcp.client import FppClient, FppError

SECRET = "s3cret-Pa55 w0rd!"


def _one_sentence(msg: str) -> bool:
    return "\n" not in msg and msg.endswith(".") and "Traceback" not in msg


async def _status(host: str, **env: str):
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "fpp_mcp"],
        env={"FPP_HOST": host, "FPP_TIMEOUT": "3", **env},
    )
    async with stdio_client(params) as (r, w):
        async with ClientSession(r, w) as session:
            await session.initialize()
            return await session.call_tool("fpp_status", {})


async def test_no_password_on_auth_on_player(fake_fpp):
    fake_fpp.password = SECRET
    result = await _status(fake_fpp.address)
    text = result.content[0].text
    assert result.is_error and _one_sentence(text)
    assert fake_fpp.address in text and f"fpp-mcp set-password {fake_fpp.address}" in text


async def test_wrong_password_is_refused(fake_fpp):
    fake_fpp.password = SECRET
    result = await _status(fake_fpp.address, FPP_PASSWORD="not-it-123")
    text = result.content[0].text
    assert result.is_error and _one_sentence(text) and "refused the FPP password" in text
    assert "not-it-123" not in text and SECRET not in text


@pytest.mark.parametrize("user", [None, "fpp"])
async def test_right_password_works(fake_fpp, user):
    fake_fpp.password = SECRET
    env = {"FPP_PASSWORD": SECRET, **({"FPP_USER": user} if user else {})}
    result = await _status(fake_fpp.address, **env)
    assert not result.is_error
    assert json.loads(result.content[0].text)["state"] == "playing"
    assert SECRET not in result.content[0].text


async def test_password_set_on_auth_off_player_still_works(fake_fpp):
    result = await _status(fake_fpp.address, FPP_PASSWORD=SECRET)
    assert not result.is_error


async def test_password_in_no_log_record_or_error(fake_fpp, caplog):
    caplog.set_level(logging.DEBUG)
    fake_fpp.password = SECRET
    for known in (SECRET, "wrong-pw-987"):
        client = FppClient(fake_fpp.address, timeout=2, auth=("admin", known))
        try:
            await client.get_json("/api/fppd/status")
        except FppError as err:
            for text in (str(err), repr(err)):
                assert known not in text
    assert caplog.records
    blob = "\n".join(r.getMessage() + repr(r.args) for r in caplog.records)
    assert SECRET not in blob and "wrong-pw-987" not in blob


def test_credentials_from_env_and_keychain(monkeypatch):
    monkeypatch.setattr(auth, "keychain_get", lambda host: "from-keychain" if host == "h" else None)
    monkeypatch.setattr(auth.sys, "platform", "darwin")
    assert auth.credentials_for("h", {}) == ("admin", "from-keychain")
    assert auth.credentials_for("other", {}) is None
    assert auth.credentials_for("h", {"FPP_PASSWORD": "e", "FPP_USER": "fpp"}) == ("fpp", "e")


def test_set_password_keeps_password_out_of_argv(monkeypatch):
    calls = []

    def fake_run(argv, **kw):
        calls.append((argv, kw.get("input")))

        class R:
            returncode, stderr, stdout = 0, "", ""

        return R()

    monkeypatch.setattr(auth.subprocess, "run", fake_run)
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt: SECRET)
    auth.set_password("192.168.2.5")
    argv, stdin = calls[0]
    assert not any(SECRET in a or SECRET.encode().hex() in a for a in argv)
    assert SECRET.encode().hex() in stdin


def test_set_password_refuses_unstorable_password(monkeypatch):
    monkeypatch.setattr(auth.getpass, "getpass", lambda prompt: "wörd")
    with pytest.raises(auth.KeychainError):
        auth.set_password("192.168.2.5")

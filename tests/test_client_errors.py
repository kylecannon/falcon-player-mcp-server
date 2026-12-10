import socket
import time

import pytest

from fpp_mcp.client import FppClient, FppError


def _one_sentence(msg: str) -> bool:
    return "\n" not in msg and msg.endswith(".") and msg.count(". ") == 0 and "Traceback" not in msg


async def test_timeout_is_one_sentence_within_timeout(fake_fpp):
    fake_fpp.hang_seconds = 5
    client = FppClient(fake_fpp.address, timeout=0.5)
    start = time.monotonic()
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/fppd/status")
    assert time.monotonic() - start < 2
    msg = str(exc.value)
    assert _one_sentence(msg) and "did not answer" in msg and "FPP_TIMEOUT" in msg


async def test_unreachable_host_is_one_sentence():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    client = FppClient(f"127.0.0.1:{port}", timeout=1)
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/fppd/status")
    msg = str(exc.value)
    assert _one_sentence(msg) and "Could not reach FPP" in msg


async def test_http_error_names_status_and_next_step(fake_fpp):
    client = FppClient(fake_fpp.address, timeout=2)
    with pytest.raises(FppError) as exc:
        await client.get_json("/api/nothing/here")
    msg = str(exc.value)
    assert "HTTP 404" in msg and _one_sentence(msg)

"""Async HTTP client for FPP's REST API.

Generic verbs only, so tools are added without editing this file. Every
failure becomes an FppError whose message is one sentence: what failed, the
HTTP status when there is one, and the next step.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

MIN_MAJOR_VERSION = 8


class FppError(Exception):
    """A failure to show the user as one sentence."""


class FppClient:
    def __init__(self, host: str, timeout: float = 10.0, auth: tuple[str, str] | None = None):
        self.host = host
        self.timeout = timeout
        self.auth = auth
        self.base_url = host if "://" in host else f"http://{host}"
        self._version_checked = False

    async def _request(
        self, method: str, path: str, *, check_version: bool = True, **kwargs: Any
    ) -> httpx.Response:
        if check_version and not self._version_checked:
            await self._check_version()
        url = self.base_url + path
        try:
            async with asyncio.timeout(self.timeout):
                async with httpx.AsyncClient(timeout=self.timeout, auth=self.auth) as http:
                    resp = await http.request(method, url, **kwargs)
        except (TimeoutError, httpx.TimeoutException):
            raise FppError(
                f"FPP at {self.host} did not answer {method} {path} within {self.timeout:g} s; "
                "check the player is powered and on the network, or raise FPP_TIMEOUT."
            ) from None
        except httpx.TransportError:
            raise FppError(
                f"Could not reach FPP at {self.host} for {method} {path}; "
                "check the address (FPP_HOST) and that the player is on the network."
            ) from None
        if resp.status_code >= 400:
            raise FppError(self._status_message(method, path, resp.status_code))
        return resp

    def _status_message(self, method: str, path: str, status: int) -> str:
        if status in (401, 403):
            return (
                f"FPP at {self.host} refused {method} {path} (HTTP {status}); "
                "the player's UI password is on, so set the FPP password for this server."
            )
        if status == 404:
            return (
                f"FPP at {self.host} has no {path} (HTTP 404); "
                "check the name or path, or that the player runs FPP 8 or later."
            )
        return (
            f"FPP at {self.host} answered {method} {path} with HTTP {status}; "
            "check the player's log and try again."
        )

    @staticmethod
    def _json(resp: httpx.Response, method: str, path: str, host: str) -> Any:
        try:
            return resp.json()
        except ValueError:
            raise FppError(
                f"FPP at {host} answered {method} {path} with something that is not JSON "
                f"(HTTP {resp.status_code}); check the path and the player's version."
            ) from None

    async def _check_version(self) -> None:
        """Refuse politely below FPP 8. Tries /api/fppd/version, then /api/system/info."""
        info: Any = None
        for path in ("/api/fppd/version", "/api/system/info"):
            try:
                resp = await self._request("GET", path, check_version=False)
            except FppError as err:
                if "HTTP 404" in str(err):
                    continue
                raise
            info = self._json(resp, "GET", path, self.host)
            break
        if not isinstance(info, dict):
            raise FppError(
                f"FPP at {self.host} did not report a version (HTTP 404); "
                "check this is a Falcon Player running FPP 8 or later."
            )
        major = info.get("majorVersion")
        if major is None:
            text = str(info.get("version") or info.get("Version") or "")
            try:
                major = int(text.split(".")[0].lstrip("vV"))
            except ValueError:
                major = None
        if major is not None and int(major) < MIN_MAJOR_VERSION:
            raise FppError(
                f"FPP at {self.host} is version {major}, and this server needs FPP "
                f"{MIN_MAJOR_VERSION} or later; upgrade the player first."
            )
        self._version_checked = True

    async def get_json(self, path: str, **kwargs: Any) -> Any:
        resp = await self._request("GET", path, **kwargs)
        return self._json(resp, "GET", path, self.host)

    async def post_json(self, path: str, body: Any = None, **kwargs: Any) -> Any:
        resp = await self._request("POST", path, json=body, **kwargs)
        return self._json(resp, "POST", path, self.host) if resp.content else None

    async def post_bytes(
        self, path: str, data: bytes, content_type: str = "application/octet-stream", **kwargs: Any
    ) -> Any:
        headers = {"Content-Type": content_type, **kwargs.pop("headers", {})}
        resp = await self._request("POST", path, content=data, headers=headers, **kwargs)
        try:
            return resp.json()
        except ValueError:
            return resp.text

    async def delete(self, path: str, **kwargs: Any) -> Any:
        resp = await self._request("DELETE", path, **kwargs)
        try:
            return resp.json()
        except ValueError:
            return resp.text

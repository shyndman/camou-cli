"""Proxy URL parsing/re-encoding and locale normalization for Browser launches."""

from __future__ import annotations

from typing import TypedDict
from urllib.parse import quote, unquote, urlparse


class _ProxyBase(TypedDict):
    server: str


class ProxySettings(_ProxyBase, total=False):
    """Playwright/Camoufox proxy kwarg. ``server`` always present; credentials
    only when the proxy URL carried them."""

    username: str
    password: str


def parse_proxy_settings(proxy_url: str) -> ProxySettings:
    """Parse an ``http://`` or ``https://`` proxy URL into Playwright proxy kwargs."""
    parsed = urlparse(proxy_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(
            f"Unsupported proxy scheme: {parsed.scheme}. "
            + "Only http:// and https:// proxies are supported."
        )
    if not parsed.hostname:
        raise ValueError(
            f"Invalid proxy URL: {proxy_url}. Expected format: {parsed.scheme}://host:port"
        )

    host_port = parsed.hostname
    if parsed.port:
        host_port += f":{parsed.port}"

    proxy: ProxySettings = {"server": f"{parsed.scheme}://{host_port}"}
    username = unquote(parsed.username) if parsed.username is not None else None
    password = unquote(parsed.password) if parsed.password is not None else ""
    if username is not None:
        proxy["username"] = username
        proxy["password"] = password

    return proxy


def format_proxy_url_with_auth(proxy_url: str) -> str:
    """Rebuild a proxy URL as ``scheme://user:pass@host:port`` for GeoIP lookup."""
    settings = parse_proxy_settings(proxy_url)
    parsed = urlparse(settings["server"])
    if "username" in settings:
        user = quote(settings["username"], safe="")
        password = quote(settings.get("password", ""), safe="")
        return f"{parsed.scheme}://{user}:{password}@{parsed.netloc}"
    return settings["server"]


def parse_locale_kwarg(locale: str | None) -> str | list[str] | None:
    """Normalize a comma-separated locale string for ``AsyncCamoufox(locale=...)``."""
    if not locale:
        return None
    parts = [part.strip() for part in locale.split(",") if part.strip()]
    if not parts:
        return None
    return parts if len(parts) > 1 else parts[0]

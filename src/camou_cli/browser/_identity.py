"""Persistent Browser identity: freeze fingerprint/OS into a persistent dir.

When a Browser launches with ``--persistent <dir>``, a ``camou-cli.json``
file is written on first launch capturing the generated fingerprint, OS,
locale, and derived timezone/geolocation. Subsequent launches reload it so the
Browser reports the same device identity to every site.

Fingerprint/OS/canvas+font seeds are frozen for the lifetime of the identity.
User-controllable fields (locale; proxy-derived timezone/geolocation) are
updated to match the command line whenever explicitly passed.
"""

from __future__ import annotations

import datetime
import logging
import random
import sys
from pathlib import Path
from typing import ClassVar, Protocol

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ._launch_config import DEFAULT_ENGINE, Engine, parse_locale_kwarg
from ._proxy import format_proxy_url_with_auth

logger = logging.getLogger(__name__)

IDENTITY_FILENAME = "camou-cli.json"
IDENTITY_VERSION = 1


class Geo(BaseModel):
    """Proxy-derived geolocation. Feeds ``Config`` via ``_merge_geo``."""

    timezone: str
    latitude: float
    longitude: float
    accuracy: float | None = None


class Config(BaseModel):
    """Camoufox ``config`` kwarg, also persisted inside the identity file.

    Field names are Python-legal; the colon-bearing wire keys are aliases.
    ``populate_by_name=True`` lets us construct with either; ``extra="allow"``
    preserves any Camoufox config keys we don't model. Serialize for Camoufox /
    disk with ``model_dump(by_alias=True, exclude_none=True)``.
    """

    model_config: ClassVar[ConfigDict] = ConfigDict(
        populate_by_name=True, extra="allow"
    )

    # Frozen rendering-noise seeds generated once per persistent profile so the
    # Browser's canvas and font-metrics fingerprint stays stable across launches.
    canvas_aa_offset: int | None = Field(
        default=None,
        validation_alias="canvas:aaOffset",
        serialization_alias="canvas:aaOffset",
    )
    canvas_aa_cap_offset: bool | None = Field(
        default=None,
        validation_alias="canvas:aaCapOffset",
        serialization_alias="canvas:aaCapOffset",
    )
    fonts_spacing_seed: int | None = Field(
        default=None,
        validation_alias="fonts:spacing_seed",
        serialization_alias="fonts:spacing_seed",
    )

    # GeoIP-derived location fields updated whenever --proxy with GeoIP resolves
    # a new exit location, keeping timezone and geolocation aligned with the IP.
    timezone: str | None = None
    geolocation_latitude: float | None = Field(
        default=None,
        validation_alias="geolocation:latitude",
        serialization_alias="geolocation:latitude",
    )
    geolocation_longitude: float | None = Field(
        default=None,
        validation_alias="geolocation:longitude",
        serialization_alias="geolocation:longitude",
    )
    geolocation_accuracy: float | None = Field(
        default=None,
        validation_alias="geolocation:accuracy",
        serialization_alias="geolocation:accuracy",
    )


class Identity(BaseModel):
    """Frozen device identity for a ``--persistent`` directory."""

    version: int = IDENTITY_VERSION
    engine: Engine = DEFAULT_ENGINE
    created_at: str
    os: str
    locale: str | None = None
    # fpgen fingerprint dict from camoucore.<engine>.fingerprints.
    # Opaque to us — persisted as JSON and passed straight back to the Engine.
    fingerprint: dict[str, JsonValue]
    config: Config = Field(default_factory=Config)


class IdentityProvider(Protocol):
    """Injectable seam for fingerprint generation and proxy GeoIP lookup."""

    def generate_fingerprint(
        self, *, os_name: str, engine: Engine = DEFAULT_ENGINE
    ) -> dict[str, JsonValue]: ...

    def geolocate_proxy(self, proxy_url: str) -> Geo | None: ...


class CamoufoxIdentityProvider:
    """Production ``IdentityProvider`` backed by CamouBrowser fpgen and GeoIP."""

    def generate_fingerprint(
        self, *, os_name: str, engine: Engine = DEFAULT_ENGINE
    ) -> dict[str, JsonValue]:
        if engine is Engine.CAMOUWOLF:
            from camoucore.camouwolf.fingerprints import generate_fingerprint
        else:
            from camoucore.camoucat.fingerprints import generate_fingerprint

        return generate_fingerprint(os=os_name)

    def geolocate_proxy(self, proxy_url: str) -> Geo | None:
        """Return the proxy's public-IP geolocation, or None if lookup fails."""
        try:
            from camoucore.geolocation import get_geolocation
            from camoucore.ip import public_ip
        except Exception:
            logger.warning(
                "GeoIP dependencies unavailable; skipping proxy geolocation",
                exc_info=True,
            )
            return None

        try:
            ip = public_ip(format_proxy_url_with_auth(proxy_url))
            geo = get_geolocation(ip)
            logger.info(
                "Resolved proxy geolocation timezone=%s lat=%s lon=%s",
                geo.timezone,
                geo.latitude,
                geo.longitude,
            )
            return Geo(
                timezone=geo.timezone,
                latitude=geo.latitude,
                longitude=geo.longitude,
                accuracy=geo.accuracy if geo.accuracy else None,
            )
        except Exception:
            logger.warning("Proxy geolocation lookup failed", exc_info=True)
            return None


DEFAULT_IDENTITY_PROVIDER: IdentityProvider = CamoufoxIdentityProvider()


def load_or_create(
    persistent_dir: str,
    locale: str | None,
    proxy: str | None,
    geoip: bool,
    *,
    engine: Engine = DEFAULT_ENGINE,
    provider: IdentityProvider = DEFAULT_IDENTITY_PROVIDER,
) -> Identity:
    """Return the identity for this persistent directory.

    On first launch, generates and writes a fresh fingerprint, random
    canvas/font seeds, optional proxy-derived GeoIP, and locale. On subsequent
    launches, reloads ``<persistent_dir>/camou-cli.json`` and applies any
    explicit CLI overrides (``--locale``; ``--proxy`` + geoip).
    """
    path = Path(persistent_dir) / IDENTITY_FILENAME

    if path.exists():
        logger.info("Loading existing persistent identity from %s", path)
        identity = Identity.model_validate_json(path.read_text())
        if identity.engine != engine:
            raise ValueError(
                f"Persistent profile at '{persistent_dir}' belongs to engine "
                + f"'{identity.engine}', not '{engine}'."
            )

        if _apply_cli_overrides(identity, locale, proxy, geoip, provider=provider):
            logger.info("Persisting CLI overrides to identity at %s", path)
            _write(path, identity)

        return identity

    os_ = _host_os()
    logger.info(
        "Generating new persistent identity for engine=%s os=%s at %s",
        engine,
        os_,
        path,
    )
    fp = provider.generate_fingerprint(os_name=os_, engine=engine)

    config = Config(
        canvas_aa_offset=random.randint(-50, 50),
        canvas_aa_cap_offset=bool(random.randint(0, 1)),
        fonts_spacing_seed=random.randint(0, 2**32 - 1),
    )

    if proxy and geoip:
        _ = _merge_geo(config, provider.geolocate_proxy(proxy))

    identity = Identity(
        engine=engine,
        created_at=datetime.datetime.now(datetime.UTC).isoformat(),
        os=os_,
        locale=locale,
        fingerprint=fp,
        config=config,
    )

    path.parent.mkdir(parents=True, exist_ok=True)
    _write(path, identity)
    logger.info("Saved new persistent identity to %s", path)
    return identity


def to_launch_kwargs(identity: Identity) -> dict[str, object]:
    """Translate identity into kwargs for ``AsyncCamoufox(**kwargs)``.

    Returns fingerprint/os/config (always) and locale (when set). Does NOT
    set persistent_context/user_data_dir — the caller handles those.
    """
    kwargs: dict[str, object] = {
        "fingerprint": identity.fingerprint,
        "os": identity.os,
        "config": identity.config.model_dump(by_alias=True, exclude_none=True),
    }

    parsed_locale = parse_locale_kwarg(identity.locale)
    if parsed_locale is not None:
        kwargs["locale"] = parsed_locale

    return kwargs


def _host_os() -> str:
    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return "linux"


def _write(path: Path, identity: Identity) -> None:
    _ = path.write_text(
        identity.model_dump_json(by_alias=True, exclude_none=True, indent=2)
    )


def _apply_cli_overrides(
    identity: Identity,
    locale: str | None,
    proxy: str | None,
    geoip: bool,
    *,
    provider: IdentityProvider,
) -> bool:
    """Mutate identity with CLI-passed values. Return True if anything changed."""
    changed = False

    if locale is not None and identity.locale != locale:
        logger.info("Updating identity locale from %r to %r", identity.locale, locale)
        identity.locale = locale
        changed = True

    if proxy and geoip and _merge_geo(identity.config, provider.geolocate_proxy(proxy)):
        changed = True

    return changed


def _merge_geo(config: Config, derived: Geo | None) -> bool:
    """Merge proxy-derived geo into config. Return True if anything changed."""
    if not derived:
        return False

    changed = False

    if derived.timezone and config.timezone != derived.timezone:
        config.timezone = derived.timezone
        changed = True

    if config.geolocation_latitude != derived.latitude:
        config.geolocation_latitude = derived.latitude
        changed = True

    if config.geolocation_longitude != derived.longitude:
        config.geolocation_longitude = derived.longitude
        changed = True

    if derived.accuracy is not None and config.geolocation_accuracy != derived.accuracy:
        config.geolocation_accuracy = derived.accuracy
        changed = True

    return changed

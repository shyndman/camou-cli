"""Tests for persistent Browser identity lifecycle, GeoIP merging, and proxy URLs."""

from pathlib import Path
from urllib.parse import quote, urlparse

import pytest

from camou_cli.browser import (
    BrowserLaunchConfig,
    BrowserRuntime,
    Engine,
    Geo,
)
from camou_cli.browser._identity import (
    IDENTITY_FILENAME,
    load_or_create,
    to_launch_kwargs,
)
from camou_cli.browser._proxy import format_proxy_url_with_auth

from .fake_browser import FakeBrowserLauncher, FakeIdentityProvider


class TestFormatProxyUrlWithAuth:
    def test_no_auth_returns_server_unchanged(self) -> None:
        assert format_proxy_url_with_auth("http://host:8080") == "http://host:8080"

    @pytest.mark.parametrize(
        ("username", "password"),
        [
            ("user", "p@ss"),
            ("user", "pa/ss"),
            ("u@s:er", "p:w@x/y"),
        ],
    )
    def test_special_chars_round_trip(self, username: str, password: str) -> None:
        proxy_url = (
            f"http://{quote(username, safe='')}:"
            + f"{quote(password, safe='')}@127.0.0.1:8080"
        )
        rebuilt = format_proxy_url_with_auth(proxy_url)
        parsed = urlparse(rebuilt)
        assert parsed.hostname == "127.0.0.1"
        assert parsed.port == 8080
        assert parsed.username == quote(username, safe="")
        assert parsed.password == quote(password, safe="")


class TestPersistentIdentityLifecycle:
    def test_creates_freezes_and_reloads_identity(self, tmp_path: Path) -> None:
        profile_dir = tmp_path / "profile-a"
        provider = FakeIdentityProvider(
            fingerprint={"navigator": {"userAgent": "FakeFox/1.0"}},
            geo_by_proxy={
                "http://proxy.test:8080": Geo(
                    timezone="America/Toronto",
                    latitude=43.65,
                    longitude=-79.38,
                    accuracy=50.0,
                )
            },
        )

        created = load_or_create(
            str(profile_dir),
            locale="en-CA, fr-CA",
            proxy="http://proxy.test:8080",
            geoip=True,
            provider=provider,
        )
        assert (profile_dir / IDENTITY_FILENAME).exists()
        assert len(provider.generated_for_os) == 1
        assert created.locale == "en-CA, fr-CA"
        assert created.config.timezone == "America/Toronto"
        assert created.config.geolocation_latitude == 43.65

        # Subsequent load reuses frozen fingerprint/seeds without regenerating.
        reloaded = load_or_create(
            str(profile_dir),
            locale=None,
            proxy=None,
            geoip=False,
            provider=provider,
        )
        assert len(provider.generated_for_os) == 1
        assert reloaded.fingerprint == created.fingerprint
        assert reloaded.config.canvas_aa_offset == created.config.canvas_aa_offset
        assert reloaded.config.fonts_spacing_seed == created.config.fonts_spacing_seed
        assert reloaded.locale == "en-CA, fr-CA"

        kwargs = to_launch_kwargs(reloaded)
        assert kwargs["locale"] == ["en-CA", "fr-CA"]
        assert kwargs["fingerprint"] == created.fingerprint
        assert kwargs["os"] == created.os

    def test_cli_overrides_update_locale_and_proxy_geo_on_reload(
        self, tmp_path: Path
    ) -> None:
        profile_dir = tmp_path / "profile-b"
        provider = FakeIdentityProvider(
            geo_by_proxy={
                "http://eu.proxy:8080": Geo(
                    timezone="Europe/Paris",
                    latitude=48.85,
                    longitude=2.35,
                    accuracy=25.0,
                ),
            }
        )

        first = load_or_create(
            str(profile_dir),
            locale="en-US",
            proxy=None,
            geoip=False,
            provider=provider,
        )
        assert first.config.timezone is None

        updated = load_or_create(
            str(profile_dir),
            locale="fr-FR",
            proxy="http://eu.proxy:8080",
            geoip=True,
            provider=provider,
        )
        assert updated.locale == "fr-FR"
        assert updated.config.timezone == "Europe/Paris"
        assert updated.config.geolocation_longitude == 2.35

        # Reloading with no overrides confirms changes were persisted to disk.
        persisted = load_or_create(
            str(profile_dir),
            locale=None,
            proxy=None,
            geoip=False,
            provider=provider,
        )
        assert persisted.locale == "fr-FR"
        assert persisted.config.timezone == "Europe/Paris"
        assert to_launch_kwargs(persisted)["locale"] == "fr-FR"

    def test_geoip_disabled_or_unavailable_still_creates_identity(
        self, tmp_path: Path
    ) -> None:
        profile_dir = tmp_path / "profile-c"
        provider = FakeIdentityProvider(geo_by_proxy={})

        # geoip=False skips geolocation lookup entirely.
        ident = load_or_create(
            str(profile_dir),
            locale=None,
            proxy="http://proxy.test:8080",
            geoip=False,
            provider=provider,
        )
        assert provider.geolocated_proxies == []
        assert ident.config.timezone is None

        # geoip=True tolerates a None lookup result without failing.
        ident2 = load_or_create(
            str(profile_dir),
            locale=None,
            proxy="http://proxy.test:8080",
            geoip=True,
            provider=provider,
        )
        assert provider.geolocated_proxies == ["http://proxy.test:8080"]
        assert ident2.config.timezone is None

    async def test_browser_runtime_threads_identity_provider_into_launch_kwargs(
        self, tmp_path: Path
    ) -> None:
        profile_dir = tmp_path / "persistent"
        launcher = FakeBrowserLauncher()
        provider = FakeIdentityProvider(
            fingerprint={"navigator": {"platform": "Linux"}}
        )
        runtime = BrowserRuntime(
            browser_id="persist",
            browser_launcher=launcher,
            identity_provider=provider,
        )

        _ = await runtime.open_initial_or_new_tab(
            BrowserLaunchConfig(persistent=str(profile_dir), locale="de-DE")
        )
        assert len(launcher.launches) == 1
        kwargs = launcher.launches[0].launch_kwargs
        assert kwargs["persistent_context"] is True
        assert kwargs["user_data_dir"] == str(profile_dir)
        assert kwargs["locale"] == "de-DE"
        assert kwargs["fingerprint"] == {"navigator": {"platform": "Linux"}}
        assert (profile_dir / IDENTITY_FILENAME).exists()
        await runtime.close()

    def test_load_or_create_rejects_engine_mismatch(self, tmp_path: Path) -> None:
        profile_dir = tmp_path / "profile-engine"
        provider = FakeIdentityProvider()

        ident = load_or_create(
            str(profile_dir),
            locale=None,
            proxy=None,
            geoip=False,
            engine=Engine.CAMOUCAT,
            provider=provider,
        )
        assert ident.engine is Engine.CAMOUCAT
        assert provider.generated_for_engine == [Engine.CAMOUCAT]

        with pytest.raises(ValueError, match="belongs to engine 'camoucat'"):
            _ = load_or_create(
                str(profile_dir),
                locale=None,
                proxy=None,
                geoip=False,
                engine=Engine.CAMOUWOLF,
                provider=provider,
            )

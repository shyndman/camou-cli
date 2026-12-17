"""Browser runtime, launch configuration, persistent identity, and proxy helpers."""

from ._identity import (
    DEFAULT_IDENTITY_PROVIDER,
    IDENTITY_FILENAME,
    Config,
    Geo,
    Identity,
    IdentityProvider,
    load_or_create,
    to_launch_kwargs,
)
from ._launch_config import (
    FLAG_CLONE_FROM,
    FLAG_HEADED,
    FLAG_LOCALE,
    FLAG_NO_GEOIP,
    FLAG_PERSISTENT,
    FLAG_PROXY,
    BrowserLaunchConfig,
    LaunchConfigConflictError,
)
from ._proxy import (
    ProxySettings,
    format_proxy_url_with_auth,
    parse_proxy_settings,
)
from ._runtime import (
    DEFAULT_BROWSER_LAUNCHER,
    PROFILE_LOCK_FILES,
    BrowserLauncher,
    BrowserLaunchRequest,
    BrowserLaunchResult,
    BrowserRuntime,
    CamoufoxLauncher,
    LaunchedBrowser,
)

__all__ = [
    "BrowserLaunchConfig",
    "BrowserLaunchRequest",
    "BrowserLaunchResult",
    "BrowserLauncher",
    "BrowserRuntime",
    "CamoufoxLauncher",
    "Config",
    "DEFAULT_BROWSER_LAUNCHER",
    "DEFAULT_IDENTITY_PROVIDER",
    "FLAG_CLONE_FROM",
    "FLAG_HEADED",
    "FLAG_LOCALE",
    "FLAG_NO_GEOIP",
    "FLAG_PERSISTENT",
    "FLAG_PROXY",
    "Geo",
    "IDENTITY_FILENAME",
    "Identity",
    "IdentityProvider",
    "LaunchConfigConflictError",
    "LaunchedBrowser",
    "PROFILE_LOCK_FILES",
    "ProxySettings",
    "format_proxy_url_with_auth",
    "load_or_create",
    "parse_proxy_settings",
    "to_launch_kwargs",
]

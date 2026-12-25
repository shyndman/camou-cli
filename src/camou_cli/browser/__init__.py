"""Browser runtime, launch configuration, and external launcher/identity seams."""

from ._identity import Geo, IdentityProvider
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
from ._runtime import (
    DEFAULT_BROWSER_LAUNCHER,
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
    "DEFAULT_BROWSER_LAUNCHER",
    "FLAG_CLONE_FROM",
    "FLAG_HEADED",
    "FLAG_LOCALE",
    "FLAG_NO_GEOIP",
    "FLAG_PERSISTENT",
    "FLAG_PROXY",
    "Geo",
    "IdentityProvider",
    "LaunchConfigConflictError",
    "LaunchedBrowser",
]

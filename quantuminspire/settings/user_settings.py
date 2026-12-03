from pathlib import Path
from typing import Any, Dict
from urllib.parse import urlparse

import requests
from pydantic import field_validator
from pydantic_settings import SettingsConfigDict
from qi2_shared.settings import ApiSettings, Url

from quantuminspire.settings.base_settings import BaseConfigSettings


class UserSettings(BaseConfigSettings, ApiSettings):
    """The user-level settings, stored in ~/.quantuminspire/config.json.

    The fields and their behaviour come from qi2_shared's ApiSettings, which is the single definition of this file.
    """

    # BaseConfigSettings forbids unknown fields; keep them as ApiSettings does, so they survive a rewrite of the file
    model_config = SettingsConfigDict(extra="allow")

    @field_validator("default_host", mode="before")
    @classmethod
    def validate_host(cls, value: str) -> Url:
        return cls._resolve_protocol(value)

    @staticmethod
    def _resolve_protocol(url: str) -> Url:
        """Add 'https://' protocol to the URL if not already present.

        Args:
            url: The URL to resolve.

        Returns:
            The URL prefixed with 'https://' if the host is reachable via HTTPS,
            otherwise prefixed with 'http://'.
        """
        parsed = urlparse(url)

        if parsed.scheme and parsed.netloc:
            return url

        # specific case to sidestep poinless probing of localhost with requests
        hostname = urlparse(f"//{url}").hostname
        if hostname in ["localhost", "127.0.0.1", "::1"]:
            return f"http://{url}"

        try:
            _ = requests.head(f"https://{url}", timeout=3, allow_redirects=True)
            return f"https://{url}"
        except requests.RequestException:
            pass

        return f"http://{url}"

    @classmethod
    def base_dir(cls) -> Path:
        return Path.home()

    @classmethod
    def default_factory(cls) -> Dict[str, Any]:
        return {"auths": {}}

    @classmethod
    def system_managed_fields(cls) -> set[str]:
        return {"auths"}

from pathlib import Path
from typing import Any, Dict

from pydantic_settings import SettingsConfigDict
from qi2_shared.settings import ApiSettings

from quantuminspire.settings.base_settings import BaseConfigSettings


class UserSettings(BaseConfigSettings, ApiSettings):
    """The user-level settings, stored in ~/.quantuminspire/config.json.

    The fields and their behaviour come from qi2_shared's ApiSettings, which is the single definition of this file.
    """

    # BaseConfigSettings forbids unknown fields; keep them as ApiSettings does, so they survive a rewrite of the file
    model_config = SettingsConfigDict(extra="allow")

    @classmethod
    def base_dir(cls) -> Path:
        return Path.home()

    @classmethod
    def default_factory(cls) -> Dict[str, Any]:
        return {"auths": {}}

    @classmethod
    def system_managed_fields(cls) -> set[str]:
        return {"auths"}

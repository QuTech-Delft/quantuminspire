from pathlib import Path
from typing import Any, Dict

from qi2_shared.settings import API_SETTINGS_DIR, API_SETTINGS_FILENAME

from quantuminspire.settings.base_settings import BaseConfigSettings, ensure_config_file_exists
from quantuminspire.settings.models import Project


class ProjectSettings(BaseConfigSettings):
    project: Project = Project()

    @classmethod
    def find_project_root(cls, start: Path | None = None, end: Path | None = None) -> Path:
        """Search upward from start until the project marker is found."""
        start = start or Path.cwd()
        end = end or Path.home()
        current = start.resolve()
        end_resolved = end.resolve()

        while True:
            marker = current.joinpath(API_SETTINGS_DIR, API_SETTINGS_FILENAME)
            if marker.exists():
                if current == end_resolved:
                    raise FileNotFoundError("Project root not found")
                return current

            if current.parent == current:  # Reached filesystem root
                break

            current = current.parent

        raise FileNotFoundError("Project root not found")

    @classmethod
    def base_dir(cls) -> Path:
        return cls.find_project_root()

    @classmethod
    def default_factory(cls) -> Dict[str, Any]:
        return {}

    @classmethod
    def initialize(cls, path: Path) -> None:
        ensure_config_file_exists(
            file_path=cls.json_file(path=path),
            file_encoding=cls.model_config.get("env_file_encoding"),
            default_factory=cls.default_factory,
        )

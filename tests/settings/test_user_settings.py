import json
import stat
import sys
from os import PathLike
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
from pydantic import ValidationError
from pytest_mock import MockerFixture
from qi2_shared.settings import API_SETTINGS_DIR_MODE, API_SETTINGS_FILE_MODE, DEFAULT_HOST, AuthSettings

from quantuminspire.settings.user_settings import UserSettings
from tests.conftest import TestBaseDirMixin

DEV_HOST = "http://localhost:8000"

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file permissions")


class DummyUserSettings(TestBaseDirMixin, UserSettings):
    """Test implementation of UserSettings using a temporary directory."""


@pytest.fixture
def user_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> DummyUserSettings:
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)
    return DummyUserSettings(auths={})


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def test_default_factory() -> None:
    assert UserSettings.default_factory() == {"auths": {}}


def test_base_dir() -> None:
    assert isinstance(UserSettings.base_dir(), PathLike)


def test_system_managed_fields() -> None:
    assert UserSettings.system_managed_fields() == {"auths"}


def test_default_host(user_settings: DummyUserSettings) -> None:
    assert user_settings.default_host == DEFAULT_HOST


def test_active_auth_settings_uses_default_host(user_settings: DummyUserSettings) -> None:
    # Arrange
    auth_settings = AuthSettings(team_member_id=1)
    user_settings.auths[DEFAULT_HOST] = auth_settings

    # Act & Assert
    assert user_settings.get_host() == DEFAULT_HOST
    assert user_settings.active_auth_settings is auth_settings


def test_dev_host_overrides_get_host_and_active_auth_settings(
    user_settings: DummyUserSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    dev_auth_settings = AuthSettings(team_member_id=2)
    user_settings.auths[DEFAULT_HOST] = AuthSettings(team_member_id=1)
    user_settings.auths[DEV_HOST] = dev_auth_settings

    # Act
    monkeypatch.setenv("QI2_DEV_HOST", DEV_HOST)

    # Assert
    assert user_settings.get_host() == DEV_HOST
    assert user_settings.active_auth_settings is dev_auth_settings


def test_active_auth_settings_raises_for_unknown_host(
    user_settings: DummyUserSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    user_settings.auths[DEFAULT_HOST] = AuthSettings()
    monkeypatch.setenv("QI2_DEV_HOST", DEV_HOST)

    # Act & Assert
    with pytest.raises(ValueError, match=DEV_HOST):
        _ = user_settings.active_auth_settings


def test_prefixed_env_var_overrides_default_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)
    monkeypatch.setenv("QI2_DEFAULT_HOST", DEV_HOST)

    # Act
    settings = DummyUserSettings()

    # Assert
    assert settings.default_host == DEV_HOST


def test_unprefixed_env_var_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)
    monkeypatch.setenv("DEFAULT_HOST", DEV_HOST)

    # Act
    settings = DummyUserSettings()

    # Assert
    assert settings.default_host == DEFAULT_HOST


@posix_only
def test_save_creates_private_file_and_folder(user_settings: DummyUserSettings) -> None:
    # Arrange
    config_file = user_settings.json_file()
    config_file.unlink()
    config_file.parent.rmdir()

    # Act
    user_settings.save()

    # Assert
    assert _mode(config_file) == API_SETTINGS_FILE_MODE
    assert _mode(config_file.parent) == API_SETTINGS_DIR_MODE


@posix_only
def test_save_tightens_existing_world_readable_file(user_settings: DummyUserSettings) -> None:
    # Arrange
    config_file = user_settings.json_file()
    config_file.chmod(0o644)

    # Act
    user_settings.save()

    # Assert
    assert _mode(config_file) == API_SETTINGS_FILE_MODE


@posix_only
def test_save_tightens_existing_world_readable_folder(user_settings: DummyUserSettings) -> None:
    # Arrange
    config_folder = user_settings.json_file().parent
    config_folder.chmod(0o755)

    # Act
    user_settings.save()

    # Assert
    assert _mode(config_folder) == API_SETTINGS_DIR_MODE


@posix_only
def test_config_file_is_created_private(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)

    # Act
    _ = DummyUserSettings()

    # Assert
    assert _mode(DummyUserSettings.json_file()) == API_SETTINGS_FILE_MODE
    assert _mode(DummyUserSettings.json_file().parent) == API_SETTINGS_DIR_MODE


def test_unknown_fields_survive_set_value(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)
    config_file = DummyUserSettings.json_file()
    config_file.parent.mkdir(parents=True)
    tokens = {"access_token": "a", "expires_in": 1, "refresh_token": "r", "future_token_field": 3}
    config_file.write_text(
        json.dumps(
            {
                "future_field": 1,
                "auths": {DEFAULT_HOST: {"future_auth_field": 2, "tokens": tokens}},
            }
        )
    )
    settings = DummyUserSettings()

    # Act
    settings.set_value("default_host", DEV_HOST)

    # Assert
    saved = json.loads(config_file.read_text())
    assert saved["default_host"] == DEV_HOST
    assert saved["future_field"] == 1
    assert saved["auths"][DEFAULT_HOST]["future_auth_field"] == 2
    assert saved["auths"][DEFAULT_HOST]["tokens"]["future_token_field"] == 3


def test_flatten_fields_lists_only_user_configurable_fields(user_settings: DummyUserSettings) -> None:
    assert UserSettings.flatten_fields(user_settings) == ["default_host"]


@pytest.mark.parametrize(
    "url",
    [
        "https://api.quantum-inspire.com",
        "http://example.com",
        "http://localhost:8000",
        "https://example.com:8443/path",
    ],
)
def test_resolve_protocol_url_with_scheme(url: str) -> None:
    assert UserSettings._resolve_protocol(url) == url


def test_resolve_protocol_https_works(mocker: MockerFixture) -> None:
    test_url = "example.com"

    mock_head_response = MagicMock()
    mock_head_response.status_code = 200

    mocker.patch("requests.head", return_value=mock_head_response)
    result_url = UserSettings._resolve_protocol(test_url)

    assert result_url == f"https://{test_url}"


def test_resolve_protocol_requests_raises_exception(mocker: MockerFixture) -> None:
    test_url = "test_url.com"

    mocker.patch("requests.head", side_effect=requests.RequestException)
    result_url = UserSettings._resolve_protocol(test_url)

    assert result_url == f"http://{test_url}"


@pytest.mark.parametrize("url", ["localhost", "localhost:8000", "localhost:8000/path", "127.0.0.1"])
def test_resolve_protocol_with_localhost(url: str) -> None:
    assert UserSettings._resolve_protocol(url) == f"http://{url}"


def test_default_host_validator_resolves_scheme(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(DummyUserSettings, "_override_base_dir", tmp_path)

    mocker.patch(
        "quantuminspire.settings.user_settings.requests.head",
        return_value=MagicMock(),
    )

    settings = DummyUserSettings(default_host="example.com")

    assert str(settings.default_host) == "https://example.com"


def test_dev_host_without_scheme_is_rejected(user_settings: DummyUserSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    # Arrange
    monkeypatch.setenv("QI2_DEV_HOST", "localhost:8000")

    # Act & Assert
    with pytest.raises(ValidationError):
        user_settings.get_host()

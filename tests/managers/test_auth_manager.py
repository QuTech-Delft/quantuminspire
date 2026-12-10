import asyncio
import time
from pathlib import Path
from typing import Any, List
from unittest.mock import AsyncMock, MagicMock, patch

import jwt
import pytest
from compute_api_client import Member, Role
from compute_api_client.exceptions import ForbiddenException
from pytest import MonkeyPatch
from pytest_mock import MockerFixture

from quantuminspire.managers.auth_manager import AuthManager
from quantuminspire.settings.user_settings import AuthSettings, TokenInfo, UserSettings
from quantuminspire.utils.authentication import OauthDeviceSession
from tests.conftest import TestBaseDirMixin


class DummyUserSettings(TestBaseDirMixin, UserSettings):
    """Test implementation of UserSettings using a temporary directory."""

    pass


@pytest.fixture
def user_settings(tmp_path: Path) -> DummyUserSettings:
    DummyUserSettings._override_base_dir = tmp_path
    instance = DummyUserSettings()
    return instance


@pytest.fixture
def oauth_session(mocker: MockerFixture) -> MagicMock:
    session_instance = MagicMock(spec=OauthDeviceSession)
    mocker.patch("quantuminspire.managers.auth_manager.OauthDeviceSession", return_value=session_instance)
    return session_instance


@pytest.fixture
def auth_manager(user_settings: DummyUserSettings) -> AuthManager:
    instance = AuthManager(user_settings=user_settings)
    return instance


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: MonkeyPatch) -> None:
    # make sure a dev's shell doesn't leak into the tests
    monkeypatch.delenv("QI2_DEV_HOST", raising=False)
    monkeypatch.delenv("QI2_DEFAULT_HOST", raising=False)


def test_refresh_tokens(auth_manager: AuthManager, oauth_session: MagicMock, mocker: MockerFixture) -> None:
    # Arrange
    host = "http://example.com"
    mock_tokens = MagicMock()
    auth_manager._user_settings.auths[host] = MagicMock()
    oauth_session.refresh.return_value = mock_tokens
    store_tokens_mock = mocker.patch.object(auth_manager, "_store_tokens")

    # Act
    auth_manager.refresh_tokens(host)

    # Assert
    store_tokens_mock.assert_called_once_with(host, mock_tokens)


@pytest.mark.parametrize(
    "is_auth",
    [
        (True),
        (False),
    ],
)
def test_authentication(auth_manager: AuthManager, is_auth: bool) -> None:
    # Arrange
    host = "http://example.com"
    if is_auth:
        auth_manager._user_settings.auths[host] = MagicMock()

    # Act / Assert
    assert auth_manager._is_authenticated(host) == is_auth


@pytest.mark.parametrize(
    "is_auth, login_required",
    [
        (True, False),  # authenticated -> login NOT required
        (False, True),  # not authenticated -> login required
    ],
)
def test_login_required(auth_manager: AuthManager, mocker: MockerFixture, is_auth: bool, login_required: bool) -> None:
    """Test login_required returns correct boolean depending on auth and refresh status."""
    host = "https://example.com"

    mocker.patch.object(auth_manager, "_is_authenticated", return_value=is_auth)

    assert auth_manager.login_required(host) is login_required


def test_login(auth_manager: AuthManager, oauth_session: MagicMock, mocker: MockerFixture) -> None:
    host = "http://example.com"
    auth_manager._user_settings.auths[host] = MagicMock(team_member_id=2)
    fetch_auth = mocker.patch.object(auth_manager, "_fetch_auth_settings", return_value=AsyncMock())
    oauth_session.initialize_authorization.return_value = {
        "verification_uri_complete": "https://some_url.com",
        "user_code": "some-code",
    }
    mock_tokens = MagicMock()
    oauth_session.poll_for_tokens.return_value = mock_tokens
    store_tokens_mock = mocker.patch.object(auth_manager, "_store_tokens")
    _ = mocker.patch("quantuminspire.managers.auth_manager.webbrowser.open")
    mock_print = mocker.patch("builtins.print")

    # Act
    auth_manager.login(host)
    store_tokens_mock.assert_called_once_with(host, mock_tokens)
    # The login message (URL + user code) must reach the user before the
    # blocking token poll: without flush it can sit in a buffered stdout
    # while the user waits, looking like a hang.
    flushed_messages = [call.args[0] for call in mock_print.call_args_list if call.kwargs.get("flush") is True]
    assert any("some-code" in message for message in flushed_messages)
    fetch_auth.assert_awaited_once()


@pytest.fixture
def auth_config_api(mocker: MockerFixture) -> AsyncMock:
    auth_config = MagicMock()
    auth_config.client_id = "test_client_id"
    auth_config.audience = "test_audience"
    auth_config.well_known_endpoint = "https://test.endpoint/.well-known/config"

    api = AsyncMock()
    api.auth_config_auth_config_get = AsyncMock(return_value=auth_config)
    mocker.patch("quantuminspire.managers.auth_manager.ApiClient", return_value=MagicMock())
    mocker.patch("quantuminspire.managers.auth_manager.AuthConfigApi", return_value=api)
    return api


async def test_fetch_auth_settings(auth_manager: AuthManager, auth_config_api: AsyncMock) -> None:
    host = "http://example.com"

    await auth_manager._fetch_auth_settings(host)
    auth_settings = auth_manager._user_settings.auths[host]

    assert auth_settings.client_id == "test_client_id"
    assert auth_settings.audience == "test_audience"
    assert auth_settings.well_known_endpoint == "https://test.endpoint/.well-known/config"
    assert auth_settings.tokens is None
    assert auth_settings.team_member_id is None


async def test_fetch_auth_settings_keeps_other_fields(auth_manager: AuthManager, auth_config_api: AsyncMock) -> None:
    # Only the three fields the host provides are replaced; the rest of the stored entry is kept
    host = "http://example.com"
    tokens = TokenInfo(access_token="access", expires_in=300, refresh_token="refresh")
    auth_manager._user_settings.auths[host] = AuthSettings(
        client_id="old_client_id",
        audience="old_audience",
        well_known_endpoint="https://old.endpoint/.well-known/config",
        scope="custom scope",
        tokens=tokens,
        team_member_id=7,
    )

    await auth_manager._fetch_auth_settings(host)
    auth_settings = auth_manager._user_settings.auths[host]

    assert auth_settings.client_id == "test_client_id"
    assert auth_settings.audience == "test_audience"
    assert auth_settings.well_known_endpoint == "https://test.endpoint/.well-known/config"
    assert auth_settings.scope == "custom scope"
    assert auth_settings.tokens == tokens
    assert auth_settings.team_member_id == 7


async def test_fetch_auth_settings_leaves_other_hosts_alone(
    auth_manager: AuthManager, auth_config_api: AsyncMock
) -> None:
    other = AuthSettings(client_id="other_client_id", team_member_id=3)
    auth_manager._user_settings.auths["http://other.com"] = other

    await auth_manager._fetch_auth_settings("http://example.com")

    assert auth_manager._user_settings.auths["http://other.com"] == other


async def test_wait_until_token_becomes_valid(auth_manager: AuthManager) -> None:
    secret_key = "some_secret_key"

    current_time = int(time.time())
    valid_from_time = current_time + 1  # Token becomes valid in 1 second

    # Payload with 'iat' and 'exp' claims
    payload = {
        "sub": "user_id_123",
        "iat": valid_from_time,  # Issued at time (valid after 1 second)
        "exp": valid_from_time + 3600,  # Expires 1 hour from valid time
    }

    # Generate the token
    token = jwt.encode(payload, secret_key, algorithm="HS256")

    await asyncio.wait_for(auth_manager._wait_until_token_becomes_valid(token), 3)


@pytest.mark.parametrize(
    "expected_member_id, members_list, side_effect_user_input",
    [
        (1, [Member(id=1, team_id=4, user_id=6, role=Role.MEMBER, is_active=True)], []),
        (
            2,
            [
                Member(id=1, team_id=4, user_id=6, role=Role.MEMBER, is_active=True),
                Member(id=2, team_id=5, user_id=7, role=Role.MEMBER, is_active=True),
            ],
            [999, "Random", 2],
        ),
    ],
)
def test_get_member_id(
    auth_manager: AuthManager,
    mocker: MockerFixture,
    expected_member_id: int,
    members_list: List[Member],
    side_effect_user_input: List[Any],
) -> None:
    class PageMember:
        def __init__(self, items_list: list[Member]) -> None:
            self.items = items_list

    token = (
        "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCIsImtpZCI6Ik5UNkp2YTZvcHZVMTFlbjItdDlBRSJ9."
        "eyJpc3MiOiJodHRwczovL3F1YW50dW0taW5zcGlyZS1zdGFnaW5nLmV1LmF1dGgwLmNvbS8iLCJzdWIi"
        "OiJhdXRoMHw2NzE2MWRhZmEyMDEzZjFkY2VkNjdlODQiLCJhdWQiOlsiY29tcHV0ZS1qb2ItbWFuYWdl"
        "ciIsImh0dHBzOi8vcXVhbnR1bS1pbnNwaXJlLXN0YWdpbmcuZXUuYXV0aDAuY29tL3VzZXJpbmZvIl0s"
        "ImlhdCI6MTczNTA0MTEzMCwiZXhwIjoxNzM1MDQ0NzMwLCJzY29wZSI6Im9wZW5pZCBwcm9maWxlIGVt"
        "YWlsIG9mZmxpbmVfYWNjZXNzIiwiYXpwIjoiWXo3bmk5UFVBeVQ0M2VVQVNaZm1jMXlxSTY2UXhMVUo"
        "ifQ.iJyaZ_F9jhWCpkO85uht5wS9-o3jNnjNQXkO39Q0M5tgheoOCxhVfI3dCF86M2jE0np5lc8Mdxrhgo"
        "HEDad9sq5ZNnQMJUXC9tKE-P8gMvu9_EJuLz-Xa9Tg0E0TDlGGt_wl9_YO-dCl1Wi8okjtXJWn0e4p23w"
        "ZiUlE0SraRvfPmldPy_M0quevF0v55gSCegbybDMFM3KnOh7kXO1t1FqTaSkPRs-PCht3mnXLiFWWkWJD"
        "4OwT7fVUWUOHFXqWkHc8MCGD-cyDqa0jRqzbH_wb_uErwCMYGu-falfEdGoZX_yopgNpvrWke1VH-ieei"
        "KNADUnZ3rMx23kVQJstfQ"
    )

    members_api = MagicMock()
    members_api.read_members_members_get = AsyncMock(return_value=PageMember(members_list))
    mocker.patch("quantuminspire.managers.auth_manager.MembersApi", return_value=members_api)
    mock_input = mocker.patch("builtins.input", side_effect=side_effect_user_input)
    member_id = auth_manager._get_team_member_id(host="https://host", access_token=token)
    assert member_id == expected_member_id
    assert mock_input.call_count == len(side_effect_user_input)


@pytest.mark.parametrize(
    "has_tokens",
    [
        True,
        False,
    ],
)
def test_logout(
    auth_manager: AuthManager,
    oauth_session: MagicMock,
    mocker: MockerFixture,
    has_tokens: bool,
) -> None:
    """Test that logout revokes tokens when they exist and always clears them."""
    host = "https://example.com"
    mock_auth_settings = MagicMock()
    mock_auth_settings.tokens = MagicMock() if has_tokens else None
    auth_manager._user_settings.auths[host] = mock_auth_settings

    auth_manager.logout(host)

    if has_tokens:
        oauth_session.revoke.assert_called_once()
    else:
        oauth_session.revoke.assert_not_called()
    assert auth_manager._user_settings.auths[host].tokens is None


def test_store_tokens(auth_manager: AuthManager, mocker: MockerFixture) -> None:
    # Arrange
    _ = mocker.patch.object(auth_manager, "_get_team_member_id", return_value=1)
    host = "https://host"
    auth_manager._user_settings.auths[host] = MagicMock()
    # Act
    auth_manager._store_tokens(host, MagicMock())
    # Assert
    assert auth_manager._user_settings.auths[host].team_member_id == 1


def _make_token(iat: int) -> str:
    """Return an unsigned JWT with the given iat claim."""
    return jwt.encode({"iat": iat}, key="secret", algorithm="HS256")


def test_store_tokens_member_id_fails(auth_manager: AuthManager, mocker: MockerFixture) -> None:
    # Arrange
    host = "https://host"
    _ = mocker.patch.object(auth_manager, "_get_team_member_id", side_effect=ForbiddenException())
    auth_manager._user_settings.auths[host] = MagicMock()

    # Act & Assert
    with pytest.raises(PermissionError):
        auth_manager._store_tokens(host, MagicMock())


@pytest.mark.asyncio
async def test_wait_until_token_becomes_valid_does_not_sleep_when_token_is_already_valid() -> None:
    """When iat is in the past, asyncio.sleep should NOT be called."""
    past_iat = int(time.time()) - 10
    token = _make_token(past_iat)

    with patch("quantuminspire.managers.auth_manager.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        await AuthManager._wait_until_token_becomes_valid(token)

    mock_sleep.assert_not_called()


@pytest.mark.asyncio
async def test_wait_until_token_becomes_valid_sleeps_when_token_is_in_future() -> None:
    """When iat is in the future, asyncio.sleep should be called with the exact difference."""
    fake_now = 1_000_000  # a fixed "current time"
    future_iat = fake_now + 5  # token claims to have been issued 5 s from now
    token = _make_token(future_iat)

    with (
        patch("quantuminspire.managers.auth_manager.time.time", return_value=float(fake_now)),
        patch("quantuminspire.managers.auth_manager.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
    ):
        await AuthManager._wait_until_token_becomes_valid(token)

    mock_sleep.assert_called_once_with(5)

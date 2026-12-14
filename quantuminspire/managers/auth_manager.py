import asyncio
import time
import webbrowser
from typing import Optional, cast

import jwt
from compute_api_client import ApiClient, AuthConfigApi, Configuration, MembersApi
from compute_api_client.exceptions import ForbiddenException
from qi2_shared.settings import Url
from qi2_shared.utils import run_async

from quantuminspire.settings.user_settings import AuthSettings, TokenInfo, UserSettings
from quantuminspire.utils.authentication import OauthDeviceSession


class AuthManager:
    def __init__(self, user_settings: UserSettings) -> None:
        self._user_settings = user_settings

    def _is_authenticated(self, host: Url) -> bool:
        """Check whether the user is authenticated for the given host.

        Args:
            host: API host to check authentication for.

        Returns:
            True if authentication data exists for the host, False otherwise.
        """
        try:
            host_auth_settings = self._user_settings.auths[host]
            return host_auth_settings.tokens is not None
        except KeyError:
            return False

    def refresh_tokens(self, host: Url) -> None:
        """Refresh OAuth tokens for the given host and store the updated values.

        Args:
            host: API host for which to refresh authentication tokens.
        """
        auth_settings = self._user_settings.auths[host]
        oauth_session = OauthDeviceSession(auth_settings)
        tokens = oauth_session.refresh()
        self._store_tokens(host, tokens)

    def login_required(self, host: Url) -> bool:
        """Return True if a full login flow is required for the host."""
        return not self._is_authenticated(host)

    def logout(self, host: Url) -> None:
        """Revoke OAuth tokens on the authorization server and clear them locally.

        Sends a token revocation request to the authorization server to invalidate
        the stored refresh token, then removes the token information from local
        settings and persists the change to disk.

        Args:
            host: API host for which to revoke and clear the stored tokens.

        Raises:
            KeyError: If no auth settings exist for the given host.
            AuthorisationError: If token revocation on the server fails.
        """
        auth_settings = self._user_settings.auths[host]
        if auth_settings.tokens is not None:
            oauth_session = OauthDeviceSession(auth_settings)
            oauth_session.revoke()
        self._user_settings.auths[host].tokens = None
        self._user_settings.save()

    def login(self, host: Url, no_browser: bool = False) -> None:
        """Perform an interactive OAuth login for the given host.

        Fetches the authentication configuration from the host, starts the OAuth device flow, stores the obtained
        tokens, and sets the team member ID.

        The device flow does not need a browser on this machine: the user can open the printed link on any other device
        and approve the login there.

        Args:
            host: API host to authenticate against.
            no_browser: Whether to skip attempting to open the login page in a browser on this machine.
        """
        run_async(self._fetch_auth_settings(host))

        host_auth_settings = self._user_settings.auths[host]

        auth_session = OauthDeviceSession(host_auth_settings)

        login_info = auth_session.initialize_authorization()
        verification_uri = str(login_info["verification_uri"])
        # verification_uri_complete has the code filled in; it is optional in the device flow (RFC 8628)
        verification_uri_complete = login_info.get("verification_uri_complete")
        login_link = str(verification_uri_complete or verification_uri)

        # Print, and flush, before opening a browser: a text-based browser takes over the terminal until it is closed
        print(
            self._login_instructions(
                verification_uri=verification_uri,
                verification_uri_complete=verification_uri_complete,
                user_code=str(login_info["user_code"]),
                expires_in=login_info.get("expires_in"),
                no_browser=no_browser,
            ),
            flush=True,
        )
        if not no_browser:
            webbrowser.open(login_link, new=2)

        print("\nWaiting for you to log in... (press Ctrl+C to cancel)", flush=True)
        tokens = auth_session.poll_for_tokens()
        self._store_tokens(host, tokens)
        print(f"Login successful! Using member ID {host_auth_settings.team_member_id}", flush=True)

    @staticmethod
    def _login_instructions(
        verification_uri: str,
        verification_uri_complete: Optional[str],
        user_code: str,
        expires_in: Optional[int],
        no_browser: bool,
    ) -> str:
        """Build the message that tells the user how to approve the login.

        Args:
            verification_uri: The login page, where the user enters the code.
            verification_uri_complete: The login page with the code filled in, if the server provides one.
            user_code: The code the user enters on the login page.
            expires_in: Seconds until the code expires, if the server says.
            no_browser: Whether opening a browser on this machine is skipped.

        Returns:
            The message to print.
        """
        if no_browser:
            lines = ["To log in, use a browser on any device, for example your laptop or phone."]
        else:
            lines = [
                "Opening the login page in your browser.",
                "If it does not open, log in from a browser on any device, for example your laptop or phone.",
            ]

        lines += ["", "Open this page:", f"    {verification_uri}", "and enter the code:", f"    {user_code}"]
        if verification_uri_complete:
            lines += ["", "Or open this link, which fills in the code for you:", f"    {verification_uri_complete}"]
        if expires_in:
            minutes = max(1, round(int(expires_in) / 60))
            lines += ["", f"The code expires in {minutes} minute{'s' if minutes != 1 else ''}."]
        return "\n".join(lines) + "\n"

    async def _fetch_auth_settings(self, host: Url) -> None:
        """Fetch the auth settings for the host and update the stored ones with them.

        Only the fields the host provides are updated. The other settings of an existing entry, such as the scope and
        the team member ID, are kept.
        """

        async with ApiClient(Configuration(host=host)) as api_client:
            auth_config = await AuthConfigApi(api_client).auth_config_auth_config_get()

        server_fields = {
            "client_id": auth_config.client_id,
            "audience": auth_config.audience,
            "well_known_endpoint": auth_config.well_known_endpoint,
        }
        existing = self._user_settings.auths.get(host)
        if existing is None:
            self._user_settings.auths[host] = AuthSettings(**server_fields)
        else:
            self._user_settings.auths[host] = existing.model_copy(update=server_fields)

    def _store_tokens(self, host: Url, tokens: TokenInfo) -> None:
        """Store OAuth tokens for a given host.

        Args:
            host: The hostname of the API for which the tokens are intended.
            tokens: An object containing OAuth access and refresh tokens.
        """
        self._user_settings.auths[host].tokens = tokens

        try:
            member_id = self._get_team_member_id(host=host, access_token=tokens.access_token)
        except ForbiddenException:
            raise PermissionError("Could not retrieve team member ID. Please check your host URL.")
        self._user_settings.auths[host].team_member_id = member_id
        self._user_settings.save()

    @staticmethod
    async def _fetch_team_member_id(host: str, access_token: str) -> int:
        """Retrieve or prompt for the team member ID associated with the access token.

        Args:
            host: API host to query.
            access_token: OAuth access token used for authentication.

        Returns:
            The selected team member ID.
        """
        config = Configuration(host=host, access_token=access_token)
        async with ApiClient(config) as api_client:
            api_instance = MembersApi(api_client)
            members_page = await api_instance.read_members_members_get()
            members = members_page.items
            if len(members) == 1:
                member_id = cast(int, members[0].id)
                return member_id

            print("Choose a member ID from the list for project configuration.")
            json_string = "[" + ",".join(member.model_dump_json(indent=4) for member in members) + "]"
            print(json_string)

            member_ids = [member.id for member in members]

            while True:
                try:
                    member_id = int(input("Please enter one of the given ids: "))
                    if member_id not in member_ids:
                        raise ValueError
                    return member_id
                except ValueError:
                    print("Invalid input. Please enter a valid id or CTRL + C to cancel.")

    @classmethod
    def _get_team_member_id(cls, host: str, access_token: str) -> int:
        return cast(int, run_async(cls._validate_token_and_retrieve_team_member_id(host, access_token)))

    @classmethod
    async def _validate_token_and_retrieve_team_member_id(cls, host: str, access_token: str) -> int:
        """Wait until the token is valid and retrieve the associated team member ID.

        Args:
            host: API host to query.
            access_token: OAuth access token.

        Returns:
            The resolved team member ID.
        """
        await cls._wait_until_token_becomes_valid(access_token)
        return await cls._fetch_team_member_id(host, access_token)

    @staticmethod
    async def _wait_until_token_becomes_valid(access_token: str) -> None:
        """Block until the access token becomes valid based on its issue time.

        Args:
            access_token: OAuth access token to validate.
        """
        decoded_token = jwt.decode(access_token, options={"verify_signature": False})
        token_issued_at = int(decoded_token["iat"])

        while True:
            current_time = int(time.time())
            time_diff = token_issued_at - current_time

            if time_diff > 0:
                await asyncio.sleep(time_diff)
            return

# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import contextlib
import json
import logging
import os
import sys
import urllib.parse
from typing import Optional

import typer
from google.auth.transport import requests
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow

from colab_cli.state import DEFAULT_CLIENT_OAUTH_CONFIG, private_opener

logger = logging.getLogger(__name__)


# Only what the CLI uses. `cloud-platform` would expose Google Cloud resources,
# and `drivemount` consents to Drive through Colab's own OAuth client.
OAUTH2_SCOPES = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/colaboratory",
]

# Google also reports the userinfo scopes by these short names.
_ALLOWED_SCOPES = frozenset(OAUTH2_SCOPES) | {"email", "profile"}

TOKEN_PATH = os.path.expanduser("~/.config/colab-cli/token.json")


def _load_token(client_config: dict) -> Optional[Credentials]:
    """Return the saved token, unless it is unusable or another client's.

    A token always refreshes as the client that minted it, so using a foreign
    one would silently bypass the configured client.
    """
    client = client_config.get("installed") or client_config.get("web") or {}
    try:
        with open(TOKEN_PATH, encoding="utf-8") as f:
            info = json.load(f)
        if info["client_id"] != client.get("client_id"):
            return None
        return Credentials.from_authorized_user_info(info)
    except FileNotFoundError:
        return None
    except Exception as e:
        logger.warning(f"Failed to load token from {TOKEN_PATH}: {e}")
        return None


def _reject_extra_scopes(creds: Credentials) -> None:
    """Exit if the token can do more than the CLI asks for.

    That means the requested scopes were widened by mistake, or the token file
    was replaced with one minted for another purpose.
    """
    held = {*(creds.scopes or ()), *(creds.granted_scopes or ())}
    extra = sorted(held - _ALLOWED_SCOPES)
    if extra:
        typer.echo(
            "[colab] Refusing to use this sign-in: it has permissions Colab CLI "
            f"does not need ({', '.join(extra)}). Run 'colab logout', then 'colab "
            "sessions' to sign in again.",
            err=True,
        )
        raise typer.Exit(code=1)


def _explain_reauth(client_id: str) -> None:
    """Explain a sign-in ended by the Workspace session length policy."""
    typer.echo(
        "[colab] Your Google Workspace requires signing in again: its Google Cloud "
        "session length policy ended this sign-in. To exempt Colab CLI, an "
        f"administrator can mark the OAuth client {client_id} as Trusted and check "
        "'Exempt Trusted apps' in Google Cloud session control.",
        err=True,
    )


def _save_token(creds: Credentials) -> None:
    """Save the token owner-only, replacing the file so readers never see half."""
    temp_path = f"{TOKEN_PATH}.{os.getpid()}.tmp"
    try:
        os.makedirs(os.path.dirname(TOKEN_PATH), exist_ok=True)
        with open(temp_path, "w", encoding="utf-8", opener=private_opener) as f:
            f.write(creds.to_json())
        os.replace(temp_path, TOKEN_PATH)
    except OSError as e:
        logger.warning(f"Failed to save token to {TOKEN_PATH}: {e}")
        with contextlib.suppress(OSError):
            os.remove(temp_path)
        typer.echo(
            f"Warning: Could not save the sign-in to {TOKEN_PATH} ({e}). "
            "You will be asked to sign in again on the next command.",
            err=True,
        )


def clear_oauth_token() -> bool:
    """Delete the saved token and report whether there was one."""
    try:
        os.remove(TOKEN_PATH)
        return True
    except FileNotFoundError:
        return False


# Remote copy-paste OAuth flow.
#
# We redirect to loopback, the only redirect Google accepts for Desktop
# clients, but deliberately do NOT listen on it (`run_local_server`): that fails
# on headless/remote/container hosts. The browser shows a connection error and
# the user pastes the address, which holds the code, back into the terminal.
# The out-of-band redirect `urn:ietf:wg:oauth:2.0:oob` was blocked in 2022.
REMOTE_REDIRECT_URI = "http://localhost"


def _extract_auth_code(pasted: str, state: str) -> str:
    """Return the authorization code from a pasted redirect URL or bare code.

    A URL must carry the ``state`` of this sign-in. A bare code has none to check.
    """
    pasted = pasted.strip()
    params = urllib.parse.parse_qs(pasted.partition("?")[2])
    error = None
    if "error" in params:
        error = f"Google rejected the sign-in: {params['error'][0]}"
    elif "?" not in pasted:
        code = urllib.parse.unquote(pasted)
    else:
        code = params.get("code", [""])[0]
        if code and params.get("state") != [state]:
            error = "That address belongs to a different sign-in; please try again."
    if error is None and not code:
        error = "No authorization code found in the input."
    if error:
        typer.echo(f"[colab] {error}", err=True)
        raise typer.Exit(code=1)
    return code


def _is_stdin_tty() -> bool:
    return sys.stdin.isatty()


def _run_remote_flow(client_config: dict) -> Credentials:
    """Run the remote copy-paste OAuth2 flow.

    Prints an authorization URL, waits for the user to sign in and paste back
    the address they were redirected to, then exchanges its code for
    credentials. See ``REMOTE_REDIRECT_URI`` for why nothing listens there.

    Refuses when stdin is not a terminal, where it holds the command's own data:
    code piped to ``exec``, or the ssh byte stream of ``ssh --proxy-mode``.
    """
    if not _is_stdin_tty():
        typer.echo(
            "[colab] Sign-in required, but this command can't ask for it because "
            "its input is not a terminal. Run 'colab sessions' in a terminal to "
            "sign in, then retry.",
            err=True,
        )
        raise typer.Exit(code=1)
    flow = InstalledAppFlow.from_client_config(client_config, OAUTH2_SCOPES)
    flow.redirect_uri = REMOTE_REDIRECT_URI
    auth_url, state = flow.authorization_url(prompt="consent")

    typer.echo("\nTo authorize colab-cli, visit this URL in any browser:\n", err=True)
    typer.echo("  " + auth_url + "\n", err=True)
    typer.echo(
        "After approving, the browser opens a http://localhost page that fails to "
        "load. That is expected: copy its full address from the address bar.",
        err=True,
    )
    code = _extract_auth_code(input("Paste the address (or just the code): "), state)

    # Clear the requested scopes before exchanging the code so oauthlib does not
    # raise a scope-changed Warning on partial consent, then set the granted
    # scopes so flow.credentials persists only what the user approved.
    flow.oauth2session.scope = None
    token = flow.fetch_token(code=code)
    flow.oauth2session.scope = token.get("scope")
    return flow.credentials


def _get_google_auth_credentials(config_path: str) -> Credentials:
    """
    Retrieves credentials using standard public OAuth2 flow.
    """
    if not os.path.exists(config_path):
        typer.echo(
            f"[colab] OAuth client config not found at {config_path}. Create a "
            "Desktop app OAuth client in the Google Cloud console, then save its "
            "JSON there or pass its path with -c/--client-oauth-config.",
            err=True,
        )
        raise typer.Exit(code=1)
    with open(config_path, "r") as f:
        client_config = json.load(f)

    creds = _load_token(client_config)
    if creds:
        _reject_extra_scopes(creds)
        if creds.valid:
            return creds

    if creds and creds.refresh_token:
        try:
            creds.refresh(Request())
        except Exception as e:
            logger.warning(f"Failed to refresh token: {e}")
            if "Reauthentication is needed" in str(e):
                _explain_reauth(creds.client_id)
            creds = None
    else:
        creds = None

    if not creds:
        creds = _run_remote_flow(client_config)
    _reject_extra_scopes(creds)
    _save_token(creds)
    return creds


def get_credentials(
    config_path: str = DEFAULT_CLIENT_OAUTH_CONFIG,
) -> requests.AuthorizedSession:
    """Return a session authorized as the OAuth client configured at ``config_path``."""
    return requests.AuthorizedSession(_get_google_auth_credentials(config_path))

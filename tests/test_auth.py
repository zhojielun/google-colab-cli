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

import json
import os
import stat
import urllib.parse
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
import typer

from colab_cli import auth
from colab_cli.auth import (
    OAUTH2_SCOPES,
    REMOTE_REDIRECT_URI,
    _extract_auth_code,
    clear_oauth_token,
    get_credentials,
)

GRANTED = [
    "openid",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/colaboratory",
]


@pytest.fixture(autouse=True)
def token_path(monkeypatch, tmp_path):
    path = tmp_path / "colab-cli" / "token.json"
    monkeypatch.setattr(auth, "TOKEN_PATH", str(path))
    return path


@pytest.fixture(autouse=True)
def stdin_is_tty(mocker):
    return mocker.patch("colab_cli.auth._is_stdin_tty", return_value=True)


@pytest.fixture
def config_path(tmp_path):
    path = tmp_path / "client.json"
    client = {
        "client_id": "mine",
        "client_secret": "test-secret",
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
    }
    path.write_text(json.dumps({"installed": client}))
    return str(path)


@pytest.fixture
def prompt(mocker):
    return mocker.patch("colab_cli.auth.input", create=True, return_value="auth-code")


@pytest.fixture
def token_endpoint(mocker):
    """Google's reply to exchanging an authorization code."""
    body = {
        "access_token": "new-access",
        "refresh_token": "new-refresh",
        "expires_in": 3600,
        "scope": " ".join(GRANTED),
        "token_type": "Bearer",
    }
    response = MagicMock(
        status_code=200,
        headers={"Content-Type": "application/json"},
        text=json.dumps(body),
    )
    return mocker.patch(
        "requests_oauthlib.OAuth2Session.request", return_value=response
    )


@pytest.fixture
def refresh_endpoint(mocker):
    """Google's reply to refreshing an expired token."""
    body = {
        "access_token": "refreshed-access",
        "expires_in": 3600,
        "scope": " ".join(GRANTED),
        "token_type": "Bearer",
    }
    transport = MagicMock()
    transport.return_value = MagicMock(status=200, data=json.dumps(body).encode())
    mocker.patch("colab_cli.auth.Request", return_value=transport)
    return transport


def _save(path, client_id="mine", expires_in=timedelta(hours=1), **overrides):
    expiry = datetime.now(timezone.utc) + expires_in
    token = {
        "token": "saved-access",
        "refresh_token": "saved-refresh",
        "client_id": client_id,
        "client_secret": "test-secret",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": GRANTED,
        "expiry": expiry.strftime("%Y-%m-%dT%H:%M:%SZ"),
        **overrides,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(token))


def test_missing_client_config(prompt, token_path, capsys):
    """There is no built-in client to fall back to, even with a saved token."""
    _save(token_path)
    with pytest.raises(typer.Exit) as exc:
        get_credentials("missing_config.json")
    assert exc.value.exit_code == 1
    assert "not found at missing_config.json" in capsys.readouterr().err
    prompt.assert_not_called()


def test_valid_token_is_used_as_is(config_path, token_path, prompt, refresh_endpoint):
    _save(token_path)
    before = token_path.read_text()
    assert get_credentials(config_path).credentials.token == "saved-access"
    assert token_path.read_text() == before
    prompt.assert_not_called()
    refresh_endpoint.assert_not_called()


def test_expired_token_is_refreshed_and_saved(
    config_path, token_path, prompt, refresh_endpoint
):
    _save(token_path, expires_in=timedelta(hours=-1))
    assert get_credentials(config_path).credentials.token == "refreshed-access"
    body = refresh_endpoint.call_args.kwargs["body"].decode()
    assert urllib.parse.parse_qs(body)["scope"][0].split() == GRANTED
    saved = json.loads(token_path.read_text())
    assert saved["token"] == "refreshed-access"
    assert saved["refresh_token"] == "saved-refresh"
    prompt.assert_not_called()


def test_sign_in_saves_only_granted_scopes(
    config_path, token_path, prompt, token_endpoint, capsys
):
    credentials = get_credentials(config_path).credentials

    lines = [line.strip() for line in capsys.readouterr().err.splitlines()]
    url = next(line for line in lines if line.startswith("https://"))
    query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)
    assert query["client_id"] == ["mine"]
    assert query["redirect_uri"] == [REMOTE_REDIRECT_URI]
    assert query["scope"][0].split() == OAUTH2_SCOPES
    assert credentials.token == "new-access"
    assert credentials.scopes == GRANTED
    saved = json.loads(token_path.read_text())
    assert saved["refresh_token"] == "new-refresh"
    assert saved["scopes"] == GRANTED


@pytest.mark.skipif(os.name == "nt", reason="POSIX file modes")
def test_saved_token_is_private(config_path, token_path, prompt, token_endpoint):
    token_path.parent.mkdir(parents=True)
    token_path.write_text("{}")
    token_path.chmod(0o644)
    umask = os.umask(0o022)
    try:
        get_credentials(config_path)
    finally:
        os.umask(umask)
    assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
    assert os.listdir(token_path.parent) == ["token.json"]


@pytest.mark.parametrize(
    "unusable",
    [
        lambda path: _save(path, client_id="other"),
        lambda path: _save(path, refresh_token=None, expires_in=timedelta(hours=-1)),
        lambda path: (path.parent.mkdir(), path.write_text("not json")),
        lambda path: (path.parent.mkdir(), path.write_text("{}")),
    ],
    ids=["other-client", "expired-without-refresh", "corrupt", "empty"],
)
def test_unusable_token_triggers_sign_in(
    config_path, token_path, prompt, token_endpoint, unusable
):
    unusable(token_path)
    assert get_credentials(config_path).credentials.token == "new-access"
    assert json.loads(token_path.read_text())["client_id"] == "mine"


def test_rejected_refresh_triggers_sign_in(
    config_path, token_path, prompt, token_endpoint, refresh_endpoint
):
    _save(token_path, expires_in=timedelta(hours=-1))
    refresh_endpoint.return_value = MagicMock(
        status=400, data=b'{"error": "invalid_grant"}'
    )
    assert get_credentials(config_path).credentials.token == "new-access"


def test_workspace_reauth_is_explained(
    config_path, token_path, prompt, token_endpoint, refresh_endpoint, capsys
):
    _save(token_path, expires_in=timedelta(hours=-1))
    refresh_endpoint.return_value = MagicMock(
        status=400,
        data=b'{"error": "invalid_grant", "error_subtype": "invalid_rapt"}',
    )
    assert get_credentials(config_path).credentials.token == "new-access"
    err = capsys.readouterr().err
    assert "OAuth client mine as Trusted" in err
    assert "Exempt Trusted apps" in err


DRIVE = "https://www.googleapis.com/auth/drive"


def _reply_with_scopes(endpoint_reply, attribute, scopes):
    body = json.loads(getattr(endpoint_reply, attribute))
    body["scope"] = " ".join(scopes)
    encoded = json.dumps(body)
    setattr(
        endpoint_reply, attribute, encoded.encode() if attribute == "data" else encoded
    )


def _assert_rejected(config_path, capsys):
    with pytest.raises(typer.Exit) as exc:
        get_credentials(config_path)
    assert exc.value.exit_code == 1
    assert f"does not need ({DRIVE})" in capsys.readouterr().err


@pytest.mark.parametrize("expires_in", [timedelta(hours=1), timedelta(hours=-1)])
def test_saved_token_with_extra_scope_is_rejected(
    config_path, token_path, prompt, refresh_endpoint, capsys, expires_in
):
    _save(token_path, expires_in=expires_in, scopes=[*GRANTED, DRIVE])
    _assert_rejected(config_path, capsys)
    refresh_endpoint.assert_not_called()
    prompt.assert_not_called()


def test_refresh_revealing_extra_scope_is_rejected(
    config_path, token_path, prompt, refresh_endpoint, capsys
):
    """The file's own scope list can be wrong; Google's reply is not."""
    _save(token_path, expires_in=timedelta(hours=-1))
    before = token_path.read_text()
    _reply_with_scopes(refresh_endpoint.return_value, "data", [*GRANTED, DRIVE])
    _assert_rejected(config_path, capsys)
    assert token_path.read_text() == before


def test_sign_in_with_extra_scope_is_not_saved(
    config_path, token_path, prompt, token_endpoint, capsys
):
    _reply_with_scopes(token_endpoint.return_value, "text", [*GRANTED, DRIVE])
    _assert_rejected(config_path, capsys)
    assert not token_path.exists()


def test_short_scope_names_are_accepted(config_path, token_path, prompt):
    _save(token_path, scopes=[*GRANTED, "email", "profile"])
    assert get_credentials(config_path).credentials.token == "saved-access"


def test_unsaved_token_warns_but_works(
    config_path, token_path, prompt, token_endpoint, mocker, capsys
):
    mocker.patch("colab_cli.auth.os.replace", side_effect=OSError("disk full"))
    assert get_credentials(config_path).credentials.token == "new-access"
    err = capsys.readouterr().err
    assert "Could not save the sign-in" in err
    assert "disk full" in err
    assert os.listdir(token_path.parent) == []


def test_sign_in_refuses_non_terminal_stdin(config_path, prompt, stdin_is_tty, capsys):
    """Piped stdin is the command's data, never an authorization code."""
    stdin_is_tty.return_value = False
    with pytest.raises(typer.Exit) as exc:
        get_credentials(config_path)
    assert exc.value.exit_code == 1
    prompt.assert_not_called()
    captured = capsys.readouterr()
    assert "Run 'colab sessions' in a terminal" in captured.err
    assert captured.out == ""


def test_clear_oauth_token(token_path):
    assert clear_oauth_token() is False
    _save(token_path)
    assert clear_oauth_token() is True
    assert not token_path.exists()


def test_remote_redirect_is_loopback():
    """Desktop clients accept loopback only; OOB and gcloud's page are rejected."""
    assert REMOTE_REDIRECT_URI == "http://localhost"


def test_oauth2_scopes_are_identity_and_colab_only():
    """No Google Cloud resources and no Drive."""
    assert OAUTH2_SCOPES == [
        "openid",
        "https://www.googleapis.com/auth/userinfo.profile",
        "https://www.googleapis.com/auth/userinfo.email",
        "https://www.googleapis.com/auth/colaboratory",
    ]


@pytest.mark.parametrize(
    "pasted, expected",
    [
        ("4/0Abc-d_e", "4/0Abc-d_e"),
        ("  4%2F0Abc-d_e\n", "4/0Abc-d_e"),
        ("http://localhost/?state=st&code=4%2F0Abc&scope=openid", "4/0Abc"),
        ("localhost/?state=st&code=4/0Abc", "4/0Abc"),
        ("?code=4/0Abc&state=st", "4/0Abc"),
    ],
)
def test_extract_auth_code(pasted, expected):
    assert _extract_auth_code(pasted, "st") == expected


@pytest.mark.parametrize(
    "pasted, message",
    [
        ("", "No authorization code"),
        ("http://localhost/?state=st", "No authorization code"),
        ("http://localhost/?error=access_denied&state=st", "access_denied"),
        ("http://localhost/?code=4/0Abc&state=other", "different sign-in"),
        ("http://localhost/?code=4/0Abc", "different sign-in"),
    ],
)
def test_extract_auth_code_rejects_bad_input(pasted, message, capsys):
    with pytest.raises(typer.Exit) as exc:
        _extract_auth_code(pasted, "st")
    assert exc.value.exit_code == 1
    assert message in capsys.readouterr().err

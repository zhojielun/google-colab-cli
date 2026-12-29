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

import subprocess
from datetime import datetime, timedelta, timezone

import pytest
import typer
from typer.testing import CliRunner

from colab_cli import auto_update
from colab_cli.cli import app
from colab_cli.state import Settings

runner = CliRunner()

OLD = "1111111" + "0" * 33
NEW = "2222222" + "0" * 33


@pytest.fixture
def settings(mocker):
    """Settings behind the module's own ``state`` reference."""
    settings = Settings(update_repo="https://example.com/fork.git")
    store = mocker.patch("colab_cli.auto_update.state").settings_store
    store.load.return_value = settings
    return settings


@pytest.fixture
def installed(mocker):
    """An installed (non-checkout) build of commit OLD."""
    mocker.patch("colab_cli.auto_update._checkout_root", return_value=None)
    mocker.patch(
        "colab_cli.auto_update.installed_version",
        return_value=f"0.1.dev1+g{OLD[:9]}",
    )


@pytest.fixture
def ls_remote(mocker):
    result = subprocess.CompletedProcess([], 0, stdout=f"{NEW}\tHEAD\n")
    return mocker.patch("colab_cli.auto_update.subprocess.run", return_value=result)


@pytest.mark.parametrize(
    ("version", "commit"),
    [
        ("0.1.dev1+g1a2b3c4d5", "1a2b3c4d5"),
        ("0.1.dev1+g1a2b3c4.d20261229", "1a2b3c4"),
        ("0.8.1", None),
        ("unknown", None),
    ],
)
def test_commit_is_read_from_installed_version(mocker, version, commit):
    mocker.patch("colab_cli.auto_update._checkout_root", return_value=None)
    mocker.patch("colab_cli.auto_update.installed_version", return_value=version)
    assert auto_update.get_app_commit() == commit


def _git(cwd, *args):
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.com"]
    return subprocess.check_output(
        ["git", "-C", str(cwd), *identity, *args], encoding="utf-8"
    ).strip()


def test_checkout_compares_against_its_own_history(mocker, tmp_path):
    """A checkout ahead of the remote is not outdated."""
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    first = _git(tmp_path, "rev-parse", "HEAD")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "two")
    head = _git(tmp_path, "rev-parse", "HEAD")
    mocker.patch("colab_cli.auto_update._checkout_root", return_value=tmp_path)

    assert auto_update.get_app_commit() == head
    assert not auto_update.has_update(head, head)
    assert not auto_update.has_update(first, head)
    assert auto_update.has_update(NEW, head)


def test_fetch_reads_a_real_repository(tmp_path):
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "commit", "-q", "--allow-empty", "-m", "one")
    head = _git(tmp_path, "rev-parse", "HEAD")
    assert auto_update._fetch_latest_commit(str(tmp_path), quiet=True) == head
    missing = str(tmp_path / "missing")
    assert auto_update._fetch_latest_commit(missing, quiet=True) is None


@pytest.mark.parametrize("quiet", [True, False])
def test_fetch_never_consumes_stdin_and_only_prompts_when_asked(ls_remote, quiet):
    assert auto_update._fetch_latest_commit("repo", quiet=quiet) == NEW
    kwargs = ls_remote.call_args.kwargs
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert (kwargs["env"].get("GIT_TERMINAL_PROMPT") == "0") is quiet


@pytest.mark.parametrize(
    "error", [FileNotFoundError("git"), subprocess.TimeoutExpired("git", 5)]
)
def test_fetch_failure_is_not_fatal(mocker, error):
    mocker.patch("colab_cli.auto_update.subprocess.run", side_effect=error)
    assert auto_update._fetch_latest_commit("repo", quiet=True) is None


def test_update_reports_newer_commit(settings, installed, ls_remote):
    result = runner.invoke(app, ["update"])
    assert result.exit_code == 0
    assert "2222222 (current: 1111111)" in result.output
    assert "colab update --install" in result.output
    assert "To silence this check" not in result.output
    assert ls_remote.call_args.args[0][-2:] == [settings.update_repo, "HEAD"]
    assert settings.latest_commit == NEW


def test_update_reports_up_to_date(settings, installed, ls_remote):
    ls_remote.return_value.stdout = f"{OLD}\tHEAD\n"
    result = runner.invoke(app, ["update", "--install"])
    assert "up to date (commit: 1111111)" in result.output
    ls_remote.assert_called_once()


def test_update_explains_unreadable_repository(settings, installed, ls_remote):
    ls_remote.return_value.returncode = 128
    ls_remote.return_value.stdout = ""
    result = runner.invoke(app, ["update", "--install"])
    assert "git needs saved credentials" in result.stderr
    ls_remote.assert_called_once()


def test_update_with_unknown_installed_commit(mocker, settings, installed, ls_remote):
    mocker.patch("colab_cli.auto_update.installed_version", return_value="0.8.1")
    result = runner.invoke(app, ["update", "--install"])
    assert "installed one is unknown (version: 0.8.1)" in result.output
    ls_remote.assert_called_once()


@pytest.mark.parametrize(
    ("executable", "expected"),
    [
        ("/env/bin/python", ["/env/bin/python", "-m", "pip", "install", "--upgrade"]),
        (
            "/home/u/.local/share/uv/tools/google-colab-cli/bin/python",
            ["uv", "tool", "install", "--reinstall"],
        ),
    ],
)
def test_install_uses_own_repository(
    mocker, settings, installed, ls_remote, executable, expected
):
    mocker.patch("colab_cli.auto_update.sys.executable", executable)
    mocker.patch("colab_cli.auto_update.platform.system", return_value="Linux")
    assert runner.invoke(app, ["update", "--install"]).exit_code == 0
    assert ls_remote.call_args.args[0] == [
        *expected,
        "git+https://example.com/fork.git",
    ]


def test_install_propagates_failure(mocker, settings):
    mocker.patch("colab_cli.auto_update._checkout_root", return_value=None)
    failed = subprocess.CompletedProcess([], 3)
    mocker.patch("colab_cli.auto_update.subprocess.run", return_value=failed)
    with pytest.raises(typer.Exit) as exc:
        auto_update.self_install()
    assert exc.value.exit_code == 3


def test_install_refuses_source_checkout(mocker, settings, tmp_path, ls_remote, capsys):
    mocker.patch("colab_cli.auto_update._checkout_root", return_value=tmp_path)
    with pytest.raises(typer.Exit):
        auto_update.self_install()
    assert "git pull" in capsys.readouterr().err
    ls_remote.assert_not_called()


def test_install_unsupported_platform(mocker, settings, installed, ls_remote):
    mocker.patch("colab_cli.auto_update.platform.system", return_value="Windows")
    result = runner.invoke(app, ["update", "--install"])
    assert result.exit_code == 1
    ls_remote.assert_called_once()


def test_background_check_announces_with_opt_out(
    settings, installed, ls_remote, capsys
):
    auto_update.run_background_check()
    out = capsys.readouterr().out
    assert "2222222 (current: 1111111)" in out
    assert "To silence this check" in out


def test_background_failure_is_silent_and_waits_a_day(
    settings, installed, ls_remote, capsys
):
    ls_remote.return_value.returncode = 128
    auto_update.run_background_check()
    auto_update.run_background_check()
    captured = capsys.readouterr()
    assert captured.out + captured.err == ""
    ls_remote.assert_called_once()


@pytest.mark.parametrize(
    ("latest", "shown"), [(NEW, True), (OLD, False), (None, False)]
)
def test_throttled_check_repeats_cached_result(
    settings, installed, ls_remote, capsys, latest, shown
):
    settings.last_check = datetime.now(timezone.utc) - timedelta(hours=1)
    settings.latest_commit = latest
    auto_update.run_background_check()
    assert ("2222222" in capsys.readouterr().out) is shown
    ls_remote.assert_not_called()


def test_stale_check_runs_again(settings, installed, ls_remote):
    settings.last_check = datetime.now(timezone.utc) - timedelta(days=2)
    auto_update.run_background_check()
    ls_remote.assert_called_once()


def test_check_can_be_disabled(settings, installed, ls_remote, capsys):
    settings.enable_update_check = False
    settings.latest_commit = NEW
    auto_update.run_background_check()
    assert capsys.readouterr().out == ""
    ls_remote.assert_not_called()


def test_unsaved_settings_do_not_break_the_check(
    mocker, settings, installed, ls_remote
):
    auto_update.state.settings_store.save.side_effect = OSError("read-only")
    assert auto_update.check_for_updates() is True


@pytest.mark.parametrize(
    "argv", [["update", "--help"], ["version"], ["help"], ["readme"]]
)
def test_background_check_skipped_for_quiet_subcommands(mocker, argv):
    check = mocker.patch("colab_cli.auto_update.run_background_check")
    assert runner.invoke(app, argv).exit_code == 0
    check.assert_not_called()

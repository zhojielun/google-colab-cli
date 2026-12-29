# Integration tests

End-to-end tests that run against a **live Colab backend** (unlike the mocked unit tests under `tests/`).

## Prerequisites
- Google account with Colab access.
- `uv` installed.
- Working auth — verify with `colab sessions`.

## Scenarios

| Directory | What it covers |
| --- | --- |
| `repro_plot_redirection/` | `colab exec` of a matplotlib script with `--output-image` redirection. |
| `repro_run_command/` | `colab run <script.py>` runs a local script on a fresh VM and cleans up; `--keep` leaves the session alive. |
| `repro_variable_persistence/` | Variables persist across `colab exec` calls in the same session. |
| `repro_oauth_client_config/` | Fast smoke test (~5s, no VM): signs in with the configured OAuth client and a loopback redirect, and errors out when no client is configured or stdin is not a terminal. |
| `repro_ssh/` | Fast smoke test (~5s): `--help` advertises the flags and an unknown session exits. Slow soak test (~95s): Live e2e allocates a CPU VM, runs a real remote command over `colab ssh --proxy-mode` |
| `repro_windows_ssh/` | Native Windows live CPU test: Windows OpenSSH launches the generated ProxyCommand, executes a remote marker command, and releases the recorded runtime. Requires a saved sign-in; exits 77 if prerequisites are missing. |


## Running
```bash
uv run bash integration/repro_run_command/test.sh
```
`uv run` ensures the local `colab` entry point is on `PATH`.

For the native Windows SSH check, run in PowerShell from the repository:

```powershell
uv run python integration/repro_windows_ssh/test.py
```

Authenticate first with `uv run colab sessions`. The Windows test
uses no Bash or WSL, and preserves unrelated active sessions.

## Adding a scenario
1. Create `repro_<short_description>/`.
2. Add a script (`.sh` or `.py`) that demonstrates or verifies the issue.
3. Add a row to the table above noting whether it's fast (smoke) or slow (soak).

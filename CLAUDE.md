# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@AGENTS.md

`AGENTS.md` (imported above) is the canonical source for mandates, auth details, the release workflow, and which commands an agent can't run. When the user gives workflow feedback, record it there. This file only adds what it doesn't cover.

## Commands

```bash
uv run pytest tests/                                # all unit tests
uv run pytest tests/test_run.py                     # one file
uv run pytest tests/test_run.py::test_name          # one test
uv run pytest tests/ -k "ssh and not windows"       # by keyword
uv run ruff check . --fix                           # lint
uv run ruff format .                                # format (also enforced by pre-commit)
uv build                                            # sdist + wheel into dist/
uv run colab --logtostderr <command>                # run the local CLI with debug logs
uv run bash integration/repro_run_command/test.sh   # live test; allocates a real VM
```

- Pre-commit runs pytest, `ruff check` and `ruff format`. The hook lives in `.githooks/`; enable it with `git config core.hooksPath .githooks`.
- `integration/README.md` says which live tests are fast smoke tests and which allocate a VM.
- This fork has no tags, so builds report `0.1.dev1+g<commit>`. `auto_update.py` compares that commit with the repository's `HEAD`; don't drop it from the version.

## How the pieces fit together

**Command flow.** The callback in `cli.py` copies global flags onto the `common.state` singleton and may run the daily update check. A command then typically:

1. calls `state.resolve_session(name)`, which picks the only active session when `-s` is omitted;
2. calls `state.get_session(name)`, which refreshes a runtime proxy token near expiry and prunes the session if its assignment is gone server-side;
3. talks to the VM, and records what happened through `state.history`.

Use `get_session`, not `state.store.get`, before contacting a VM, or the token may be stale. `state.client` is lazy, and creating it triggers auth, so avoid touching it on paths that can finish locally.

**Two layers of credentials and endpoints.** `Client` uses the user's Google credentials to manage assignments. Each assignment yields a proxy `url` and short-lived `token`, stored in `SessionState`; `ColabRuntime` (kernel WebSocket), `ContentsClient` (files) and `commands/ssh.py` (SSH over WebSocket) use those to reach the VM itself.

**Two control-plane APIs.** The legacy tunnel API (`colab.research.google.com/tun/m/...`) is the default. `--public-api`, `COLAB_CLI_PUBLIC_API` or `use_public_api` in `settings.json` selects `colaboratory.googleapis.com`, but so far only `list_assignments` honors it; assign, unassign and usage always use the tunnel. See `docs/public_api_migration_plan.md` for the plan.

**Kernel lifetime.** `ColabRuntime` deliberately never owns the kernel: it sets `_own_kernel = False`, and `stop()` only closes channels unless `shutdown_kernel=True`. Persisted `kernel_id`/`session_id` let later invocations reattach, which is why variables survive across `colab exec` calls.

**`execute_code` timeout has two meanings.** Without stdin, it is an idle limit between kernel messages (`None` means unlimited). With `allow_stdin=True` (auth, drivemount), it is a deadline for the whole call and defaults to 10 s. `output_hook` streaming is unavailable with stdin.

**Exit codes.** IPython reports `sys.exit()` as an error output rather than ending the process. `_exit_code_from_outputs` in `commands/execution.py` maps it back to CPython semantics; `exec`, `run` and automation commands share it.

**`colab run`** reuses helpers from `commands/session.py` and `commands/execution.py`, so changes to allocation or output rendering there affect it too.

## Easy to break

- **Startup time.** Import `requests`, `google.auth`, `rich`, `nbformat` and `jupyter_kernel_client` inside the functions that use them; `tests/test_startup.py` fails if the CLI loads them at startup. Patch lazily imported names where they are defined (`colab_cli.auth.get_credentials`), not in the importing module.
- **Clean stdout.** `colab ssh --proxy-mode` stdout is the raw SSH byte stream, so any message must go to stderr. Commands whose output gets piped belong in `_AUTO_UPDATE_SUPPRESSED` in `cli.py`.
- **State import in commands.** Import `state` inside the function (`from colab_cli.common import state`), because `tests/conftest.py` patches `colab_cli.common.state` and a module-level import would bypass the mock.
- **`ColabRuntime` in new command modules.** `conftest.py` patches it per importing module, so add a patch for any new module that imports it, or tests may hit the network.
- **Secrets on disk.** Debug logs always go to `~/.config/colab-cli/colab.log` through `_RedactingFormatter`; extend its patterns if you introduce a new token field. Create files holding tokens or history with `private_opener`.
- **Bundled docs.** `README.md` and `skills/colab-operator/SKILL.md` ship in the wheel and are printed by `colab readme` and `colab skill`. Update them when the CLI surface changes.

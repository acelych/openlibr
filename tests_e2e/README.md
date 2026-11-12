# tests_e2e

Opt-in end-to-end tests for `openlibr.agent`. This directory is intentionally
outside `pyproject.toml`'s `testpaths = ["tests"]` and is never part of the
default test run.

## Live OpenCode tests

`agent_live/` contains two live tests that drive the real `openlibr.agent`
package against OpenCode 1.19.4 and the cannbot gateway. They do not import or
depend on OpenLibr Config, workflow, CLI, prompts, core or storage. The real
model and OpenCode CLI are always used; nothing is mocked. Both tests share the
`preflight()` gate in `support.py` and skip unless `OPENLIBR_LIVE=1` is set. The
sandbox test uses the default `preflight()` and therefore requires `bwrap`; the
zero-configuration host test calls `preflight(requireSandbox=False)` and does not
require `bwrap`, but still needs the host's native OpenCode configuration/auth.

### Zero-configuration host (`test_agent_opencode_zero_config.py`)

Builds `AgentConfigBuilder().paths.workspace(project)` and wires the OpenCode
installation assembler through
`builder.harness.assembleWith(Harness.resolve("opencode").assembleConfig)`. The
assembler only fills in the installed config file and `database` option (from
`OPENCODE_CONFIG`/`OPENCODE_DB` or the host XDG directories); it does not read
or bind `auth.json`/`session.json`. Host authentication and sessions remain
native to OpenCode, while sandbox runs still need explicit credential bindings.
The independent builder otherwise defaults to `mode="host", inherit_home=True`,
so OpenCode resolves its native config/model/auth/session from the host
`HOME`/XDG directories. This test leaves model selection to OpenCode: the
builder configures no model, `agent.model()` stays `None`, and the test calls no
`useModel`, so OpenCode chooses from its native configuration. This is a real
host run: the test does not use a test-owned database, and the run creates a
session in the host OpenCode SQLite database. It asserts the run succeeds, `result.text` contains `PONG`, and
`context.productSessionID` starts with `ses_`.

### Sandbox project repair (`test_agent_opencode_e2e.py`)

Runs OpenCode inside the exec sandbox and uses only test-owned resources: a
temporary project, a temporary `opencode.json` and SQLite database, and
test-owned read-only copies of `auth.json` and `session.json` bound into the
run-owned `HOME`. The real model, OpenCode CLI and bwrap sandbox are always
used.

Requirements for the shared preflight:

- `OPENLIBR_LIVE=1`; without it each test skips
- `opencode` on `PATH` reporting exactly `1.19.4`
- `~/.config/opencode/plugins/cannwork-auth.js` plus its `node_modules`,
  `package.json` and `package-lock.json`
- `~/.local/share/opencode/auth.json` and `session.json`
- `bwrap` on `PATH`, but only for the sandbox test; the zero-configuration host
  test does not require `bwrap`

Once `OPENLIBR_LIVE=1` is set, any missing item (including `bwrap` when the
sandbox test runs) or a wrong OpenCode version is a hard failure that lists
every missing item. The tests never print or expose
credential contents. For the sandbox test, `auth.json` and `session.json` are
copied into a test-owned temporary directory (mode `0700`) whose copies are mode
`0600` (isolating the snapshot from external host refreshes), and only those
copies are read-only bound into the run-owned `HOME`; the directory is deleted
when the test ends, including on failure, and the live files are never printed
or written back. Their sha256 digests are checked before and after the run. This
keeps the read-only-binding assertion deterministic even if an unrelated host
process refreshes the live session token while the test runs. The builder keeps
model out of static configuration; after constructing `Agent` the sandbox test
calls `agent.useModel(ModelConfig(provider, modelId))`, so model selection lives
in runtime `AgentConfig` state. This exercises the initial-model path: the model
catalog has not been built on `AgentConfig`, so `Agent.useModel` delegates to
`AgentConfig.useModel` and accepts the supplied `ModelConfig` directly. Any
later switch must first call `listModels()` (which writes the discovered catalog
back to `AgentConfig`) and choose a member of that catalog; a model outside it
is rejected.

Run:

```sh
OPENLIBR_LIVE=1 python -m pytest tests_e2e/agent_live -q -s
```

The sandbox test creates a temporary project whose `calc.py` is wrong and
proves:

- the project really fails before the Agent runs: `python -I -m pytest -q
  --tb=short` returns 1 and reports `1 failed`
- round 1 changes no project file and its tool evidence contains a `pytest`
  command whose output reports the failure
- round 2 changes only `calc.py`, its tool evidence contains a `pytest` command
  reporting a pass, and host `python -I -m pytest -q` returns 0 with `1 passed`
  and no `skipped`
- the full project tree hash is unchanged in round 1, differs only by `calc.py`
  in round 2, and is unchanged again in round 3
- every round's `result.text` equals the last assistant entry in the context
- the first message carries a unique `LIVE-TOKEN-<uuid>` nonce and the resumed
  session returns exactly that token; the product session id is unchanged
  across save/load and round 3
- the temporary OpenCode SQLite database has exactly one `session` row for the
  context session id, with `parent_id` null and the model provider/id equal to
  `agent.model()`
- `result2.complete` is true and `result2.artifacts["database"]` points at an
  existing regular file
- importing `openlibr.agent` in a clean `python -I -c` subprocess loads no other
  `openlibr.*` module
- `~/.config/openlibr` is unchanged recursively, and the run-owned read-only
  credential copies are unchanged and removed afterward (the live credential
  files are never mounted)

The zero-configuration test also verifies the clean-import property. Each round
runs with a test-side `threading.Timer(480, cancellation.set)` watchdog; it adds
no Agent-wide runtime limit. The sandbox test records event kinds, tool command
text, file hashes, context roles, session rows and artifacts, and fails without
retrying if the model changes tests or the first round edits code.

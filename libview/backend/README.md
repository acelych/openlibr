# LibView backend

FastAPI backend for LibView with read-only monitoring and explicit
administration. It imports the installed `openlibr` package, binds one existing
`config.json`, and never creates or writes the configuration, state, logs,
library JSONL or library Git repository while observing. Explicit administration
endpoints can create the default configuration and initialize/reset the bound
knowledge library; they reuse OpenLibr's Config, RunLog and KnowledgeLibrary
locks and validation.

## Backend structure

`libview.admin.OpenLibrAdminService` and `AgentSettingsService` are two
independent administration surfaces. `AgentSettingsService` is a thin HTTP,
error-mapping and DTO adapter that uses `openlibr.agent.AgentConfig` public
methods directly; model cache state is owned by `ModelConfig` and model
discovery is delegated to `Harness.listModels()`. Their package keeps the
responsibilities bounded:

- `service.py` orchestrates the OpenLibr business-management public methods and
  nothing else;
- `binding.py` reads the monitor-bound configuration and invalidates its caches;
- `settings.py` projects redacted settings and retained run-state facts;
- `configuration.py` validates patches and performs create/save;
- `agent.py` owns the Agent-owned settings, model cache, contexts and protected
  resources boundary;
- `checks.py` composes OpenLibr application checks and the independent Agent
  static checks from `version.py` (`VersionProbe`, `PathProbe`) and the Harness
  contract;
- `library.py` owns the library view, path policy and lifecycle;
- `paths.py` owns symlink, dedicated-directory and overlap rules.

No module-level helper owns business behavior. Collaborators consume only the
public Config/RunLog/KnowledgeLibrary entries and the registered Harness
contract, so an adapter still joins without a LibView product branch. Adapter
assembly or protected-root failures remain fail-closed for checks, path saves
and library-path validation.

## Install

From the repository root, run `./scripts/setup.sh --component all`. It checks Python/pip,
Node/npm and Git, installs into the existing Python environment and builds the
frontend. `--check` performs only preflight; `--python /path/to/python` selects
an existing interpreter. See [the application README](../README.md).

## Run

```bash
libview --config ~/.config/openlibr/config.json --port 8765
```

The default bind address is `127.0.0.1` (loopback only), the local
administration surface. Open `http://127.0.0.1:8765`. To serve another machine,
pass an explicit `--host` (for example `--host 0.0.0.0`) and provide your own
network boundary; the default build has no remote authentication and returns
the provider `api_key` as an editable value.

If `--config` is omitted, the default `~/.config/openlibr/config.json` is
monitored. If it does not exist, the API still starts and reports that the
configuration is unavailable; it is not created.

LibView uses the same Python environment as OpenLibr. It does not require its
own virtual environment; package dependency direction and independent process
lifetime do not imply a separate environment.

In production the same process serves the built frontend from
`libview/frontend/dist` when present. A different directory can be supplied with
`--frontend-dist /path/to/dist`. During frontend development, run Vite on
`127.0.0.1:5173` with its `/api` proxy pointing at port 8765.

## API

Read-only `GET` JSON endpoints:

- `/api/overview`
- `/api/runs`, `/api/runs/{runId}`
- `/api/changes?snapshot=ID&basis=iteration|working`
- `/api/graph?snapshot=ID` or `?version=COMMIT`
- `/api/resources/{id}?snapshot=ID` or `?version=COMMIT`
- `/api/history`, `/api/commits/{hash}`
- `/api/network`
- `/api/admin/settings`, `/api/admin/checks`, `/api/admin/models`,
  `/api/admin/agent`, `/api/admin/agent/checks`,
  `/api/admin/agent/contexts`, `/api/admin/agent/models/refresh`

Explicit administration endpoints:

- `PUT /api/admin/settings` with `{revision, patch}`
- `POST /api/admin/config` with `{revision: null}`
- `POST /api/admin/agent` with optional `{provider_config?}` to create the
  first Agent configuration; the harness comes from the OpenLibr `harness`
  value and is never accepted in the request
- `POST /api/admin/library/initialize` with `{revision}`
- `POST /api/admin/library/reset` with `{revision, confirmation}`

Administration writes require `Content-Type: application/json` and same-origin
`Origin`/`Sec-Fetch-Site`; cross-origin writes return 403. `GET /api/admin/settings`
never creates a configuration. OpenLibr settings values redact credential-like
fields; the Agent document has no environment section and returns its provider
`api_key` as an editable field. Native configuration, authentication material and
stderr are never returned. Writes take the same configuration, run-state and library locks as
the CLI and return 409 for an active run, a retained checkpoint, a stale
revision, or a busy lock. After a successful save or library lifecycle operation
the monitor switches to the new source and drops old snapshot, graph, HEAD and
history caches.

Configuration ownership is split into two directories and two services.
`AgentConfig` is the single owner of `~/.agents/adapter/config.json` and its
`models.json` cache entry (model list, discovery time, source harness, stale
flag; no credentials), and it exposes the `contexts/` location. The Agent
document contains only `provider_config` and `revision`; it does not store a
harness, `schemaVersion`, paths, environment, exec, `config_file`, `executable`,
`options`, `headers` or `api_key_env`. Provider entries contain `gateway`,
`api_key` and `models`; each model requires `name`, with optional `reasoning`,
`context_window` and `max_tokens`. `AgentSettingsService` maps those public
methods to HTTP, `ModelConfig` owns the cache state and
`AgentConfig.refreshModels` performs discovery through `Harness.listModels()`;
`OpenLibrAdminService` reads and writes only `~/.config/openlibr/config.json`
business values: `harness`, `model`, `paths` and `logging`. There is no
`AgentSettings`/`AgentProfile` facade.
`PUT /api/admin/agent` and `PUT /api/admin/settings` use
different patches and never write into each other's file; Agent saves first
write `config.json` and then best-effort mark the model cache stale. Agent
saves also read the OpenLibr default `model` at the application boundary: when
one is configured, the candidate harness parses it and its provider must be one
of the candidate provider names when providers exist, otherwise the save returns
422 without writing the Agent configuration. That cross-configuration check enters
`AgentConfig.createFrom`/`updateFrom` as a generic `validateCandidate`
callback, so `AgentConfig` never depends on the OpenLibr Config. Harness
products declare `providerRequired`/`providerId`; the `products` DTO exposes
both and the frontend does not branch on product names. A failed
config write leaves the cache unchanged, and a failed invalidation does not roll
back the published config. `AgentConfig.saveTo` without `expectedRevision`
keeps the published revision; the HTTP revision is the decimal text of the
published integer. A missing Agent configuration is not created by
reads or arbitrary saves; create the first one explicitly through
`POST /api/admin/agent` (or `AgentConfig.saveTo(expectedRevision=None)` in
code). The endpoint
prepares and validates the candidate before touching the filesystem, creates the
Agent directory with 0700 permissions, then locks and writes; invalid input
returns 422 without leaving a config file, directory or lock file. It selects
the implementation from the OpenLibr `harness` value, applies the same
`Harness.validate` contract and returns 409 if the file already exists.
`AgentConfig.open` resolves the Agent directory and loads the stored
configuration; the document owns no workspace, environment, exec or harness
installation fields.
OpenLibr model saves require the selected provider/name to be present in the
fresh Agent model cache only when the patch actually changes the default
`model`. When the Agent configuration has providers, the parsed model provider
must be one of those configured provider names; Native's provider id is fixed
to `native` by Agent static validation, while OpenCode without a provider keeps
the native-config semantics. A missing, stale, corrupt or other-harness cache,
or a provider/model mismatch, fails closed then but does not block unrelated
`harness`/`logging`/`paths` saves. Model options come only from Harness discovery (manual
add is not offered); `reasoning` is a display/execution parameter and does not
participate in default-model selection, and `contextWindow` stays null because
it is not provided. Agent checks and Agent saves
also consume `protectedPaths(cfg, *, environment)`: a failing adapter is `unavailable` in checks
and rejected with 422 before any write. An Agent configuration lock held by
another writer returns 409. Checks, save validation, model discovery and
protected config/database/auth resources are driven by the Harness contract
(`validate(cfg)`, `prerequisitePaths`, `protectedPaths`, `parseModel`,
`formatModel`); the implementation mapping held by `AgentSettingsService`
is the only source used by update, product listing, model formatting and
refresh, so a custom adapter needs no global registry. Model refresh calls
`listModels()` and atomically repairs a missing or corrupt cache. A missing or
malformed Agent configuration and a missing, corrupt or stale model cache fail
closed. The pipeline never reads `models.json`; Agent construction discovers
models live through the Harness. `/api/admin/checks` returns only
OpenLibr application checks; `/api/admin/agent/checks` returns only Agent checks.
The frontend separates `#/agent` (Agent provider/model configuration, model
cache, contexts and Agent checks) from `#/settings` (OpenLibr `harness` and
default model selection, business paths, logging, application checks and
library lifecycle). Top-level `writable`/`blockedReason` describe only the
configuration file (including active-run, checkpoint and directory permission
blocks); `library.writable`/`blockedReason` describe library operations and
inherit those global blocks. A missing or unsafe library does not block runtime
settings or safe library-path repair, and path validation runs only when the
patch touches an editable business path such as `paths.library`; Agent
installation paths are not OpenLibr settings.

Snapshot ids are held in a bounded cache. An expired or unknown id returns
`409`; refresh `/api/overview` first. Errors use `{"error": "..."}`.

## Tests

```bash
cd libview/backend
python -m pip install -e '.[test]'
python -m pytest -m integration
python -m pytest -m unit
```

Tests use isolated temporary configs, libraries and logs. The acceptance library
under `.agents/` can also be opened read-only with the CLI.

From the repository root, `./scripts/setup.sh --component libview --action uninstall`
removes LibView and its generated frontend files, leaving
OpenLibr, shared Python dependencies and user data intact. Use the same Python
environment as for installation. No Node/npm is needed for removal.

# LibView backend

The FastAPI backend monitors one OpenLibr configuration and its library through
read-only endpoints. Administration endpoints create or update configuration
and initialize or reset the library using OpenLibr's locks and validation.

## Backend structure

`libview.admin.OpenLibrAdminService` and `AgentSettingsService` are two
independent administration surfaces. `AgentSettingsService` is a thin HTTP,
error-mapping and DTO adapter that uses the static Builder configuration
boundary; model cache state is owned by `ModelConfig` and model
discovery is delegated to `Harness.listModels()`. Their package keeps the
responsibilities bounded:

- `service.py` coordinates the OpenLibr administration endpoints;
- `binding.py` reads the monitor-bound configuration and invalidates its caches;
- `settings.py` projects redacted settings and retained run-state facts;
- `configuration.py` validates patches and performs create/save;
- `agent.py` presents static settings, cached models, contexts and their
  independently managed locations;
- `checks.py` composes OpenLibr application checks and the independent Agent
  static checks from `version.py` (`VersionProbe`, `PathProbe`) and the Harness
  contract;
- `library.py` owns the library view, path policy and lifecycle;
- `paths.py` owns symlink, dedicated-directory and overlap rules.

The services use the public `Config`, `RunLog`, `KnowledgeLibrary` and Harness
interfaces. Adapter assembly errors fail the corresponding Agent checks and saves.
Library path overlap checks use the adapter directory plus OpenLibr's
business resources without loading the Agent configuration, so a missing or
malformed Agent configuration does not block them.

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

LibView runs as a separate process in the same Python environment as OpenLibr.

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
The Builder side reads, edits, validates and publishes
`~/.agents/adapter/config.json`; its contents and revision come from the same
snapshot. The `models.json` cache and `contexts/` have independent lifecycles;
the runtime config carries only the read-only context directory. Viewing settings
does not construct an Agent or runtime config. The Agent
document contains only `provider_config` and `revision`. Provider entries contain `gateway`,
`api_key` and `models`; each model requires `name`, with optional `reasoning`,
`context_window` and `max_tokens`. `AgentSettingsService` maps those public
operations to HTTP, `ModelConfig` owns the cache state and
model refresh performs discovery through `Harness.listModels()`;
`OpenLibrAdminService` reads and writes only `~/.config/openlibr/config.json`
business values: `harness`, `model`, `paths` and `logging`.
`PUT /api/admin/agent` and `PUT /api/admin/settings` use
different patches and never write into each other's file; Agent saves first
write `config.json` and then best-effort mark the model cache stale. Agent
saves also read the OpenLibr default `model` at the application boundary: when
one is configured, the candidate harness parses it and its provider must be one
of the candidate provider names when providers exist, otherwise the save returns
422 without writing the Agent configuration. That cross-configuration check enters
the Builder-side candidate validation, so the Agent configuration boundary
never depends on the OpenLibr Config. Harness
products declare `providerRequired`/`providerId`; the `products` DTO exposes
both and the frontend does not branch on product names. A failed
config write leaves the cache unchanged, and a failed invalidation does not roll
back the published config. The HTTP revision is the decimal text of the
published integer. A missing Agent configuration is not created by
reads or arbitrary saves; create the first one explicitly through
`POST /api/admin/agent`. The endpoint uses `AgentConfigBuilder.createFrom`
to validate and publish the candidate; invalid input returns 422 without
publishing a config file. It selects
the implementation from the OpenLibr `harness` value, applies the same
`Harness.validate` contract and returns 409 if the file already exists.
`AgentConfigBuilder.loadFrom(root=None, *, impl=None)` loads the stored
configuration as a Builder; the document owns no workspace, environment, exec or harness
installation fields. The default adapter root is independent of the OpenLibr
configuration directory; an explicit root is used as supplied. The implementation
still requires alignment with this target design.
OpenLibr model saves statically validate the selector when the patch changes to
a non-null model or changes the harness while retaining one. Users can enter a
selector manually or choose a historical candidate; saving requires neither a
cache nor a network request. Historical candidates are shown only when the
cache matches both the published Agent revision and selected harness. Even then,
the actual execution environment is unverified. When the Agent configuration has providers, the parsed model provider
must be one of those configured provider names; Native's provider id is fixed
to `native` by Agent static validation, while OpenCode without a provider keeps
the native-config semantics. A provider/model static mismatch fails with a
specific error; a missing, stale, corrupt or other-harness cache prompts refresh
or manual input and does not block saving. Cross-file validation uses the other file's already
read snapshot; each save guarantees only its own file, and runtime and refresh
recheck the actual combination. Discovery uses the service process's default
Builder environment and product-native settings; independent OpenCode native
configuration changes are not tracked. `reasoning` is a display/execution parameter and does not
participate in default-model selection, and `contextWindow` stays null because
it is not provided. Agent checks and Agent saves
consume the Harness contract: a failing adapter is `unavailable` in checks
and rejected with 422 before any write. An Agent configuration lock held by
another writer returns 409. Checks, save validation, model discovery and
installed prerequisites are driven by the Harness contract
(`validate(cfg)`, `prerequisitePaths`, `parseModel`,
`formatModel`); the implementation mapping held by `AgentSettingsService`
is the only source used by update, product listing, model formatting and
refresh, so a custom adapter needs no global registry. `ModelConfig.refresh(path, builder)` constructs
and closes an actual Harness from the same published Builder snapshot;
discovery atomically repairs a missing or corrupt cache. A missing or malformed
Agent configuration blocks Agent checks and configuration saves; a missing,
corrupt or stale model cache is reported by checks and does not block model or
provider configuration saves. A matching cache check reports historical discovery,
not verified execution. The pipeline never reads `models.json`; Agent construction discovers
models live through the Harness in the actual environment and reports discovery
failure or an absent selected model. `/api/admin/checks` returns only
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

# LibView backend

FastAPI backend for LibView with read-only monitoring and explicit
administration. It imports the installed `openlibr` package, binds one existing
`config.json`, and never creates or writes the configuration, state, logs,
library JSONL or library Git repository while observing. Explicit administration
endpoints can create the default configuration and initialize/reset the bound
knowledge library; they reuse OpenLibr's Config, RunLog and KnowledgeLibrary
locks and validation.

## Backend structure

`libview.admin.AdminService` is the only administration public surface. Its
package keeps the responsibilities bounded:

- `service.py` orchestrates the public methods and nothing else;
- `binding.py` reads the monitor-bound configuration and invalidates its caches;
- `settings.py` projects redacted settings and retained run-state facts;
- `configuration.py` validates patches and performs create/save;
- `harnesses.py` owns Harness settings, assembly, protected resources and model
  catalog projection;
- `checks.py` composes static checks from `version.py` (`VersionProbe`,
  `PathProbe`) and the Harness contract;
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

The default bind address is `0.0.0.0` (all IPv4 interfaces). Open
`http://127.0.0.1:8765` locally or `http://SERVER_IP:8765` from another machine
that can reach the port. Use `--host 127.0.0.1` for loopback-only access.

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
- `/api/admin/settings`, `/api/admin/checks`, `/api/admin/models?harness=<name>`

Explicit administration endpoints:

- `PUT /api/admin/settings` with `{revision, patch}`
- `POST /api/admin/config` with `{revision: null}`
- `POST /api/admin/library/initialize` with `{revision}`
- `POST /api/admin/library/reset` with `{revision, confirmation}`

Administration writes require `Content-Type: application/json` and same-origin
`Origin`/`Sec-Fetch-Site`; cross-origin writes return 403. `GET /api/admin/settings`
never creates a configuration. All `environment.*.*` values and credential-like
fields are redacted; native configuration, authentication material and stderr are
never returned. Writes take the same configuration, run-state and library locks as
the CLI and return 409 for an active run, a retained checkpoint, a stale
revision, or a busy lock. After a successful save or library lifecycle operation
the monitor switches to the new source and drops old snapshot, graph, HEAD and
history caches.

Configuration ownership: `defaultHarness` is only the product selection and
`harnesses.<name>` holds adapter-private settings, while `executionEnvironment`
and `environment.*` describe the reusable execution system and `logging`, the
library path and run state are OpenLibr business settings. `agent`,
`promptMode` and `permissions` are adapter wiring and permissions, not
application role selection; the normal form no longer sends them, but existing
values are preserved. Harness writes accept only the selected registered
Harness configSchema transport options; independently mapped options such as
`database`, `alwaysOnFile`, `workDirectory` and `environment`
remain on their dedicated paths/environment mappings. Editable `paths.*` keys
and config-path detection come from each adapter's `pathSettings()` /
`configPathSettings()`, so LibView never hard-codes a product. Checks, save
validation, model discovery and protected config/database/auth resources are
all driven by the Harness contract (`requiredSettings`, `validate(cfg)`,
`prerequisitePaths`, `protectedPaths`, `supportedVersion`, `formatModel`);
product configuration preparation goes through `Harness.prepare`, which is not
an Agent construction path and does not perform static validation.
`validate` is the base-class, non-overridable static validation entry; it
dispatches product rules through `cfg.harness.impl` (including the protected
`_validateFixedConfig` hook for gateway/transport rules), is invoked by
`AgentConfigBuilder.build()` and automatically during construction, and must
not request models.
`HarnessSettings.validateValues` returns the validated static AgentConfig for
version/environment checks (not an Agent and not a new protocol), and
VersionProbe uses the same root+harness PATH environment instead of the host
PATH. `protectedPaths` receives the
complete assembly environment (root common plus the harness-scoped values), and
adapter preparation or validation failures become check `unavailable` entries
and rejected saves instead of silently skipping protection. An adapter joins by
defining a `Harness` subclass; the application boundary's explicit
`HarnessProducts` map binds the configured `defaultHarness` to an imported
concrete class for the builder. Harness itself exposes no product catalog or
registry, and construction uses that class directly rather than a name lookup,
so no LibView product branch is needed. A configured harness with an empty
catalog returns `available=false` instead of inventing capabilities. Top-level `writable`/`blockedReason` describe
only the configuration file (including active-run, checkpoint and directory
permission blocks); `library.writable`/`blockedReason` describe library
operations and inherit those global blocks. A missing or unsafe library does
not block runtime settings or safe library-path repair, and path validation
runs only when the patch touches `paths.library` or an adapter-declared
`paths.*` key.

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

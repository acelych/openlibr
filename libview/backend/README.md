# LibView backend

Read-only FastAPI backend for LibView. It imports the installed `openlibr`
package, binds one existing `config.json`, and never creates or writes the
configuration, state, logs, library JSONL or library Git repository.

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

All endpoints are read-only `GET` JSON endpoints:

- `/api/overview`
- `/api/runs`, `/api/runs/{runId}`
- `/api/changes?snapshot=ID&basis=iteration|working`
- `/api/graph?snapshot=ID` or `?version=COMMIT`
- `/api/resources/{id}?snapshot=ID` or `?version=COMMIT`
- `/api/history`, `/api/commits/{hash}`
- `/api/network`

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

# `agentx doctor`

Diagnose your environment before (or after) generating a project. Most first-run
failures are environment problems — no `uv`, an unset provider key, Ollama not
running, `npx` missing for an MCP server — and `doctor` prints exactly what's
wrong and the one-line fix.

```bash
agentx doctor
```

Environment checks always run; project-specific checks run when an `agentx.json`
is found (in the given `--project` dir or the cwd). Exits `1` if any error-level
finding is present (warnings alone still exit `0`), mirroring `agentx validate`.

## What it checks

| Check | Level on failure | Fix it prints |
|---|---|---|
| **python** | error | Python must be `>=3.10,<3.15` |
| **uv** | error | `uv` install one-liner |
| **provider key** | error | which env var(s) the project's provider needs (local providers like Ollama need none) |
| **venv** | warning | `uv sync` |
| **ollama** | error | `ollama serve` (only when the provider is Ollama; probes `OLLAMA_BASE_URL`) |
| **mcp (npx)** | warning | install Node.js (only when `mcp_servers.json` uses `npx`) |
| **persistence** | warning | sqlite checkpoint dir must be writable / set the Postgres URL |

## Options

| Flag | Description |
|---|---|
| `-p, --project PATH` | Project dir (default: cwd; auto-detects `agentx.json`) |
| `--json` | Print findings as JSON (for CI/tooling) |

## Examples

```bash
agentx doctor                       # check cwd + environment
agentx doctor -p ./my-bot           # check a specific project
agentx doctor --json | jq .ok       # machine-readable, for a CI gate
```

Example output for a freshly generated project whose key isn't set yet:

```text
✓ python        Python 3.12
✓ uv            uv is on PATH
✓ project       found agentx.json for 'my-bot'
✗ provider key  OpenAI missing OPENAI_API_KEY
                → Set OPENAI_API_KEY in .env (or export it) — see `agentx providers`.
! venv          no .venv in the project
                → Create it and install deps:  uv sync
```

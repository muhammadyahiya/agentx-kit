# Azure identity bootstrap

Going from *"I just created an Azure subscription"* to *"here's a securely-scoped,
least-privilege identity my agent can use"* is normally a manual,
click-through-the-portal, copy-paste-values-into-a-`.env` chore. `agentx azure
bootstrap` makes it one command — and, crucially, an **agent-callable primitive**.

It sits at the bottom of the "zero-to-prod" orchestration stack:

| Layer | Tool |
| --- | --- |
| Orchestration | `agentx-kit` supervisor / sequential agents |
| Azure resource access | Azure MCP Server (via `agentx mcp`) |
| Infra-as-code execution | `azd` + Bicep / Terraform |
| **Identity bootstrap** | **`agentx azure bootstrap` — this page** |
| Visualization | `optimumai` circuit DAG of what got provisioned |

## What it does

1. **Verifies** you already ran `az login`. Login itself is interactive and is
   **never** automated — the bootstrap only confirms it succeeded and reads your
   tenant from the token.
2. **Creates** a dedicated resource group (`rg-<project>`).
3. **Creates** an Entra ID app registration + service principal (via Microsoft
   Graph's REST API directly — no heavyweight SDK).
4. **Assigns** a least-privilege role (`Contributor` by default) **scoped to that
   resource group**. `Owner`, `User Access Administrator`, and any
   subscription-wide or management-group scope are **refused** by
   [`agentx.azure.guardrails`](#guardrails) before any Azure call is made.
5. **Emits** a credential:
   - **`federated`** (default) — an OIDC federated credential for CI/CD. The
     passwordless, preferred path. No secret ever exists.
   - **`secret`** — a client secret for local dev, with an explicit expiry and a
     printed warning. Written straight to `.env`, never to a log line.
6. **Writes** a `.env` your agent can consume — and, with `--azd-env`, an
   `azd`-shaped `.azure/<name>/.env` too (see [azd integration](#azd-integration)).

## Install

```bash
pip install "agentx-kit[azure-bootstrap]"
# optional: optimumai-powered provisioning DAG
pip install "agentx-kit[azure-bootstrap-viz]"
```

## CLI

Plan first — this is a dry run that runs the guardrails and touches nothing:

```bash
agentx azure whoami          # verify az login, print tenant / identity
agentx azure bootstrap claims-ai \
  --subscription $AZURE_SUBSCRIPTION_ID \
  --github-repo my-org/claims-ai
```

Then provision for real:

```bash
agentx azure bootstrap claims-ai \
  --subscription $AZURE_SUBSCRIPTION_ID \
  --github-repo my-org/claims-ai \
  --execute --env-out .env --viz provisioned.html
```

Local-dev secret instead of OIDC:

```bash
agentx azure bootstrap claims-ai -s $AZURE_SUBSCRIPTION_ID --mode secret --execute
```

Tear it down:

```bash
agentx azure bootstrap-destroy claims-ai --app-object-id <id> --delete-rg
```

### Options

| Flag | Meaning |
| --- | --- |
| `--role` | Role to assign (RG-scoped). `Owner` / `User Access Administrator` are refused. |
| `--mode` | `federated` (OIDC, CI/CD) or `secret` (local dev). |
| `--github-repo` | `owner/repo` — required for federated mode. |
| `--github-entity` | OIDC subject scope: `branch` (default), `tag`, `pull_request`, or `environment`. |
| `--github-branch` | Branch/tag name for the `branch`/`tag` subject. |
| `--github-environment` | Environment name (with `--github-entity environment`). |
| `--github-subject` | Full OIDC subject override, used verbatim (non-GitHub issuers / unusual claims). |
| `--execute` | Actually provision. Omit for a plan-only dry run. |
| `--env-out` | Where to write the identity `.env` (won't clobber without `--overwrite`). |
| `--azd-env` | Also write `.azure/<name>/.env` for `azd` (federated mode only — see below). |
| `--project-root` | Where `.azure/` goes for `--azd-env` (default: cwd). |
| `--viz` | Also write an HTML dependency DAG of what was provisioned. |

### OIDC subject shapes

`--github-entity` picks the subject GitHub Actions must present for the
federated credential to trust it:

| Entity | Subject | Trusts |
| --- | --- | --- |
| `branch` (default) | `repo:<owner/repo>:ref:refs/heads/<branch>` | pushes to a branch |
| `tag` | `repo:<owner/repo>:ref:refs/tags/<tag>` | a release tag |
| `pull_request` | `repo:<owner/repo>:pull_request` | PR workflows |
| `environment` | `repo:<owner/repo>:environment:<name>` | a deployment environment |

Use `--github-subject` to pass a subject verbatim (e.g. a GitLab / non-GitHub
issuer, or a claim shape not covered above).

## azd integration

`--azd-env <name>` writes the identity in the exact layout `azd env new`
itself creates:

```
.azure/
  config.json          # {"defaultEnvironment": "<name>"} — set only if unset
  <name>/
    .env                # AZURE_ENV_NAME, AZURE_LOCATION, AZURE_SUBSCRIPTION_ID,
                         # AZURE_RESOURCE_GROUP, AZURE_TENANT_ID, AZURE_CLIENT_ID
```

`azd provision` / `azd up` picks this up without re-prompting for subscription
or location, and a CI job authenticates as the bootstrapped identity
non-interactively:

```bash
azd auth login --client-id $AZURE_CLIENT_ID \
  --federated-credential-provider github --tenant-id $AZURE_TENANT_ID
```

```bash
agentx azure bootstrap claims-ai \
  --subscription $AZURE_SUBSCRIPTION_ID --github-repo my-org/claims-ai \
  --execute --azd-env dev --project-root ./claims-ai-infra
```

**`--azd-env` refuses `--mode secret`** — azd's own guidance is that its `.env`
files are plain text and must never hold secrets (they get shared, copied, and
occasionally committed by accident). Use federated mode for anything azd will
read; a secret-mode identity can still get a plain, non-azd `.env` via
`--env-out` / `write_env()`.

`defaultEnvironment` in `.azure/config.json` is only set if that key doesn't
already exist, so bootstrapping a second environment (`staging`, `prod`, …)
into the same project never silently switches which one `azd` treats as
default.

## Python API

```python
from agentx.azure.bootstrap import IdentityBootstrap

boot = IdentityBootstrap(
    "claims-ai",
    subscription_id="…",
    github_repo="my-org/claims-ai",   # federated (OIDC) mode
)
boot.verify_login()                    # confirms `az login`
plan = boot.plan()                     # guardrail-checked dry run, no side effects
result = boot.run(execute=True)        # provision
boot.write_env(result, ".env")         # secret (if any) goes here, never to a log
boot.write_azd_env(result, "dev")      # .azure/dev/.env for `azd` (federated mode only)
```

The Azure SDK clients and the Graph client are injectable, so `plan()`,
the guardrails, and `.env` emission are fully unit-testable without any live
Azure or `azure-*` extra installed.

## Guardrails

`agentx.azure.guardrails` is the single place least-privilege is enforced:

- **Scope must be a resource group** — never a whole subscription, never a
  management group.
- **Role must not be ownership/RBAC-granting** — `Owner` and `User Access
  Administrator` let a principal grant *itself* more access, defeating the
  scoping. `Contributor` (the default) can manage resources but not hand out
  roles.

Both raise `RiskyOperationError`, and `plan()` runs them first — so an
over-privileged request is refused before anything is provisioned. Pass `--role`
explicitly only after you've reviewed the trade-off.

## Visualization (optimumai)

With `--viz out.html` (or `agentx.azure._viz.render(result, "html", out)`), the
provisioning run is rendered as a dependency DAG — subscription → resource group
→ app registration → service principal → role assignment → credential → `.env`.
When `optimumai` is installed the graph is handed to its `optimumai.circuit`
renderer (the same "electrical circuit" view it draws computation graphs with);
otherwise a self-contained Mermaid HTML file is written. Mermaid and Graphviz DOT
strings are also available via `render(result, "mermaid")` / `render(result, "dot")`.

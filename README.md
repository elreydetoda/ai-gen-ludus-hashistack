# Ludus 2.x HashiStack Lab

This repository deploys a twelve-VM Ludus lab with three Consul servers, three
Vault servers, three server-only Nomad 2.0.4 servers, two dedicated Nomad
clients, and a separate BloodHound CE server. Local roles are uploaded through
the Ludus `/api/v2` API by `scripts/apply_ludus_hashistack_lab.py`.

Important files:

- `range-config.hashistack-cluster.yml`: combined Ludus range definition
- `scripts/render_hashistack_lab.py`: render fixture overrides without applying
- `scripts/apply_ludus_hashistack_lab.py`: v2 role/config upload, deployment,
  cursor-log monitoring, and status
- `examples/workload-identity`: canonical Nomad workload-identity fixtures
- `Architecture.md`: topology and cross-service trust flow
- `decisions.md`: implementation and security decisions

## Default fixtures

Every fixture set is enabled in committed defaults:

- Consul/Vault sample data
- `hello-world`
- `workload-identity-service`, `workload-identity-consumer`, and
  `workload-identity-consumer-all`
- `hashistack-api`, `hashistack-payments`, and `hashistack-ops`

The three HashiStack services register healthy Consul services and obtain their
Vault secrets dynamically with Nomad 2.0 workload identities. No static Vault
workload token is injected. Placement is deterministic:

| Job | Client | Port / pool |
|---|---|---|
| `hashistack-api` | `nomad-cli1` (`.14`) | `18080` |
| `hashistack-payments` | `nomad-cli2` (`.15`) | `18081` |
| `hashistack-ops` | `nomad-cli2` (`.15`) | `18082` |
| `workload-identity-service` | `nomad-cli1` | `default` pool |
| both identity consumers | `nomad-cli2` | `default` / `all` pools |

`hello-world` is eligible for either dedicated client.

## Vault API client model

Vault listens on HTTPS port `8200` and clients must validate the lab Vault CA.
The listener intentionally does not require client certificates. Nomad tasks
exchange their workload-identity JWTs for renewable, task-scoped Vault ACL
tokens; independently managed applications outside Nomad must authenticate
with a Vault auth method suitable for their platform. In both cases, Vault ACL
policies—not possession of a lab-issued client certificate—authorize KV and
other API operations.

For a token-authenticated request, supply the CA and token only:

```bash
curl --silent --show-error --fail \
  --cacert /path/to/vault-ca.pem \
  --header "X-Vault-Token: $VAULT_TOKEN" \
  "https://<vault-server>:8200/v1/lab-secrets/data/<path>"
```

Do not use `--insecure`; server certificate validation remains required.

After Consul's Nomad JWT auth method is ready, the three workload-identity jobs
also register portless, catalog-only Consul services under their job names.
Their `workload-identity`, named-identity, and node-pool tags make them visible
through `/v1/catalog/services` without implying that the sleeping fixture tasks
provide network endpoints. Registration uses short-lived Consul service
identities minted from the jobs' Nomad workload JWTs.

## Apply with Ludus 2.x

Python must run through `uv` with the repository-local cache. Supply the API
key only in the process environment:

```powershell
$env:LUDUS_API_KEY='<your-ludus-api-key>'
$env:UV_CACHE_DIR = Join-Path $PWD.Path '.uv-cache'
uv run --no-project -- python scripts\apply_ludus_hashistack_lab.py --deploy --wait --status
```

The default server is `https://127.0.0.1:8080`; the script adds `/api/v2`
exactly once and refuses to mutate a server that does not report Ludus 2.x. To
target a non-default range, set `LUDUS_RANGE_ID` or pass `--range-id`; the CLI
value wins.

The BloodHound dependency is pinned to
`badsectorlabs.ludus_bloodhound_ce` 1.2.1. The apply script downloads its
upstream release archive when absent, verifies the committed SHA-256, repacks
it under the Ludus role name, and uploads it through the same v2 role endpoint.

The script uploads role archives and the rendered range config on every run.
`--deploy` starts deployment, `--wait` follows cursor-based incremental logs to
a terminal state, and `--status` prints the final range record and log tail. A
failed terminal deployment exits nonzero.

To reattach to an existing deployment without uploading anything, use
`--monitor-only --wait --status`.

Render without contacting Ludus:

```powershell
$env:UV_CACHE_DIR = Join-Path $PWD.Path '.uv-cache'
uv run --no-project -- python scripts\render_hashistack_lab.py
```

## Fixture controls

Precedence is CLI override, then explicitly set environment variable, then the
committed YAML default. Accepted environment booleans are `1/0`,
`true/false`, `yes/no`, and `on/off`; other values fail fast.

| Fixture set | Environment | CLI disable |
|---|---|---|
| sample data | `HASHISTACK_SEED_SAMPLE_DATA` | `--disable-sample-data` |
| HashiStack services | `HASHISTACK_DEPLOY_NOMAD_DEMO` | `--disable-hashistack-workloads` |
| hello-world | `NOMAD_DEPLOY_HELLO_WORLD` | `--disable-hello-world` |
| workload identity examples | `NOMAD_DEPLOY_WORKLOAD_IDENTITY_DEMO` | `--disable-workload-identity` |

Each disable flag has a matching `--enable-*` flag. The legacy
`--disable-nomad-demo`/`--enable-nomad-demo` spellings remain aliases for the
three HashiStack services, not for all fixtures. Disabling sample data also
disables those secret-dependent services; hello-world and the canonical
identity examples remain independent.

## Post-deployment checks

On the Nomad bootstrap server:

```bash
source /etc/profile.d/nomad.sh
export NOMAD_TOKEN="$(cat /etc/nomad.d/bootstrap.token)"
nomad server members
nomad node status
nomad node pool list
nomad job status hello-world
nomad job status workload-identity-service
nomad job status hashistack-api
```

On the Consul and Vault bootstrap servers, use their local observer paths for
routine inspection; bootstrap/root tokens are reserved for administration.

```bash
# Consul
source /etc/profile.d/consul.sh
consul members
consul operator raft list-peers

# Supply a read-only Consul token; the three workload-identity names appear
# beside the HashiStack services.
export CONSUL_HTTP_TOKEN='<observer-or-task-token>'
curl --silent --show-error --fail \
  --cacert "$CONSUL_CACERT" \
  --cert "$CONSUL_CLIENT_CERT" \
  --key "$CONSUL_CLIENT_KEY" \
  --resolve "$CONSUL_TLS_SERVER_NAME:8501:127.0.0.1" \
  -H "X-Consul-Token: $CONSUL_HTTP_TOKEN" \
  "https://$CONSUL_TLS_SERVER_NAME:8501/v1/catalog/services" | jq

# Vault
source /etc/profile.d/vault.sh
vault status
vault operator raft list-peers
```

The sample service endpoints are
`10.<range>.50.14:18080`, `10.<range>.50.15:18081`, and
`10.<range>.50.15:18082`. BloodHound CE listens at
`10.<range>.50.41:8080`.

# Architecture

## Topology

The lab builds twelve Debian 12 VMs on VLAN 50:

- Nomad servers: `.11`, `.12`, `.13`
- Nomad clients: `nomad-cli1` `.14`, `nomad-cli2` `.15`
- Consul servers: `.21`, `.22`, `.23`
- Vault servers: `.31`, `.32`, `.33`
- BloodHound CE: `.41`

All names retain the `{{ range_id }}` prefix. Nomad servers are server-only;
both dedicated clients run local Consul clients. In Ludus host order the two
clients precede `nomad-srv1`, whose final bootstrap/integration role therefore
runs only after both worker nodes exist.

## Service model

Consul is a three-server Raft cluster with TLS, gossip encryption, deny-by-
default ACLs, per-node agent tokens, telemetry, and local client agents on all
five Nomad nodes. Vault is a three-server integrated-Raft cluster with HTTPS,
Shamir init/unseal, file audit, scoped policies, and operator/read-only paths.
Nomad is a three-server Raft cluster plus exactly two eligible clients, pinned
to package `2.0.4-1`, with TLS, ACLs, RPC verification, hostname verification,
telemetry, and diagnostic checks. BloodHound CE remains isolated on its own VM.

## Consul workload trust

Static Consul tokens remain only where agents need control-plane credentials.
Service and task authentication use Nomad workload identities:

1. Nomad servers expose signed workload JWTs with audience `consul.io`.
2. Consul's `nomad-workloads` JWT auth method trusts Nomad's HTTPS JWKS endpoint
   and the Nomad CA.
3. A service binding rule maps the `nomad_service` claim to a dynamic Consul
   service identity, allowing only that service's registration.
4. A separate task rule maps task identities to a read-only policy.
5. Nomad jobs request explicit service/task identities; Consul issues short-
   lived credentials instead of receiving a shared workload token.

Consul's own HTTPS API remains TLS- and ACL-protected. Its JWT JWKS fetcher
cannot present a client certificate, so the Nomad server HTTP listener does not
require client certificates; Nomad ACL authorization still protects API calls.

## Vault workload trust

The HashiStack services do not use compatibility-era static workload tokens:

1. Nomad gives each task a default JWT with audience `vault.io`.
2. Vault's `jwt-nomad` auth backend verifies that JWT against Nomad's JWKS over
   TLS using the Nomad CA.
3. One least-privilege Vault role per service binds the exact `nomad_namespace`,
   `nomad_job_id`, and `nomad_task` claims.
4. Each role grants only its shared, job, and task KV read policy.
5. Nomad exchanges the workload JWT at allocation time for a renewable,
   task-scoped Vault ACL token. Nomad templates use that token for the fixture
   values, and direct API consumers may use the same dynamically issued token.

The Vault API uses server-authenticated TLS and does not require client
certificates (`tls_require_and_verify_client_cert = false`). Nomad agents
receive the Vault CA for server verification; workload identity and Vault ACL
policies authenticate and authorize their API operations. Independently
managed applications outside the Nomad cluster can use an auth method suitable
for their platform and do not need a certificate issued by the lab's CA.
Vault never uses Consul as storage. Address and cluster-name redaction remain
enabled. Version redaction is disabled because Nomad clients fingerprint
`/sys/seal-status` and require a non-empty `attr.vault.version` before they can
schedule any task containing a `vault` block. Consequently, the Vault version
is visible to any caller that can reach that endpoint; no secret data is
returned without an authorized Vault token.

## Fixtures and placement

The reference fixture set supplies `hello-world`, three named-identity jobs,
two job-associated read-only ACL policies, a synthetic Nomad Variable, and the
built-in `default`/`all` pool examples. Its canonical source bytes are stored in
`examples/workload-identity` and copied unchanged into the generated server
role archive.

The final integration role preserves those canonical files and, only after the
Consul JWT auth method and binding rules validate, updates the same three Nomad
job IDs with portless Consul service registrations. Each registration receives
a service-scoped token through its Nomad workload identity and appears in the
Consul catalog under the job name. The `catalog-only` tag explicitly separates
these sleeping identity demonstrations from network-serving applications.

The HashiStack services keep fixed ports and secret paths. `hashistack-api` is
constrained to client 1; payments and ops are constrained to client 2. The
identity service targets client 1 while both consumers target client 2. The
integration role validates allocation placement, health checks, exact Vault
claim bindings, dynamic Consul credentials, and Vault JWT audit activity.

## PKI and network

Consul, Vault, and Nomad keep separate private CAs. This makes each trust bridge
explicit and prevents an unrelated product certificate from becoming a shared
root of trust. Vault's CA authenticates its HTTPS servers, while Vault auth
methods and ACL tokens authenticate API clients. TLS protects HTTP and RPC
traffic; Consul mTLS and Nomad RPC client/server and hostname verification
remain enabled.

The necessary exception is limited to the Nomad server HTTP listener:
`verify_https_client = false`. Consul and Vault must retrieve Nomad JWKS and
their fetchers cannot supply a Nomad client certificate. TLS server
authentication and Nomad ACLs remain enabled, and Nomad RPC mTLS is unchanged.

Vault separately sets `tls_require_and_verify_client_cert = false` on its API
listener so external and Nomad-scheduled applications can use token-authenticated
HTTPS without distributing the lab CA's client certificates. Vault TLS server
verification, workload-identity JWT validation, and deny-by-default secret
policies remain required.

The single VLAN retains `inter_vlan_default: REJECT`, external access stays
enabled for package installation, and `10.42.0.0/16` remains blocked. Important
ports are Consul `8300`, `8301`, `8501`, `8503`, `8600`; Vault `8200`, `8201`;
Nomad `4646`, `4647`, `4648`; and BloodHound CE `8080`.

## Operational credentials

Bootstrap/root tokens and private keys stay on their designated hosts with
restricted modes. Consul, Vault, and Nomad retain lower-privilege observer or
read-only operator paths. The apply script accepts the Ludus API key only from
`LUDUS_API_KEY`, redacts credential-like API/log output, and never calls the key
reset endpoint.

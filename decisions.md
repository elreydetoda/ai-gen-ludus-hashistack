# Decisions

## Ludus API v2 only

Decision: use one Ludus server origin and `/api/v2` exclusively, with the API
key accepted only through `LUDUS_API_KEY`.

Reasoning: Ludus 2.x has a single API origin and explicit contracts for
multipart role/config uploads, JSON deployment options, optional `rangeID`, and
cursor-based logs. Supporting the old split user-server model would obscure
contract failures and risk sending credentials to the wrong endpoint. The
script verifies the reported major version before any upload.

## Nomad 2.0.4 topology

Decision: pin `2.0.4-1`, keep three server-only servers, and use two dedicated
clients with Consul clients installed.

Reasoning: a three-server quorum keeps control-plane work separate from
allocations, while two workers permit deterministic placement and the reference
readiness checks. Client 1 remains `.14`; client 2 uses `.15`. Both appear
before the bootstrap/integration server in Ludus execution order.

## External BloodHound role

Decision: pin `badsectorlabs.ludus_bloodhound_ce` to 1.2.1 and have the local
apply script checksum, repackage, and upload that role before the range config.

Reasoning: Ludus roles are user-scoped in 2.x, so a previous server-side role
installation cannot be assumed. A pinned SHA-256 preserves supply-chain and
repeatability guarantees without copying an upstream role into this repository.

## Modern Consul authentication

Decision: retain static tokens only for Consul agent control-plane duties and
use Nomad workload identities for service/task authentication.

Reasoning: service identities can be minted from the `nomad_service` claim and
limited to one service registration. Task identities map to a separate read-
only policy. This avoids distributing a shared application token while keeping
deny-by-default Consul ACLs.

## Modern Vault authentication

Decision: replace static per-workload token creation with Nomad workload JWT
exchange at the Vault `jwt-nomad` backend.

Reasoning: Nomad 2.0 supports native task workload identities. Exact namespace,
job, and task claim bindings plus one policy per service preserve the existing
shared/job/task secret model with shorter-lived credentials and no static task
token. Nomad renews the resulting task-scoped Vault ACL token; template-only
workloads can keep it private, while applications that need the Vault API can
consume it directly.

## Vault API client authentication

Decision: keep HTTPS and Vault CA verification enabled, but set
`tls_require_and_verify_client_cert = false` on the Vault API listener.

Reasoning: independently managed applications outside the Nomad cluster also
need Vault API access and cannot be provisioned with client certificates from
the lab's private CA. Vault auth methods issue ACL tokens that authenticate
clients, and scoped policies authorize each operation. Nomad tasks receive
their Vault tokens through workload-identity JWT exchange; external clients
must use an auth method appropriate to their platform. This avoids sharing a
lab-wide client private key while retaining TLS confidentiality, server
authentication, audit logging, and deny-by-default secret access. Consul mTLS
and Nomad RPC mTLS are not changed by this decision.

## Vault version fingerprint

Decision: retain Vault address and cluster-name redaction but disable only
listener version redaction.

Reasoning: Nomad clients query Vault's TLS-protected `/sys/seal-status` and
populate `attr.vault.version` from its version field. Nomad automatically adds
the constraint `attr.vault.version >= 0.6.1` to every task with a `vault`
block, so an empty redacted version makes all such workloads unschedulable.
The version is therefore visible to callers that can reach the listener. TLS
still authenticates the Vault server, while Vault ACLs and secret-path policies
protect authenticated API operations and secret data.

## Nomad HTTP client-certificate exception

Decision: keep Nomad TLS and ACLs enabled but set `verify_https_client = false`
only on the server HTTP listener.

Reasoning: Consul and Vault JWKS fetchers validate the Nomad server and CA but
cannot present a client certificate. ACLs still authorize protected HTTP API
operations, and RPC verification plus server hostname verification stay on.

## Reference fixture fidelity

Decision: store the canonical workload-identity sources under
`examples/workload-identity` and inject byte-identical copies into the server
role archive.

Reasoning: keeping canonical files visible and packaging exact bytes prevents
template drift. Runtime node IDs are supplied only when submitting jobs, so the
committed fixtures remain portable. The reference's ACL bootstrap recovery,
two-client checks, node targeting, `default`/`all` pool examples, Variable, and
failure diagnostics are retained.

## Fixture independence and defaults

Decision: enable all four fixture sets by default and expose an independent
control for sample data, HashiStack services, hello-world, and workload-
identity examples.

Reasoning: the default lab should prove all integrations immediately, but
operators must be able to isolate layers. CLI values override explicit
environment values, which override YAML. Invalid booleans and duplicate or
missing target settings fail before upload. HashiStack services depend on
sample secrets; the other Nomad fixtures do not.

## Workload-identity catalog visibility

Decision: register each of the three workload-identity jobs as a portless,
catalog-only Consul service after Consul's Nomad JWT trust is validated.

Reasoning: the reference jobs demonstrate Nomad identities and Variables rather
than network servers, so inventing listening ports or health endpoints would be
misleading. A portless registration makes each job discoverable in Consul while
an explicit service workload identity exercises the same short-lived,
service-scoped authentication path as real services. Applying the integrated
jobspecs after the auth method exists avoids a first-deployment bootstrap race
and keeps the canonical reference assets byte-identical.

## Placement

Decision: place API on client 1, payments and ops on client 2, the identity
service on client 1, and both identity consumers on client 2.

Reasoning: deterministic distribution proves both clients are schedulable and
makes node-pool/identity assertions meaningful. Servers remain control-plane
only.

## Existing platform choices retained

The lab continues to use Debian 12, separate Consul/Vault/Nomad CAs, Vault
integrated Raft, Consul client agents on Nomad nodes, official signed HashiCorp
packages, telemetry, gossip encryption, file auditing, systemd hardening,
least-privilege observer paths, and a dedicated BloodHound CE VM. The final
integration role remains on the Nomad bootstrap server so all three products
can become healthy independently before cross-service trust and fixtures are
applied.

# Workload Identity Fixture

These standalone files deploy three offline `exec` tasks to two operator-selected
Nomad clients. The two consumer tasks receive named workload identities whose
task-associated policies grant read-only access to the synthetic Nomad Variable
at `default/examples/workload-identity`. The baseline service identity has no
additional policy.

The jobs retain runtime variables for node ID, node pool, namespace, region, and
datacenter. No cluster-specific IDs, names, certificates, or addresses are
stored in these files.

## Prerequisites

- an existing secured Nomad cluster with TLS and ACLs enabled
- two ready clients in the built-in `default` node pool
- a trusted operator shell configured with `NOMAD_ADDR`, `NOMAD_CACERT`,
  `NOMAD_CLIENT_CERT`, `NOMAD_CLIENT_KEY`, and `NOMAD_TLS_SERVER_NAME`
- a Nomad ACL management token supplied through `NOMAD_TOKEN`
- Bash and `jq`

Run the following commands from this directory. They discover full current node
IDs at runtime and select the first two ready clients in name order:

```bash
mapfile -t READY_NODE_IDS < <(
  nomad node status -json |
    jq -r '[.[] | select(.Status == "ready" and .NodePool == "default")] | sort_by(.Name) | .[].ID'
)

if [ "${#READY_NODE_IDS[@]}" -lt 2 ]; then
  echo "two ready clients in the default pool are required" >&2
  exit 1
fi

export SERVICE_NODE_ID="${READY_NODE_IDS[0]}"
export CONSUMER_NODE_ID="${READY_NODE_IDS[1]}"
```

## Deploy

Submit all three jobs with runtime values rather than hardcoded identifiers:

```bash
nomad job run -detach \
  -var="target_node_id=${SERVICE_NODE_ID}" \
  -var="target_node_pool=default" \
  service.nomad.hcl

nomad job run -detach \
  -var="target_node_id=${CONSUMER_NODE_ID}" \
  -var="target_node_pool=default" \
  consumer.nomad.hcl

nomad job run -detach \
  -var="target_node_id=${CONSUMER_NODE_ID}" \
  -var="target_node_pool=all" \
  consumer-all.nomad.hcl
```

Create both task-associated policies from the shared read-only policy file:

```bash
nomad acl policy apply \
  -namespace default \
  -job workload-identity-consumer \
  -group service \
  -task consumer \
  workload-identity-variable-access \
  variable-policy.hcl

nomad acl policy apply \
  -namespace default \
  -job workload-identity-consumer-all \
  -group service \
  -task consumer \
  workload-identity-all-variable-access \
  variable-policy.hcl
```

Create or replace the synthetic Variable:

```bash
nomad var put -force @variable.json
```

The built-in `all` pool is a job-only scheduling view that includes every
client. Never delete or attempt to modify either built-in pool, `default` or
`all`.

## Verify

Confirm that each job has one running allocation on the selected full node ID:

```bash
nomad job allocs -json workload-identity-service |
  jq --arg node "$SERVICE_NODE_ID" -e 'length == 1 and all(.[]; .ClientStatus == "running" and .NodeID == $node)'

for job in workload-identity-consumer workload-identity-consumer-all; do
  nomad job allocs -json "$job" |
    jq --arg node "$CONSUMER_NODE_ID" -e 'length == 1 and all(.[]; .ClientStatus == "running" and .NodeID == $node)'
done

for job in workload-identity-service workload-identity-consumer workload-identity-consumer-all; do
  nomad job inspect "$job" | jq -r '.NodePool // .Job.NodePool'
done
nomad acl policy info workload-identity-variable-access
nomad acl policy info workload-identity-all-variable-access
nomad var get -namespace default examples/workload-identity
```

The pool output should be `default`, `default`, and `all`, in that order.

## Cleanup

```bash
nomad job stop -purge workload-identity-service
nomad job stop -purge workload-identity-consumer
nomad job stop -purge workload-identity-consumer-all
nomad acl policy delete workload-identity-variable-access
nomad acl policy delete workload-identity-all-variable-access
nomad var purge -namespace default examples/workload-identity

unset SERVICE_NODE_ID CONSUMER_NODE_ID READY_NODE_IDS
```

Cleanup removes only fixture-created jobs, policies, and the Variable. Do not
delete the built-in `default` or `all` node pools.

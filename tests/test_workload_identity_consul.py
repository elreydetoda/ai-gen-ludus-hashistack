from __future__ import annotations

import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULTS = ROOT / "ansible/roles/ludus_hashistack_integration/defaults/main.yml"
TASKS = ROOT / "ansible/roles/ludus_hashistack_integration/tasks/main.yml"
NOMAD_SERVER_TASKS = ROOT / "ansible/roles/ludus_nomad_server/tasks/main.yml"
CONSUL_BOOTSTRAP_TASKS = ROOT / "ansible/roles/ludus_consul_bootstrap/tasks/main.yml"
CONSUL_COMMON_TASKS = ROOT / "ansible/roles/ludus_consul_common/tasks/main.yml"
CONSUL_CLIENT_TASKS = ROOT / "ansible/roles/ludus_consul_client/tasks/main.yml"
CONSUL_TOKEN_RESTART_TASKS = (
    ROOT
    / "ansible/roles/ludus_consul_bootstrap/tasks"
    / "restart_consul_after_agent_token.yml"
)
TEMPLATE = (
    ROOT
    / "ansible/roles/ludus_hashistack_integration/templates"
    / "workload-identity-consul.nomad.hcl.j2"
)
CANONICAL_DIR = ROOT / "examples/workload-identity"


class WorkloadIdentityConsulIntegrationTests(unittest.TestCase):
    def test_catalog_service_map_has_all_three_unique_jobs(self) -> None:
        text = DEFAULTS.read_text(encoding="utf-8")
        names = re.findall(
            r"^\s+- job_name: (workload-identity-[a-z-]+)$", text, re.MULTILINE
        )
        self.assertEqual(
            sorted(names),
            [
                "workload-identity-consumer",
                "workload-identity-consumer-all",
                "workload-identity-service",
            ],
        )
        self.assertEqual(len(names), len(set(names)))

    def test_overlay_uses_consul_workload_service_identity(self) -> None:
        text = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('provider = "consul"', text)
        self.assertIn('aud = ["{{ nomad_consul_workload_audience }}"]', text)
        self.assertIn('"catalog-only"', text)
        self.assertNotIn("port =", text)

    def test_consul_trust_precedes_job_update_and_catalog_validation(self) -> None:
        text = TASKS.read_text(encoding="utf-8")
        trust = text.index("Validate the Consul workload-identity trust configuration")
        update = text.index(
            "Update workload-identity jobs with Consul catalog registrations"
        )
        catalog = text.index(
            "Validate workload-identity service instances in the Consul catalog"
        )
        catalog_end = text.index(
            "Create the Vault integration working directory",
            catalog,
        )
        catalog_task = text[catalog:catalog_end]
        self.assertLess(trust, update)
        self.assertLess(update, catalog)
        self.assertIn("/v1/catalog/services", catalog_task)
        self.assertIn("/v1/catalog/service/{{ item.service_name }}", catalog_task)
        self.assertIn("(.[0].ServicePort // 0) == 0", catalog_task)
        self.assertNotIn("/v1/health/service/", catalog_task)

    def test_canonical_reference_jobs_remain_unmodified(self) -> None:
        for filename in (
            "service.nomad.hcl",
            "consumer.nomad.hcl",
            "consumer-all.nomad.hcl",
        ):
            text = (CANONICAL_DIR / filename).read_text(encoding="utf-8")
            self.assertNotIn('provider = "consul"', text, filename)

    def test_allocation_waits_ignore_stopped_allocation_history(self) -> None:
        nomad_tasks = NOMAD_SERVER_TASKS.read_text(encoding="utf-8")
        integration_tasks = TASKS.read_text(encoding="utf-8")

        self.assertIn(
            "selectattr('DesiredStatus', 'equalto', 'run')",
            nomad_tasks,
        )
        self.assertIn(
            '[.[] | select(.DesiredStatus == "run")] as $active',
            nomad_tasks,
        )
        self.assertGreaterEqual(
            integration_tasks.count(
                '[.[] | select(.DesiredStatus == "run")] as $active'
            ),
            2,
        )
        self.assertNotIn(
            "nomad_workload_identity_allocation_wait.stdout | from_json | length",
            nomad_tasks,
        )

    def test_workload_identity_diagnostics_accept_nomad_2_job_shape(self) -> None:
        text = NOMAD_SERVER_TASKS.read_text(encoding="utf-8")

        self.assertIn('nomad job inspect -json "${job}"', text)
        self.assertIn("jq '(.Job // .) | {ID, Namespace", text)
        self.assertNotIn('nomad job status -json "${job}"', text)

    def test_consul_token_restart_is_async_validated_and_sanitized(self) -> None:
        bootstrap = CONSUL_BOOTSTRAP_TASKS.read_text(encoding="utf-8")
        restart = CONSUL_TOKEN_RESTART_TASKS.read_text(encoding="utf-8")

        self.assertIn(
            "include_tasks: restart_consul_after_agent_token.yml",
            bootstrap,
        )
        self.assertIn("runuser\n          - --user", restart)
        self.assertIn('- "{{ consul_user }}"', restart)
        self.assertIn("consul\n          - validate", restart)
        self.assertNotIn("become_user:", restart)
        self.assertIn("no_block: true", restart)
        self.assertIn("--property=InvocationID", restart)
        self.assertIn("systemctl is-active --quiet consul", restart)
        self.assertIn("journalctl", restart)
        self.assertIn("ansible_failed_task.name", restart)
        self.assertIn("ansible_failed_result.stderr", restart)
        self.assertIn("<redacted-uuid>", restart)

    def test_consul_token_bootstrap_preserves_service_account_access(self) -> None:
        bootstrap = CONSUL_BOOTSTRAP_TASKS.read_text(encoding="utf-8")
        common = CONSUL_COMMON_TASKS.read_text(encoding="utf-8")
        client = CONSUL_CLIENT_TASKS.read_text(encoding="utf-8")
        restart = CONSUL_TOKEN_RESTART_TASKS.read_text(encoding="utf-8")

        group_check = bootstrap.index(
            "Check whether the consul group exists on all Consul nodes"
        )
        config_start = bootstrap.index("Ensure Consul config directory exists")
        token_start = bootstrap.index("Ensure Consul token directory exists")
        token_end = bootstrap.index(
            "Check which Consul nodes are missing an agent token config"
        )
        config_directory = bootstrap[
            config_start:token_start
        ]
        token_directory = bootstrap[token_start:token_end]
        validation = restart[
            restart.index("Validate Consul configuration after installing") :
            restart.index("Clear any previous Consul systemd start-limit failure")
        ]

        self.assertLess(group_check, config_start)
        for directory_task in (config_directory, token_directory):
            self.assertIn('group: "{{ consul_target_group }}"', directory_task)
            self.assertIn("consul_group if", directory_task)
            self.assertIn("else 'root'", directory_task)
            self.assertIn('mode: "0750"', directory_task)
        self.assertIn("item.group | default(consul_group)", common)
        self.assertIn(
            "Fix ownership on bootstrap-created Consul token files",
            client,
        )
        self.assertIn('group: "{{ consul_group }}"', client)
        self.assertIn("runuser", validation)
        self.assertIn('"{{ consul_user }}"', validation)

    def test_consul_service_identity_proof_retries_with_redacted_output(self) -> None:
        text = TASKS.read_text(encoding="utf-8")
        start = text.index(
            "Prove Consul issued service-scoped tokens for workload-identity jobs"
        )
        proof = text[start:]

        self.assertIn("retries: 30", proof)
        self.assertIn("missing: ($expected - $issued)", proof)
        self.assertIn("Token IDs and SecretIDs are withheld", proof)
        self.assertNotIn(".SecretID", proof)


if __name__ == "__main__":
    unittest.main()

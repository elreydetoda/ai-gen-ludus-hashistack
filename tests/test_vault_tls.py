from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
VAULT_LISTENER = (
    ROOT / "ansible/roles/ludus_vault_server/templates/vault.hcl.j2"
)
NOMAD_VAULT_TEMPLATES = (
    ROOT / "ansible/roles/ludus_hashistack_integration/templates/nomad.hcl.j2",
    ROOT / "ansible/roles/ludus_nomad_server/templates/server.hcl.j2",
    ROOT / "ansible/roles/ludus_nomad_client/templates/client.hcl.j2",
)
INTEGRATION_TASKS = (
    ROOT / "ansible/roles/ludus_hashistack_integration/tasks/main.yml"
)
VAULT_SERVER_TASKS = ROOT / "ansible/roles/ludus_vault_server/tasks/main.yml"


class VaultTLSConfigurationTests(unittest.TestCase):
    def test_vault_keeps_server_tls_without_requiring_client_certificates(self) -> None:
        listener = VAULT_LISTENER.read_text(encoding="utf-8")

        self.assertIn("tls_disable                        = 0", listener)
        self.assertIn("tls_cert_file", listener)
        self.assertIn("tls_key_file", listener)
        self.assertIn(
            "tls_require_and_verify_client_cert = false",
            listener,
        )
        self.assertNotIn("tls_client_ca_file", listener)
        self.assertNotIn("leader_client_cert_file", listener)
        self.assertNotIn("leader_client_key_file", listener)

    def test_nomad_vault_clients_validate_only_the_vault_server(self) -> None:
        for template_path in NOMAD_VAULT_TEMPLATES:
            with self.subTest(template=template_path.name):
                template = template_path.read_text(encoding="utf-8")
                self.assertIn('ca_file               = "{{ nomad_vault_ca_file }}"', template)
                self.assertNotIn("nomad_vault_cert_file", template)
                self.assertNotIn("nomad_vault_key_file", template)

    def test_existing_nomad_nodes_remove_obsolete_vault_client_keys(self) -> None:
        tasks = INTEGRATION_TASKS.read_text(encoding="utf-8")

        self.assertIn(
            "Remove obsolete Vault mTLS client credentials from Nomad agents",
            tasks,
        )
        self.assertIn("/etc/nomad.d/tls/vault-client.pem", tasks)
        self.assertIn("/etc/nomad.d/tls/vault-client-key.pem", tasks)

    def test_vault_automation_does_not_set_client_certificate_environment(self) -> None:
        task_sources = (
            INTEGRATION_TASKS.read_text(encoding="utf-8"),
            VAULT_SERVER_TASKS.read_text(encoding="utf-8"),
        )

        for tasks in task_sources:
            self.assertNotIn("VAULT_CLIENT_CERT", tasks)
            self.assertNotIn("VAULT_CLIENT_KEY", tasks)

    def test_consul_and_nomad_transport_tls_remain_enabled(self) -> None:
        consul = (
            ROOT / "ansible/roles/ludus_consul_server/templates/server.hcl.j2"
        ).read_text(encoding="utf-8")
        nomad = NOMAD_VAULT_TEMPLATES[1].read_text(encoding="utf-8")

        self.assertIn("verify_incoming = true", consul)
        self.assertIn("verify_outgoing = true", consul)
        self.assertIn("rpc                    = true", nomad)
        self.assertIn("verify_server_hostname = true", nomad)


if __name__ == "__main__":
    unittest.main()

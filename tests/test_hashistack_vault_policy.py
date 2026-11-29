from pathlib import Path
import unittest


ROOT = Path(__file__).resolve().parents[1]
POLICY_TEMPLATE = (
    ROOT
    / "ansible/roles/ludus_hashistack_integration/templates"
    / "vault-policy-nomad-workloads.hcl.j2"
)


class HashiStackVaultPolicyTests(unittest.TestCase):
    def test_workloads_can_list_all_kv_v2_metadata(self) -> None:
        policy = POLICY_TEMPLATE.read_text(encoding="utf-8")

        self.assertIn(
            'path "{{ vault_sample_mount_path }}/metadata/*" {\n'
            '  capabilities = ["list"]\n'
            '}',
            policy,
        )
        self.assertEqual(policy.count('capabilities = ["read"]'), 3)
        self.assertNotIn('capabilities = ["read", "list"]', policy)


if __name__ == "__main__":
    unittest.main()

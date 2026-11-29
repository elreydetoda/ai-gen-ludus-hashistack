from __future__ import annotations

import importlib.util
import hashlib
import io
import json
import os
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[1]
MODULE_PATH = ROOT / "scripts" / "apply_ludus_hashistack_lab.py"
SPEC = importlib.util.spec_from_file_location("apply_ludus_hashistack_lab", MODULE_PATH)
assert SPEC and SPEC.loader
apply = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(apply)


class UrlTests(unittest.TestCase):
    def test_api_base_is_added_once(self) -> None:
        expected = "https://127.0.0.1:8080/api/v2/range"
        self.assertEqual(apply.api_url("https://127.0.0.1:8080", "/range"), expected)
        self.assertEqual(
            apply.api_url("https://127.0.0.1:8080/api/v2/", "/range"),
            expected,
        )

    def test_range_id_is_a_query_parameter(self) -> None:
        self.assertEqual(
            apply.api_url(
                "https://ludus.example:8080",
                "/range/logs",
                {"rangeID": "LAB_2", "cursor": 42},
            ),
            "https://ludus.example:8080/api/v2/range/logs?rangeID=LAB_2&cursor=42",
        )

    def test_non_api_path_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "origin without a path"):
            apply.normalize_server_origin("https://127.0.0.1:8080/legacy")


class MultipartTests(unittest.TestCase):
    def test_force_is_a_form_field(self) -> None:
        body, boundary = apply.multipart_file(
            "role.tar.gz",
            b"archive-bytes",
            "application/gzip",
            {"force": "true"},
        )
        self.assertIn(f"--{boundary}\r\n".encode(), body)
        self.assertIn(b'name="force"\r\n\r\ntrue\r\n', body)
        self.assertIn(b'filename="role.tar.gz"', body)
        self.assertIn(b"archive-bytes", body)
        self.assertTrue(body.endswith(f"--{boundary}--\r\n".encode()))


class FixtureControlTests(unittest.TestCase):
    def parser(self):
        return apply.build_parser()

    def test_cli_overrides_environment(self) -> None:
        args = self.parser().parse_args(["--disable-hello-world"])
        with mock.patch.dict(os.environ, {"NOMAD_DEPLOY_HELLO_WORLD": "true"}):
            values = apply.resolve_fixture_overrides(args)
        self.assertFalse(values["hello_world"])

    def test_environment_used_when_cli_unset(self) -> None:
        args = self.parser().parse_args([])
        with mock.patch.dict(
            os.environ,
            {"NOMAD_DEPLOY_WORKLOAD_IDENTITY_DEMO": "off"},
            clear=True,
        ):
            values = apply.resolve_fixture_overrides(args)
        self.assertFalse(values["workload_identity"])
        self.assertIsNone(values["hello_world"])

    def test_invalid_environment_boolean_is_rejected(self) -> None:
        args = self.parser().parse_args([])
        with mock.patch.dict(
            os.environ,
            {"HASHISTACK_DEPLOY_NOMAD_DEMO": "sometimes"},
            clear=True,
        ):
            with self.assertRaisesRegex(ValueError, "must be one of"):
                apply.resolve_fixture_overrides(args)

    def test_committed_defaults_enable_all_fixture_sets(self) -> None:
        rendered = apply.render_config(
            {
                "sample_data": None,
                "hashistack_workloads": None,
                "hello_world": None,
                "workload_identity": None,
            }
        ).decode()
        for key in (
            "hashistack_seed_sample_data",
            "consul_enable_sample_data",
            "vault_seed_sample_data",
            "hashistack_deploy_sample_workloads",
            "nomad_deploy_demo_job",
            "nomad_deploy_workload_identity_demo",
        ):
            self.assertTrue(apply.config_bool(rendered, key), key)

    def test_disabling_sample_data_only_cascades_to_hashistack_services(self) -> None:
        rendered = apply.render_config(
            {
                "sample_data": False,
                "hashistack_workloads": True,
                "hello_world": True,
                "workload_identity": True,
            }
        ).decode()
        self.assertFalse(apply.config_bool(rendered, "hashistack_seed_sample_data"))
        self.assertFalse(apply.config_bool(rendered, "hashistack_deploy_sample_workloads"))
        self.assertTrue(apply.config_bool(rendered, "nomad_deploy_demo_job"))
        self.assertTrue(
            apply.config_bool(rendered, "nomad_deploy_workload_identity_demo")
        )

    def test_missing_and_duplicate_boolean_targets_are_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "found 0"):
            apply.apply_bool_override("other: true\n", "target", False)
        with self.assertRaisesRegex(ValueError, "found 2"):
            apply.apply_bool_override("target: true\ntarget: false\n", "target", False)

    def test_monitor_only_is_available_for_read_only_reattachment(self) -> None:
        args = self.parser().parse_args(["--monitor-only", "--wait", "--status"])
        self.assertTrue(args.monitor_only)
        self.assertTrue(args.wait)
        self.assertTrue(args.status)


class ApiContractTests(unittest.TestCase):
    def test_deploy_posts_json_options_and_range_id(self) -> None:
        with mock.patch.object(apply, "request", return_value='{"result":"ok"}') as request:
            apply.deploy("https://127.0.0.1:8080", "secret", "LAB")
        _, kwargs = request.call_args
        self.assertEqual(kwargs["method"], "POST")
        self.assertEqual(kwargs["content_type"], "application/json")
        self.assertEqual(json.loads(kwargs["data"]), {"tags": "all", "force": False})
        self.assertEqual(
            request.call_args.args[0],
            "https://127.0.0.1:8080/api/v2/range/deploy?rangeID=LAB",
        )

    def test_cursor_logs_use_tail_then_cursor(self) -> None:
        responses = [
            {"result": "first", "cursor": 9},
            {"result": "second", "cursor": 12},
        ]
        with mock.patch.object(apply, "request_json", side_effect=responses) as request:
            self.assertEqual(
                apply.get_logs("https://127.0.0.1:8080", "secret", "LAB"),
                ("first", 9),
            )
            self.assertEqual(
                apply.get_logs(
                    "https://127.0.0.1:8080", "secret", "LAB", cursor=9
                ),
                ("second", 12),
            )
        self.assertIn("rangeID=LAB&tail=100", request.call_args_list[0].args[0])
        self.assertIn("rangeID=LAB&cursor=9", request.call_args_list[1].args[0])

    def test_version_gate_rejects_ludus_one(self) -> None:
        with mock.patch.object(apply, "request_json", return_value={"version": "1.7.2"}):
            with self.assertRaisesRegex(RuntimeError, "Ludus 2.x is required"):
                apply.verify_server("https://127.0.0.1:8080", "secret")

    def test_range_state_is_normalized(self) -> None:
        self.assertEqual(apply.range_state({"rangeState": " success "}), "SUCCESS")
        self.assertIn("FAILED", apply.TERMINAL_RANGE_STATES)


class ArchiveTests(unittest.TestCase):
    def test_external_role_is_checksum_verified_and_repacked(self) -> None:
        role_name = "example.external_role"
        with tempfile.TemporaryDirectory() as directory:
            dist = Path(directory)
            source = dist / f"upstream-{role_name}.tar.gz"
            payload = b"external-role-task\n"
            with tarfile.open(source, "w:gz") as tf:
                root = tarfile.TarInfo("upstream-1.0.0")
                root.type = tarfile.DIRTYPE
                tf.addfile(root)
                member = tarfile.TarInfo("upstream-1.0.0/tasks/main.yml")
                member.size = len(payload)
                tf.addfile(member, io.BytesIO(payload))
            metadata = {
                "url": "https://invalid.example/unused",
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "source_prefix": "upstream-1.0.0/",
            }
            with (
                mock.patch.object(apply, "DIST_DIR", dist),
                mock.patch.dict(apply.EXTERNAL_ROLES, {role_name: metadata}),
            ):
                archive = apply.package_external_role(role_name)
            with tarfile.open(archive, "r:gz") as tf:
                packaged = tf.extractfile(f"{role_name}/tasks/main.yml")
                assert packaged is not None
                self.assertEqual(packaged.read(), payload)

    def test_server_archive_contains_byte_identical_canonical_files(self) -> None:
        archive = apply.package_role("ludus_nomad_server")
        with tarfile.open(archive, "r:gz") as tf:
            for filename in apply.WORKLOAD_IDENTITY_FILES:
                member = tf.getmember(
                    f"ludus_nomad_server/files/workload-identity/{filename}"
                )
                packaged = tf.extractfile(member)
                assert packaged is not None
                self.assertEqual(
                    packaged.read(),
                    (apply.WORKLOAD_IDENTITY_SOURCE_DIR / filename).read_bytes(),
                    filename,
                )


if __name__ == "__main__":
    unittest.main()

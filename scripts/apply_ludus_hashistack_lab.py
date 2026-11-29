#!/usr/bin/env python3
"""Package and apply the HashiStack lab through the Ludus 2.x API."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import ssl
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Mapping
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[1]
ROLES_DIR = ROOT / "ansible" / "roles"
CONFIG_PATH = ROOT / "range-config.hashistack-cluster.yml"
DIST_DIR = ROOT / ".dist"
API_BASE_PATH = "/api/v2"
ROLE_NAMES = [
    "ludus_bloodhound_ce_prepare",
    "badsectorlabs.ludus_bloodhound_ce",
    "ludus_bloodhound_ce_validate",
    "ludus_consul_common",
    "ludus_consul_server",
    "ludus_consul_client",
    "ludus_consul_bootstrap",
    "ludus_vault_common",
    "ludus_vault_server",
    "ludus_nomad_common",
    "ludus_nomad_client",
    "ludus_nomad_server",
    "ludus_hashistack_integration",
]
EXTERNAL_ROLES = {
    "badsectorlabs.ludus_bloodhound_ce": {
        "url": "https://github.com/badsectorlabs/ludus_bloodhound_ce/archive/refs/tags/1.2.1.tar.gz",
        "sha256": "b80ad1ea1d0aef89bfd5022d6a1e27e7faad6baf65be80bcfe408bbb76381855",
        "source_prefix": "ludus_bloodhound_ce-1.2.1/",
    }
}
WORKLOAD_IDENTITY_SOURCE_DIR = ROOT / "examples" / "workload-identity"
WORKLOAD_IDENTITY_FILES = [
    "service.nomad.hcl",
    "consumer.nomad.hcl",
    "consumer-all.nomad.hcl",
    "variable-policy.hcl",
    "variable.json",
    "README.md",
]
TRUE_VALUES = {"1", "true", "yes", "on"}
FALSE_VALUES = {"0", "false", "no", "off"}
TERMINAL_RANGE_STATES = {
    "SUCCESS",
    "FAILED",
    "ERROR",
    "ABORTED",
    "CANCELLED",
    "CANCELED",
}
SUCCESS_RANGE_STATES = {"SUCCESS"}


def env_bool(name: str) -> bool | None:
    value = os.getenv(name)
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized in TRUE_VALUES:
        return True
    if normalized in FALSE_VALUES:
        return False
    raise ValueError(
        f"{name} must be one of: {', '.join(sorted(TRUE_VALUES | FALSE_VALUES))}"
    )


def _boolean_option(
    parser: argparse.ArgumentParser,
    *,
    destination: str,
    enable_flags: tuple[str, ...],
    disable_flags: tuple[str, ...],
    help_name: str,
) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        *enable_flags,
        dest=destination,
        action="store_true",
        help=f"enable {help_name}",
    )
    group.add_argument(
        *disable_flags,
        dest=destination,
        action="store_false",
        help=f"disable {help_name}",
    )
    parser.set_defaults(**{destination: None})


def add_fixture_options(parser: argparse.ArgumentParser) -> None:
    _boolean_option(
        parser,
        destination="sample_data",
        enable_flags=("--enable-sample-data",),
        disable_flags=("--disable-sample-data",),
        help_name="Consul/Vault/HashiStack sample data",
    )
    _boolean_option(
        parser,
        destination="hashistack_workloads",
        enable_flags=("--enable-hashistack-workloads", "--enable-nomad-demo"),
        disable_flags=("--disable-hashistack-workloads", "--disable-nomad-demo"),
        help_name="the three Consul/Vault-integrated HashiStack services",
    )
    _boolean_option(
        parser,
        destination="hello_world",
        enable_flags=("--enable-hello-world",),
        disable_flags=("--disable-hello-world",),
        help_name="the hello-world Nomad fixture",
    )
    _boolean_option(
        parser,
        destination="workload_identity",
        enable_flags=("--enable-workload-identity",),
        disable_flags=("--disable-workload-identity",),
        help_name="the three-job Nomad workload-identity fixture",
    )


def resolve_fixture_overrides(args: argparse.Namespace) -> dict[str, bool | None]:
    """Resolve CLI-over-environment fixture values; None preserves YAML defaults."""
    return {
        "sample_data": (
            args.sample_data
            if args.sample_data is not None
            else env_bool("HASHISTACK_SEED_SAMPLE_DATA")
        ),
        "hashistack_workloads": (
            args.hashistack_workloads
            if args.hashistack_workloads is not None
            else env_bool("HASHISTACK_DEPLOY_NOMAD_DEMO")
        ),
        "hello_world": (
            args.hello_world
            if args.hello_world is not None
            else env_bool("NOMAD_DEPLOY_HELLO_WORLD")
        ),
        "workload_identity": (
            args.workload_identity
            if args.workload_identity is not None
            else env_bool("NOMAD_DEPLOY_WORKLOAD_IDENTITY_DEMO")
        ),
    }


def make_context() -> ssl.SSLContext:
    # Ludus commonly uses a locally-issued certificate on its loopback API.
    return ssl._create_unverified_context()


def redact_output(text: str, api_key: str) -> str:
    redacted = text.replace(api_key, "[REDACTED_API_KEY]")
    redacted = re.sub(
        r'(?i)("?(?:root_token|client_token|secretid|secret_id)"?\s*[:=]\s*"?)[^"\s,}]+',
        r"\1[REDACTED]",
        redacted,
    )
    redacted = re.sub(r"\b(?:hvs|hvr)\.[A-Za-z0-9_-]+", "[REDACTED_VAULT_TOKEN]", redacted)
    return redacted


def request(
    url: str,
    api_key: str,
    method: str = "GET",
    data: bytes | None = None,
    content_type: str | None = None,
    timeout: int = 120,
) -> str:
    headers = {"X-API-Key": api_key}
    if content_type:
        headers["Content-Type"] = content_type
    req = urllib.request.Request(url, headers=headers, data=data, method=method)
    try:
        with urllib.request.urlopen(req, context=make_context(), timeout=timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        response = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"{method} {url} failed with HTTP {exc.code}: "
            f"{redact_output(response, api_key)}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"{method} {url} failed: {exc.reason}") from exc


def request_json(
    url: str,
    api_key: str,
    method: str = "GET",
    data: bytes | None = None,
    content_type: str | None = None,
) -> Any:
    response = request(
        url,
        api_key,
        method=method,
        data=data,
        content_type=content_type,
    )
    try:
        return json.loads(response)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"{method} {url} returned invalid JSON: {redact_output(response, api_key)}"
        ) from exc


def normalize_server_origin(server: str) -> str:
    candidate = server.strip().rstrip("/")
    if candidate.endswith(API_BASE_PATH):
        candidate = candidate[: -len(API_BASE_PATH)].rstrip("/")
    parsed = urllib.parse.urlsplit(candidate)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError("--server must be an HTTP(S) Ludus server origin")
    if parsed.path not in {"", "/"} or parsed.query or parsed.fragment:
        raise ValueError("--server must be an origin without a path, query, or fragment")
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, "", "", ""))


def api_url(
    server: str,
    path: str,
    query: Mapping[str, str | int] | None = None,
) -> str:
    origin = normalize_server_origin(server)
    url = f"{origin}{API_BASE_PATH}/{path.lstrip('/')}"
    if query:
        url = f"{url}?{urllib.parse.urlencode(query)}"
    return url


def range_query(range_id: str | None) -> dict[str, str]:
    return {"rangeID": range_id} if range_id else {}


def multipart_file(
    filename: str,
    payload: bytes,
    content_type: str,
    fields: Mapping[str, str] | None = None,
) -> tuple[bytes, str]:
    if any(char in filename for char in ('"', "\r", "\n")):
        raise ValueError("multipart filename contains an unsafe character")
    boundary = "----ludus-hashistack-upload-" + uuid.uuid4().hex
    parts: list[bytes] = []
    for name, value in (fields or {}).items():
        if any(char in name for char in ('"', "\r", "\n")):
            raise ValueError("multipart field name contains an unsafe character")
        parts.append(
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"'
                f"\r\n\r\n{value}\r\n"
            ).encode()
        )
    parts.extend(
        [
            (
                f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n'
            ).encode(),
            payload,
            f"\r\n--{boundary}--\r\n".encode(),
        ]
    )
    return b"".join(parts), boundary


def _verified_external_role_source(role_name: str) -> Path:
    metadata = EXTERNAL_ROLES[role_name]
    source_path = DIST_DIR / f"upstream-{role_name}.tar.gz"
    expected_hash = metadata["sha256"]
    if source_path.is_file():
        actual_hash = hashlib.sha256(source_path.read_bytes()).hexdigest()
        if actual_hash == expected_hash:
            return source_path
        source_path.unlink()

    try:
        with urllib.request.urlopen(metadata["url"], timeout=120) as response:
            payload = response.read()
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"failed to download pinned external role {role_name}: {exc.reason}"
        ) from exc
    actual_hash = hashlib.sha256(payload).hexdigest()
    if actual_hash != expected_hash:
        raise RuntimeError(
            f"downloaded external role {role_name} failed SHA-256 verification"
        )
    source_path.write_bytes(payload)
    return source_path


def package_external_role(role_name: str) -> Path:
    metadata = EXTERNAL_ROLES[role_name]
    source_path = _verified_external_role_source(role_name)
    archive_path = DIST_DIR / f"{role_name}.tar.gz"
    source_prefix = metadata["source_prefix"]
    with tarfile.open(source_path, "r:gz") as source, tarfile.open(
        archive_path, "w:gz"
    ) as target:
        for member in source.getmembers():
            if member.name == source_prefix.rstrip("/"):
                relative_name = ""
            elif member.name.startswith(source_prefix):
                relative_name = member.name[len(source_prefix) :]
            else:
                raise RuntimeError(
                    f"external role {role_name} contains an unexpected archive path"
                )
            if relative_name:
                relative = Path(relative_name)
                if relative.is_absolute() or ".." in relative.parts:
                    raise RuntimeError(
                        f"external role {role_name} contains an unsafe archive path"
                    )
            if member.issym() or member.islnk():
                raise RuntimeError(
                    f"external role {role_name} contains an unsupported link"
                )
            member.name = (
                role_name if not relative_name else f"{role_name}/{relative_name}"
            )
            target.addfile(member, source.extractfile(member) if member.isfile() else None)
    return archive_path


def package_role(role_name: str) -> Path:
    if role_name not in ROLE_NAMES:
        raise ValueError(f"unknown role {role_name!r}")
    DIST_DIR.mkdir(parents=True, exist_ok=True)
    if role_name in EXTERNAL_ROLES:
        return package_external_role(role_name)
    role_dir = ROLES_DIR / role_name
    if not role_dir.is_dir():
        raise FileNotFoundError(f"role directory is missing: {role_dir}")
    archive_path = DIST_DIR / f"{role_name}.tar.gz"
    with tarfile.open(archive_path, "w:gz") as tf:
        tf.add(role_dir, arcname=role_name)
        if role_name == "ludus_nomad_server":
            for filename in WORKLOAD_IDENTITY_FILES:
                source = WORKLOAD_IDENTITY_SOURCE_DIR / filename
                if not source.is_file():
                    raise FileNotFoundError(f"canonical fixture is missing: {source}")
                tf.add(
                    source,
                    arcname=f"{role_name}/files/workload-identity/{filename}",
                )
    return archive_path


def upload_role(server: str, api_key: str, role_name: str) -> None:
    archive_path = package_role(role_name)
    body, boundary = multipart_file(
        archive_path.name,
        archive_path.read_bytes(),
        "application/gzip",
        fields={"force": "true"},
    )
    response = request(
        api_url(server, "/ansible/role/fromtar"),
        api_key,
        method="PUT",
        data=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    print(f"uploaded role {role_name}: {redact_output(response, api_key)}")


def _setting_matches(text: str, key: str) -> list[re.Match[str]]:
    return list(
        re.finditer(
            rf"(?m)^(\s*{re.escape(key)}:\s*)(true|false)\s*$",
            text,
        )
    )


def apply_bool_override(text: str, key: str, value: bool | None) -> str:
    matches = _setting_matches(text, key)
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one {key} setting in {CONFIG_PATH}; found {len(matches)}"
        )
    if value is None:
        return text
    match = matches[0]
    replacement = f"{match.group(1)}{'true' if value else 'false'}"
    return text[: match.start()] + replacement + text[match.end() :]


def config_bool(text: str, key: str) -> bool:
    matches = _setting_matches(text, key)
    if len(matches) != 1:
        raise ValueError(
            f"expected exactly one {key} setting in {CONFIG_PATH}; found {len(matches)}"
        )
    return matches[0].group(2) == "true"


def render_config(overrides: Mapping[str, bool | None]) -> bytes:
    text = CONFIG_PATH.read_text(encoding="utf-8")
    sample_override = overrides.get("sample_data")
    for key in (
        "hashistack_seed_sample_data",
        "consul_enable_sample_data",
        "vault_seed_sample_data",
    ):
        text = apply_bool_override(text, key, sample_override)

    text = apply_bool_override(
        text,
        "hashistack_deploy_sample_workloads",
        overrides.get("hashistack_workloads"),
    )
    text = apply_bool_override(
        text,
        "nomad_deploy_demo_job",
        overrides.get("hello_world"),
    )
    text = apply_bool_override(
        text,
        "nomad_deploy_workload_identity_demo",
        overrides.get("workload_identity"),
    )

    # Preserve the original control relationship: HashiStack services require
    # their seeded Vault data, while hello-world and the identity fixture do not.
    if not config_bool(text, "hashistack_seed_sample_data"):
        text = apply_bool_override(text, "hashistack_deploy_sample_workloads", False)

    for key in (
        "hashistack_seed_sample_data",
        "consul_enable_sample_data",
        "vault_seed_sample_data",
        "hashistack_deploy_sample_workloads",
        "nomad_deploy_demo_job",
        "nomad_deploy_workload_identity_demo",
    ):
        config_bool(text, key)
    return text.encode("utf-8")


def upload_config(
    server: str,
    api_key: str,
    range_id: str | None,
    config_bytes: bytes,
) -> None:
    body, boundary = multipart_file(
        CONFIG_PATH.name,
        config_bytes,
        "application/x-yaml",
        fields={"force": "true"},
    )
    response = request(
        api_url(server, "/range/config", range_query(range_id)),
        api_key,
        method="PUT",
        data=body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )
    print(f"uploaded config: {redact_output(response, api_key)}")


def deploy(server: str, api_key: str, range_id: str | None) -> None:
    body = json.dumps({"tags": "all", "force": False}).encode("utf-8")
    response = request(
        api_url(server, "/range/deploy", range_query(range_id)),
        api_key,
        method="POST",
        data=body,
        content_type="application/json",
    )
    print(f"deploy: {redact_output(response, api_key)}")


def normalize_logs(result: Any) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, list):
        return "\n".join(str(item) for item in result)
    return json.dumps(result, indent=2, sort_keys=True)


def range_status(server: str, api_key: str, range_id: str | None) -> dict[str, Any]:
    value = request_json(
        api_url(server, "/range", range_query(range_id)),
        api_key,
    )
    if not isinstance(value, dict):
        raise RuntimeError("Ludus range status returned a non-object response")
    return value


def range_state(status: Mapping[str, Any]) -> str:
    return str(status.get("rangeState", "UNKNOWN")).strip().upper()


def get_logs(
    server: str,
    api_key: str,
    range_id: str | None,
    cursor: int | None = None,
    tail: int = 100,
) -> tuple[str, int | None]:
    query: dict[str, str | int] = range_query(range_id)
    if cursor is None:
        query["tail"] = tail
    else:
        query["cursor"] = cursor
    value = request_json(api_url(server, "/range/logs", query), api_key)
    if not isinstance(value, dict):
        raise RuntimeError("Ludus range logs returned a non-object response")
    next_cursor = value.get("cursor")
    if next_cursor is not None and not isinstance(next_cursor, int):
        raise RuntimeError("Ludus range logs returned a non-integer cursor")
    return normalize_logs(value.get("result", "")), next_cursor


def print_incremental_logs(log_text: str, api_key: str, cursor: int | None) -> None:
    if log_text:
        print(f"log_cursor={cursor}")
        print(redact_output(log_text, api_key), end="" if log_text.endswith("\n") else "\n")


def show_status(server: str, api_key: str, range_id: str | None) -> str:
    status = range_status(server, api_key, range_id)
    logs, cursor = get_logs(server, api_key, range_id)
    print("range:")
    print(redact_output(json.dumps(status, indent=2, sort_keys=True), api_key))
    print("logs:")
    print_incremental_logs(logs, api_key, cursor)
    return range_state(status)


def wait_for_terminal_state(
    server: str,
    api_key: str,
    range_id: str | None,
    poll_interval: int,
    wait_seconds: int,
) -> str:
    if poll_interval <= 0:
        raise ValueError("--poll-interval must be greater than zero")
    if wait_seconds <= 0:
        raise ValueError("--wait-seconds must be greater than zero")
    deadline = time.monotonic() + wait_seconds
    last_state: str | None = None
    cursor: int | None = None

    while True:
        status = range_status(server, api_key, range_id)
        state = range_state(status)
        if state != last_state:
            print(f"range_state={state}")
            last_state = state

        log_text, cursor = get_logs(
            server,
            api_key,
            range_id,
            cursor=cursor,
        )
        print_incremental_logs(log_text, api_key, cursor)

        if state in TERMINAL_RANGE_STATES:
            return state
        if time.monotonic() >= deadline:
            raise TimeoutError(
                f"timed out after {wait_seconds} seconds waiting for a terminal range state"
            )
        time.sleep(poll_interval)


def verify_server(server: str, api_key: str) -> str:
    """Fail before making changes unless the target reports Ludus 2.x."""
    response = request_json(api_url(server, "/"), api_key)
    if not isinstance(response, dict) or "version" not in response:
        raise RuntimeError("Ludus version endpoint returned an unexpected response")
    version = str(response["version"])
    if not re.fullmatch(r"v?2(?:\..*)?", version):
        raise RuntimeError(f"Ludus 2.x is required; server reported version {version!r}")
    return version


def validate_access(
    server: str,
    api_key: str,
    range_id: str | None,
) -> None:
    templates = request_json(api_url(server, "/templates"), api_key)
    status = range_status(server, api_key, range_id)
    if not isinstance(templates, list):
        raise RuntimeError("Ludus templates endpoint returned a non-list response")
    print(
        "validated access: "
        f"range_state={range_state(status)} templates={len(templates)}"
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--server",
        default=os.getenv("LUDUS_URL", "https://127.0.0.1:8080"),
        help="Ludus server origin; /api/v2 is added exactly once (default: %(default)s)",
    )
    parser.add_argument(
        "--range-id",
        default=os.getenv("LUDUS_RANGE_ID"),
        help="target rangeID (default: LUDUS_RANGE_ID or the user's default range)",
    )
    parser.add_argument("--deploy", action="store_true")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--wait", action="store_true")
    parser.add_argument(
        "--monitor-only",
        action="store_true",
        help="monitor/status an existing deployment without uploading or deploying",
    )
    parser.add_argument("--wait-seconds", type=int, default=10800)
    parser.add_argument("--poll-interval", type=int, default=20)
    parser.add_argument("--api-key", default=os.getenv("LUDUS_API_KEY"))
    add_fixture_options(parser)
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    api_key = args.api_key
    if not api_key:
        parser.error("LUDUS_API_KEY is required")
    if args.monitor_only and args.deploy:
        parser.error("--monitor-only cannot be combined with --deploy")
    if args.monitor_only and not (args.wait or args.status):
        parser.error("--monitor-only requires --wait or --status")

    try:
        normalize_server_origin(args.server)
        if not args.monitor_only:
            overrides = resolve_fixture_overrides(args)
            config_bytes = render_config(overrides)
        if args.poll_interval <= 0:
            raise ValueError("--poll-interval must be greater than zero")
        if args.wait_seconds <= 0:
            raise ValueError("--wait-seconds must be greater than zero")
    except ValueError as exc:
        parser.error(str(exc))

    version = verify_server(args.server, api_key)
    print(f"connected to Ludus {version}")
    validate_access(args.server, api_key, args.range_id)

    if not args.monitor_only:
        for role_name in ROLE_NAMES:
            upload_role(args.server, api_key, role_name)
        upload_config(args.server, api_key, args.range_id, config_bytes)

    if args.deploy:
        deploy(args.server, api_key, args.range_id)

    final_state: str | None = None
    if args.wait:
        final_state = wait_for_terminal_state(
            args.server,
            api_key,
            args.range_id,
            args.poll_interval,
            args.wait_seconds,
        )
        print(f"final_range_state={final_state}")

    if args.status or args.wait:
        status_state = show_status(args.server, api_key, args.range_id)
        final_state = final_state or status_state

    if (
        final_state is not None
        and final_state in TERMINAL_RANGE_STATES
        and final_state not in SUCCESS_RANGE_STATES
    ):
        print(f"range deployment did not succeed: {final_state}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

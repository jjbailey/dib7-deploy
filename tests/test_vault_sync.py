#!/usr/bin/env python3
# tests/test_vault_sync.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Unit tests for source Ansible Vault shape validation."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BIN_DIR = REPO_ROOT / "bin"
sys.path.insert(0, str(BIN_DIR))
SCRIPT = BIN_DIR / "sync-ansible-vault-to-hashicorp.py"
SPEC = importlib.util.spec_from_file_location("sync_ansible_vault", SCRIPT)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError(f"cannot load sync helper {SCRIPT}")
sync_helper = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_helper)

class AnsibleVaultValidationTests(unittest.TestCase):
    def read_yaml(self, provider: str, contents: str):
        with (
            patch.object(sync_helper, "_ansible_vault_binary", return_value="ansible-vault"),
            patch.object(
                sync_helper.subprocess,
                "run",
                return_value=SimpleNamespace(stdout=contents),
            ),
        ):
            return sync_helper._read_ansible_vault(provider, Path("source.yml"))

    def test_accepts_provider_project_mapping(self) -> None:
        document = self.read_yaml(
            "openstack",
            "openstack_projects:\n  lab:\n    project_name: lab\n    password: sample\n",
        )
        self.assertEqual(document["openstack_projects"]["lab"]["project_name"], "lab")

    def test_accepts_legacy_provider_mapping(self) -> None:
        document = self.read_yaml(
            "vsphere",
            "vcenter_hostname: vc.example.test\nvcenter_username: user\n"
            "vcenter_password: sample\n",
        )
        self.assertEqual(document["vcenter_hostname"], "vc.example.test")

    def test_rejects_empty_plural_mapping(self) -> None:
        with self.assertRaisesRegex(sync_helper.SyncError, "non-empty openstack_projects"):
            self.read_yaml("openstack", "openstack_projects: {}\n")

    def test_azure_requires_projects_mapping(self) -> None:
        with self.assertRaisesRegex(sync_helper.SyncError, "azure_projects mapping"):
            self.read_yaml("azure", "tenant_id: sample\nclient_id: sample\n")

    def test_rejects_non_mapping_yaml(self) -> None:
        with self.assertRaisesRegex(sync_helper.SyncError, "YAML mapping"):
            self.read_yaml("gcp", "- not-a-mapping\n- still-not-a-mapping\n")

    def test_decryption_is_bounded_only_when_it_cannot_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            for has_password_file in (False, True):
                if has_password_file:
                    (home / ".dib-vault-pass").write_text("sample\n")
                with (
                    self.subTest(has_password_file=has_password_file),
                    patch.dict(os.environ, {}, clear=True),
                    patch.object(Path, "home", return_value=home),
                    patch.object(sync_helper, "_ansible_vault_binary", return_value="ansible-vault"),
                    patch.object(sync_helper.subprocess, "run",
                                 return_value=SimpleNamespace(stdout="aws_region: sample\n")) as run,
                ):
                    sync_helper._read_ansible_vault("aws", Path("source.yml"))
                expected = sync_helper.DECRYPT_TIMEOUT_SECONDS if has_password_file else None
                self.assertEqual(run.call_args.kwargs["timeout"], expected)

    def test_hung_decryption_is_reported(self) -> None:
        with (
            patch.object(sync_helper, "_ansible_vault_binary", return_value="ansible-vault"),
            patch.object(sync_helper.subprocess, "run",
                         side_effect=sync_helper.subprocess.TimeoutExpired("ansible-vault", 300)),
        ):
            with self.assertRaisesRegex(sync_helper.SyncError, "did not finish"):
                sync_helper._read_ansible_vault("aws", Path("source.yml"))

class VaultWriteTests(unittest.TestCase):
    def dry_run(self, contents: str) -> str:
        output = io.StringIO()
        args = SimpleNamespace(source_file="source.yml", kv_mount="secret",
                               secret_path="dib7-deploy/aws", vault_bin="vault", dry_run=True)
        with (
            patch.object(sync_helper.Path, "is_file", return_value=True),
            patch.object(sync_helper, "_ansible_vault_binary", return_value="ansible-vault"),
            patch.object(sync_helper.subprocess, "run", return_value=SimpleNamespace(stdout=contents)),
            contextlib.redirect_stdout(output),
        ):
            sync_helper._sync("aws", args)
        return output.getvalue()

    def test_legacy_file_with_empty_projects_key_counts_one_entry(self) -> None:
        self.assertIn("1 project entry", self.dry_run("aws_projects:\naws_region: us-east-1\n"))

    def test_dry_run_reports_values_json_cannot_hold(self) -> None:
        for body in (
            "aws_projects:\n  lab:\n    rotated: 2026-10-01\n    key: sample-secret\n",
            "aws_projects:\n  lab:\n    limit: .nan\n    key: sample-secret\n",
        ):
            with self.subTest(body=body):
                with self.assertRaisesRegex(sync_helper.SyncError, "put quotes around dates") as raised:
                    self.dry_run(body)
                self.assertNotIn("sample-secret", str(raised.exception))

    def test_stalled_write_is_reported_without_the_secret(self) -> None:
        args = SimpleNamespace(source_file="source.yml", kv_mount="secret",
                               secret_path="dib7-deploy/aws", vault_bin="vault", dry_run=False)
        document = {"aws_projects": {"123456789012": {"aws_secret_access_key": "sample-secret"}}}
        stall = sync_helper.subprocess.TimeoutExpired(["vault", "write"], 60, output="sample-secret")
        with (
            patch.object(sync_helper.Path, "is_file", return_value=True),
            patch.object(sync_helper, "_read_ansible_vault", return_value=document),
            patch.object(sync_helper.shutil, "which", return_value="/usr/bin/vault"),
            patch.object(sync_helper.subprocess, "run", side_effect=stall),
        ):
            with self.assertRaisesRegex(sync_helper.SyncError, "did not answer within") as raised:
                sync_helper._sync("aws", args)
        self.assertNotIn("sample-secret", str(raised.exception))

    def test_write_failure_includes_vault_error_but_not_the_secret(self) -> None:
        failure = sync_helper.subprocess.CalledProcessError(
            2, ["vault", "write"], output="sample-secret",
            stderr=("Error writing data to secret/data/aws.\n\n"
                    "Code: 403. Errors:\n\n* permission denied for sample-secret\n"))
        args = SimpleNamespace(source_file="source.yml", kv_mount="secret",
                               secret_path="dib7-deploy/aws", vault_bin="vault", dry_run=False)
        document = {"aws_projects": {"123456789012": {"aws_secret_access_key": "sample-secret"}}}
        with (
            patch.object(sync_helper.Path, "is_file", return_value=True),
            patch.object(sync_helper, "_read_ansible_vault", return_value=document),
            patch.object(sync_helper.shutil, "which", return_value="/usr/bin/vault"),
            patch.object(sync_helper.subprocess, "run", side_effect=failure),
        ):
            with self.assertRaises(sync_helper.SyncError) as raised:
                sync_helper._sync("aws", args)
        self.assertIn("permission denied", str(raised.exception))
        self.assertIn("exit status 2", str(raised.exception))
        self.assertNotIn("sample-secret", str(raised.exception))

    def test_write_uses_the_shared_vault_environment(self) -> None:
        args = SimpleNamespace(source_file="source.yml", kv_mount="secret",
                               secret_path="dib7-deploy/aws", vault_bin="vault", dry_run=False)
        document = {"aws_projects": {"123456789012": {"aws_secret_access_key": "sample-secret"}}}
        environment = {"VAULT_CACERT": "/local-ca.crt"}
        with (
            patch.object(sync_helper.Path, "is_file", return_value=True),
            patch.object(sync_helper, "_read_ansible_vault", return_value=document),
            patch.object(sync_helper.shutil, "which", return_value="/usr/bin/vault"),
            patch.object(sync_helper, "vault_environment", return_value=environment),
            patch.object(sync_helper.subprocess, "run") as run,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            sync_helper._sync("aws", args)
        self.assertIs(run.call_args.kwargs["env"], environment)

if __name__ == "__main__":
    unittest.main()

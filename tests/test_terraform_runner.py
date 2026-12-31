#!/usr/bin/env python3
# tests/test_terraform_runner.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Unit tests for shared provider Terraform runner behavior."""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

from terraform_runner import (
    NO_CREDENTIAL_COMMANDS,
    add_runner_arguments,
    normalize_terraform_args,
    protect_target,
    terraform_args_or_error,
    vault_environment,
)

class TerraformRunnerTests(unittest.TestCase):
    def test_vault_environment_trusts_local_ca_only_for_local_https(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            ca = Path(home) / ".config" / "vault" / "dib7-local-vault-ca.crt"
            ca.parent.mkdir(parents=True)
            ca.write_text("ca\n")
            cases = {
                "https://127.0.0.1:8200": str(ca),
                "https://localhost:8200": str(ca),
                "https://[::1]:8200": str(ca),
                "http://127.0.0.1:8200": None,
                "https://vault.example.com:8200": None,
            }
            for address, expected in cases.items():
                with self.subTest(address=address), \
                        patch.dict(os.environ, {"VAULT_ADDR": address}, clear=True), \
                        patch.object(Path, "home", return_value=Path(home)):
                    self.assertEqual(vault_environment().get("VAULT_CACERT"), expected)
            with patch.dict(os.environ, {"VAULT_ADDR": "https://127.0.0.1:8200",
                                         "VAULT_CACERT": "/explicit.crt"}, clear=True), \
                    patch.object(Path, "home", return_value=Path(home)):
                self.assertEqual(vault_environment()["VAULT_CACERT"], "/explicit.crt")

    def test_workspace_management_does_not_fetch_provider_credentials(self) -> None:
        self.assertIn("workspace", NO_CREDENTIAL_COMMANDS)

    def test_normalize_removes_only_a_leading_separator(self) -> None:
        self.assertEqual(normalize_terraform_args(["--", "plan", "-no-color"]), ["plan", "-no-color"])
        self.assertEqual(normalize_terraform_args(["plan", "--", "-no-color"]), ["plan", "--", "-no-color"])

    def test_shared_arguments_use_provider_specific_secret_path(self) -> None:
        parser = argparse.ArgumentParser()
        add_runner_arguments(parser, "gcp", "dib7-deploy/gcp")
        args = parser.parse_args(["plan", "-var=zone=us-west1-b"])
        self.assertEqual(args.secret_path, "dib7-deploy/gcp")
        self.assertEqual(
            terraform_args_or_error(parser, args.terraform_args, "gcp"),
            ["plan", "-var=zone=us-west1-b"],
        )

    def test_wrapper_appends_selected_region_after_user_inputs(self) -> None:
        args = ["plan", "-var=target_region=other", "-var-file=launch.tfvars"]
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(protect_target("openstack", args, "selected", None), [
                *args, "-var=target_region=selected",
            ])

    def test_target_goes_before_positional_arguments(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(
                protect_target("openstack", ["refresh", "-var-file=a.tfvars"], "r", None),
                ["refresh", "-var-file=a.tfvars", "-var=target_region=r"],
            )
            for options in (["-var-file", "a.tfvars"], ["-config", "dir", "-input=false"], []):
                with self.subTest(options=options):
                    self.assertEqual(
                        protect_target("vsphere", ["import", *options, "a.b", "id"], "vc", None),
                        ["import", *options, "-var=target_vcenter_key=vc",
                         "-var=destroy_without_template=false", "a.b", "id"],
                    )
            self.assertEqual(protect_target("vsphere", ["state", "list"], "vc", None), ["state", "list"])

    def test_saved_plan_target_is_checked_before_terraform_runs(self) -> None:
        args = ["apply", "--", "fixture.tfplan"]
        with patch.dict(os.environ, {}, clear=True):
            for provider, saved_image in (
                ("openstack", {"image_region": "selected"}),
                ("vsphere", {"image_scope": {"vcenter": "selected"}}),
            ):
                with self.subTest(provider=provider):
                    self.assertEqual(protect_target(provider, args, "selected", saved_image), args)
                    with self.assertRaisesRegex(SystemExit, "does not match the saved plan"):
                        protect_target(provider, args, "other", saved_image)
                    with self.assertRaisesRegex(SystemExit, "cannot verify"):
                        protect_target(provider, args, "selected", None)

    def test_vsphere_skips_template_only_for_effective_destroy_mode(self) -> None:
        with patch.dict(os.environ, {"TF_CLI_ARGS_plan": "-destroy"}, clear=True):
            for args, expected in (
                (["destroy"], "true"),
                (["plan"], "true"),
                (["apply", "-destroy"], "true"),
                (["plan", "-destroy=false"], "false"),
                (["apply", "-var=destroy_without_template=true"], "false"),
            ):
                with self.subTest(args=args):
                    result = protect_target("vsphere", args, "selected", None)
                    self.assertEqual(result[-2:], [
                        "-var=target_vcenter_key=selected",
                        f"-var=destroy_without_template={expected}",
                    ])

if __name__ == "__main__":
    unittest.main()

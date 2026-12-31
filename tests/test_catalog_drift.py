#!/usr/bin/env python3
# tests/test_catalog_drift.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Unit tests for warning when generated tfvars no longer match the catalog."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))

import catalog_tfvars
import terraform_runner

def image(**overrides: object) -> dict[str, object]:
    row: dict[str, object] = {
        "logical_name": "ubuntu26041-base",
        "provider": "openstack",
        "artifact_id": "11111111-old",
        "artifact_type": "glance_image",
        "version": "1790514001",
        "architecture": "amd64",
        "boot_mode": "uefi",
        "source_build": "ubuntu26041-base",
        "status": "published",
        "project": "test-project",
        "region": "test-region",
        "ssh_username": "ubuntu",
    }
    row.update(overrides)
    return row

class CatalogDriftTests(unittest.TestCase):
    def setUp(self) -> None:
        # Warn-only, so each test sees the message; strictness is tested below.
        environment = patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "0"}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tfvars = self.root / "image.tfvars"
        self.tfvars.write_text(catalog_tfvars._render_tfvars(image()), encoding="utf-8")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def warnings(
        self,
        catalog_rows: list[dict[str, object]],
        args: list[str] | None = None,
        provider: str = "openstack",
    ) -> str:
        """Run the check and return its warnings; tests pick strictness explicitly."""
        catalog = self.root / "catalog.json"
        catalog.write_text(json.dumps({"schema_version": 1, "images": catalog_rows}), encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            terraform_runner.report_stale_tfvars(
                provider,
                self.root,
                args if args is not None else ["plan", "-var-file=image.tfvars"],
                catalog,
            )
        return stderr.getvalue()

    def test_generated_tfvars_round_trip(self) -> None:
        row = image(scope={"vcenter": "lab \"a\"", "content_library": "Lib = 1"})
        self.tfvars.write_text(catalog_tfvars._render_tfvars(row), encoding="utf-8")
        values = catalog_tfvars.read_generated_tfvars(self.tfvars)
        self.assertIsNotNone(values)
        assert values is not None
        self.assertEqual(values["image_scope"], row["scope"])
        self.assertEqual(values["image_version"], "1790514001")
        self.assertIsNone(catalog_tfvars.read_generated_tfvars(self.root / "missing.tfvars"))

    def test_current_tfvars_do_not_warn(self) -> None:
        self.assertEqual(self.warnings([image()]), "")

    def test_superseded_version_warns(self) -> None:
        output = self.warnings([image(version="1790514002", artifact_id="22222222-new")])
        self.assertIn("catalog now has version 1790514002", output)
        self.assertIn("generate-openstack-tfvars.py", output)

    def test_older_rows_kept_beside_the_newest_still_warn(self) -> None:
        output = self.warnings([image(), image(version="1790514002", artifact_id="ami-new")])
        self.assertIn("1790514002", output)

    def test_metadata_change_warns_even_when_version_and_artifact_match(self) -> None:
        self.assertIn("catalog metadata changed (ssh_username)", self.warnings([
            image(ssh_username="debian"),
        ]))

    def test_ambiguous_latest_rows_stop_strict_mode(self) -> None:
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}):
            for rows, expected in (
                ([image(), image(version="manual")], "non-epoch versions"),
                ([image(), image(artifact_id="duplicate")], "duplicate rows"),
            ):
                with self.subTest(expected=expected):
                    with self.assertRaises(SystemExit):
                        self.warnings(rows)
                    with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "0"}):
                        self.assertIn(expected, self.warnings(rows))

    def test_saved_vsphere_destroy_plan_ignores_missing_catalog(self) -> None:
        row = image(provider="vsphere", scope={"vcenter": "test"})
        self.tfvars.write_text(catalog_tfvars._render_tfvars(row), encoding="utf-8")
        values = catalog_tfvars.read_generated_tfvars(self.tfvars)
        assert values is not None
        values["destroy_without_template"] = "true"
        document = {
            "variables": {key: {"value": value} for key, value in values.items()},
            "resource_changes": [{"change": {"actions": ["delete"]}}],
        }
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}), patch.object(
            terraform_runner.subprocess, "run"
        ) as show:
            show.return_value = SimpleNamespace(stdout=json.dumps(document))
            plan = terraform_runner.report_stale_tfvars(
                "vsphere", self.root, ["apply", "fixture.tfplan"], self.root / "missing.json"
            )
            self.assertEqual(plan["image_scope"], {"vcenter": "test"})
            document["resource_changes"][0]["change"]["actions"] = ["create"]
            show.return_value = SimpleNamespace(stdout=json.dumps(document))
            with self.assertRaisesRegex(SystemExit, "cannot read catalog"):
                terraform_runner.report_stale_tfvars(
                    "vsphere", self.root, ["apply", "fixture.tfplan"], self.root / "missing.json"
                )

    def test_teardown_ignores_missing_catalog_for_every_provider(self) -> None:
        values = catalog_tfvars.read_generated_tfvars(self.tfvars)
        assert values is not None
        missing = self.root / "missing.json"
        document = {"variables": {key: {"value": value} for key, value in values.items()}}
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}), patch.object(
            terraform_runner.subprocess, "run"
        ) as show:
            for provider in ("aws", "azure", "gcp", "openstack", "vsphere"):
                for args in (["plan", "-destroy"], ["apply", "-destroy"]):
                    with self.subTest(provider=provider, args=args):
                        terraform_runner.report_stale_tfvars(
                            provider, self.root, [*args, "-var-file=image.tfvars"], missing)
                for actions, allowed in (
                    ([["delete"], ["no-op"]], True), ([["delete", "create"]], False), ([["no-op"]], False),
                ):
                    document["resource_changes"] = [{"change": {"actions": a}} for a in actions]
                    show.return_value = SimpleNamespace(stdout=json.dumps(document))
                    with self.subTest(provider=provider, actions=actions):
                        context = (contextlib.nullcontext() if allowed
                                   else self.assertRaisesRegex(SystemExit, "cannot read catalog"))
                        with context:
                            terraform_runner.report_stale_tfvars(
                                provider, self.root, ["apply", "saved.tfplan"], missing)

    def test_formatted_tfvars_are_still_checked(self) -> None:
        lines = self.tfvars.read_text(encoding="utf-8").splitlines()
        formatted = [lines[0]] + [
            f"{name:<20} = {value}" for name, value in (line.split(" = ", 1) for line in lines[1:])
        ]
        self.tfvars.write_text("\n".join(formatted) + "\n", encoding="utf-8")
        self.assertIn("1790514002", self.warnings([image(version="1790514002")]))
        self.assertEqual(self.warnings([image()]), "")

    def test_edited_generated_tfvars_stop_strict_mode(self) -> None:
        with self.tfvars.open("a", encoding="utf-8") as stream:
            stream.write("something else\n")
        self.assertIn("regenerate it", self.warnings([image()]))
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}):
            with self.assertRaisesRegex(SystemExit, "regenerate it"):
                self.warnings([image()])

    def test_removed_entry_warns(self) -> None:
        output = self.warnings([image(region="other-region")])
        self.assertIn("no published catalog entry", output)

    def test_hand_written_settings_and_other_commands_are_ignored(self) -> None:
        (self.root / "launch.tfvars").write_text('flavor_name = "m1.small"\n', encoding="utf-8")
        stale = [image(version="1790514002")]
        self.assertEqual(self.warnings(stale, ["plan", "-var-file=launch.tfvars"]), "")
        self.assertEqual(self.warnings(stale, ["destroy", "-var-file=image.tfvars"]), "")

    def test_separate_var_file_argument_is_resolved_from_the_root(self) -> None:
        output = self.warnings([image(version="1790514002")], ["apply", "-var-file", "image.tfvars"])
        self.assertIn("1790514002", output)

    def test_terraform_environment_var_files_are_checked_in_strict_mode(self) -> None:
        self.tfvars.rename(self.root / "image with spaces.tfvars")
        for name in ("TF_CLI_ARGS", "TF_CLI_ARGS_plan"):
            with self.subTest(name=name), patch.dict(os.environ, {
                "DIB7_STRICT_CATALOG": "1",
                name: '-var-file "image with spaces.tfvars"',
            }):
                self.assertEqual(self.warnings([image()], ["plan"]), "")
                with self.assertRaisesRegex(SystemExit, "regenerate the tfvars"):
                    self.warnings([image(version="1790514002")], ["plan"])

    def test_generated_auto_tfvars_is_checked(self) -> None:
        self.tfvars.rename(self.root / "image.auto.tfvars")
        self.assertIn("1790514002", self.warnings([image(version="1790514002")], ["plan"]))

    def test_saved_plan_image_is_checked(self) -> None:
        values = catalog_tfvars.read_generated_tfvars(self.tfvars)
        assert values is not None
        result = SimpleNamespace(stdout=json.dumps({
            "variables": {key: {"value": value} for key, value in values.items()},
        }))
        with patch.dict(os.environ, {
            "DIB7_STRICT_CATALOG": "1", "TF_CLI_ARGS": "-input=false",
            "TF_CLI_ARGS_show": "ignored.tfplan", "TF_LOG_PATH": "sensitive.log",
            "VAULT_TOKEN": "sample-token",
        }), patch.object(terraform_runner.subprocess, "run", return_value=result) as show:
            args = ["apply", "-lock-timeout", "10s", "--", "saved plan"]
            self.assertEqual(self.warnings([image()], args), "")
            with self.assertRaisesRegex(SystemExit, "create a new saved plan"):
                self.warnings([image(version="1790514002")], args)
            self.assertEqual(show.call_args.args[0], [
                "terraform", f"-chdir={self.root}", "show", "-json", "--", "saved plan",
            ])
            env = show.call_args.kwargs["env"]
            self.assertTrue({"TF_CLI_ARGS", "TF_CLI_ARGS_show", "TF_LOG_PATH", "VAULT_TOKEN"}.isdisjoint(env))

    def test_saved_plan_read_error_uses_strict_setting_without_logging_details(self) -> None:
        error = subprocess.CalledProcessError(1, "terraform", stderr="secret plan diagnostic")
        with patch.object(terraform_runner.subprocess, "run", side_effect=error):
            args = ["apply", "fixture.tfplan"]
            warning = self.warnings([image()], args)
            self.assertIn("cannot read catalog image inputs", warning)
            self.assertNotIn("secret plan diagnostic", warning)
            with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}):
                with self.assertRaisesRegex(SystemExit, "cannot read catalog image inputs"):
                    self.warnings([image()], args)

    def test_strict_mode_stops_on_drift(self) -> None:
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}):
            with self.assertRaises(SystemExit):
                self.warnings([image(version="1790514002")])
            self.assertEqual(self.warnings([image()]), "")

    def test_in_place_providers_stop_on_drift_by_default(self) -> None:
        stale = [image(version="1790514002")]
        with patch.dict(os.environ, {}, clear=True):
            for provider in ("azure", "gcp", "openstack", "vsphere"):
                with self.subTest(provider), self.assertRaises(SystemExit):
                    self.warnings([dict(row, provider=provider) for row in stale], provider=provider)

    def test_aws_only_warns_by_default(self) -> None:
        stale = [image(provider="aws", version="1790514002")]
        with patch.dict(os.environ, {}, clear=True):
            self.assertIn("1790514002", self.warnings(stale, provider="aws"))

    def test_strict_mode_off_only_warns(self) -> None:
        self.assertIn("1790514002", self.warnings([image(version="1790514002")]))

    def test_strict_mode_stops_on_unreadable_catalog(self) -> None:
        with patch.dict(os.environ, {"DIB7_STRICT_CATALOG": "1"}):
            with self.assertRaises(SystemExit):
                terraform_runner.report_stale_tfvars(
                    "openstack", self.root, ["plan", "-var-file=image.tfvars"],
                    self.root / "missing.json")

if __name__ == "__main__":
    unittest.main()

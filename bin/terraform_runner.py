#!/usr/bin/env python3
# bin/terraform_runner.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Shared Vault and Terraform command handling for provider runners."""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from catalog_tfvars import (
    DEFAULT_CATALOG,
    IMAGE_METADATA_FIELDS,
    IMAGE_TARGET_FIELDS,
    CatalogError,
    _read_catalog,
    catalog_drift,
    read_generated_tfvars,
)

NO_CREDENTIAL_COMMANDS = frozenset(
    {
        "fmt",
        "init",
        "output",
        "providers",
        "show",
        "state",
        "validate",
        "version",
        "workspace",
    }
)

VAULT_TIMEOUT_SECONDS = 60

COMMON_CREDENTIAL_ENV = ("VAULT_TOKEN", "VAULT_NAMESPACE")

def terraform_environment(extra_names: tuple[str, ...] = ()) -> dict[str, str]:
    """Copy the process environment without inherited credential selectors."""
    environment = os.environ.copy()
    for name in (*COMMON_CREDENTIAL_ENV, *extra_names):
        environment.pop(name, None)
    return environment

class VaultError(Exception):
    """An actionable Vault credential or KV response error."""

def add_runner_arguments(
    parser: argparse.ArgumentParser,
    provider: str,
    default_secret_path: str,
) -> None:
    """Add command-line arguments shared by all provider runners."""
    parser.add_argument(
        "--kv-mount",
        default=os.environ.get("DIB7_VAULT_KV_MOUNT", "secret"),
        help="Vault KV v2 mount (default: secret)",
    )
    parser.add_argument(
        "--secret-path",
        default=os.environ.get(
            f"DIB7_VAULT_{provider.upper()}_SECRET_PATH", default_secret_path
        ),
        help=(
            "path within the KV mount "
            f"(default can be set with DIB7_VAULT_{provider.upper()}_SECRET_PATH)"
        ),
    )
    parser.add_argument("--terraform-bin", default="terraform", help="Terraform executable")
    parser.add_argument(
        "terraform_args", nargs=argparse.REMAINDER, help="Terraform command and arguments"
    )

def terraform_args_or_error(
    parser: argparse.ArgumentParser,
    args: list[str],
    provider: str,
) -> list[str]:
    """Normalize trailing Terraform arguments and require a command."""
    terraform_args = normalize_terraform_args(args)
    if not terraform_args:
        parser.error(
            "provide a Terraform command, for example: "
            f"plan -var-file=../../inventory/{provider}/image.tfvars"
        )
    return terraform_args

def vault_environment() -> dict[str, str]:
    """Return the Vault CLI environment, trusting the dib7 local CA for a local HTTPS Vault."""
    environment = os.environ.copy()
    vault_address = urlparse(environment.get("VAULT_ADDR", ""))
    local_vault = (
        vault_address.scheme == "https"
        and vault_address.hostname in {"localhost", "127.0.0.1", "::1"}
    )
    if local_vault and not environment.get("VAULT_CACERT"):
        local_ca = Path.home() / ".config" / "vault" / "dib7-local-vault-ca.crt"
        if local_ca.is_file():
            environment["VAULT_CACERT"] = str(local_ca)
    return environment

def read_secret(mount: str, path: str) -> dict[str, Any]:
    """Read an object from a Vault KV v2 mount without printing its contents."""
    environment = vault_environment()

    command = ["vault", "kv", "get", "-format=json", f"-mount={mount}", path]
    try:
        result = subprocess.run(
            command,
            check=True,
            capture_output=True,
            encoding="utf-8",
            env=environment,
            timeout=VAULT_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise VaultError(
            f"Vault did not answer within {VAULT_TIMEOUT_SECONDS} seconds reading {mount}/{path}"
        ) from None
    except FileNotFoundError as exc:
        raise VaultError("vault CLI was not found on PATH") from exc
    except subprocess.CalledProcessError as exc:
        detail = exc.stderr.strip() or exc.stdout.strip() or f"exit status {exc.returncode}"
        raise VaultError(f"Vault could not read {mount}/{path}: {detail}") from exc

    try:
        payload = json.loads(result.stdout)
        data = payload["data"]["data"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise VaultError("Vault returned an unexpected KV v2 JSON response") from exc
    if not isinstance(data, dict):
        raise VaultError("Vault KV data is not an object")
    return data

def normalize_terraform_args(args: list[str]) -> list[str]:
    """Remove the optional separator accepted by the provider wrappers."""
    return args[1:] if args and args[0] == "--" else args

CATALOG_CHECK_COMMANDS = frozenset({"plan", "apply"})
CATALOG_COMMAND_VALUE_FLAGS = frozenset({
    "backup", "config", "generate-config-out", "lock-timeout", "out", "parallelism", "replace",
    "state", "state-out", "target", "var", "var-file",
})
# dib7 republishes these providers' images in place, so a stale tfvars file
# names a deleted image or labels new content with an old version. AWS keeps
# every AMI, so deploying an older one on purpose stays a warning.
STRICT_CATALOG_PROVIDERS = frozenset({"azure", "gcp", "openstack", "vsphere"})

def strict_catalog(provider: str) -> bool:
    """DIB7_STRICT_CATALOG=1 or 0 forces strict or warn-only; unset depends on the provider."""
    value = os.environ.get("DIB7_STRICT_CATALOG", "").strip().lower()
    if value in {"1", "true", "yes"}:
        return True
    if value in {"0", "false", "no"}:
        return False
    return provider in STRICT_CATALOG_PROVIDERS

def _catalog_arguments(command: str, explicit_args: list[str]) -> tuple[str | None, list[str], bool]:
    """Find the first positional argument, var files, and effective destroy mode."""
    injected_args = []
    for name in (f"TF_CLI_ARGS_{command}", "TF_CLI_ARGS"):
        try:
            injected_args.extend(shlex.split(os.environ.get(name, "")))
        except ValueError:
            raise CatalogError(f"cannot parse Terraform arguments in {name}") from None

    var_files = []
    destroy = command == "destroy"
    args = iter([*injected_args, *explicit_args])
    for arg in args:
        if arg == "--":
            return next(args, None), var_files, destroy
        if not arg.startswith("-") or arg == "-":
            return arg, var_files, destroy
        flag, separator, value = arg.partition("=")
        flag = flag.removeprefix("--") if flag.startswith("--") else flag.removeprefix("-")
        if flag == "destroy":
            destroy = not separator or value in {"1", "t", "T", "true", "TRUE", "True"}
        if flag not in CATALOG_COMMAND_VALUE_FLAGS:
            continue
        if not separator:
            value = next(args, "")
        if flag == "var-file" and value:
            var_files.append(value)
    return None, var_files, destroy

def _first_positional_index(args: list[str]) -> int:
    """Return where the options end in explicit arguments, or len(args) without a positional."""
    index = 0
    while index < len(args):
        arg = args[index]
        if arg in ("-", "--") or not arg.startswith("-"):
            return index
        flag, separator, _ = arg.partition("=")
        takes_next = flag.lstrip("-") in CATALOG_COMMAND_VALUE_FLAGS and not separator
        index += 2 if takes_next else 1
    return len(args)

def _saved_plan_image(terraform_bin: str, root: Path, plan: str) -> tuple[dict[str, Any], bool]:
    """Read the saved image inputs without logging plan data or fetching credentials."""
    environment = terraform_environment()
    for name in ("TF_CLI_ARGS", "TF_CLI_ARGS_show", "TF_LOG", "TF_LOG_PATH",
                 "TF_LOG_CORE", "TF_LOG_PROVIDER"):
        environment.pop(name, None)
    try:
        result = subprocess.run(
            [terraform_bin, f"-chdir={root}", "show", "-json", "--", plan],
            check=True,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            env=environment,
        )
        document = json.loads(result.stdout)
        variables = document["variables"]
        values = {
            f"image_{field}": variables[f"image_{field}"]["value"]
            for field in (*IMAGE_TARGET_FIELDS, *IMAGE_METADATA_FIELDS, "artifact_id", "version")
        }
        destroy_flag = variables.get("destroy_without_template", {}).get("value")
        actions = [change["change"]["actions"] for change in document.get("resource_changes", [])]
        # A plan that only deletes deploys no image, whichever provider made it.
        # Terraform stores an unconverted string for a CLI -var assignment.
        destroy_only = (
            (destroy_flag in (True, "true") or ["delete"] in actions)
            and all(action in (["delete"], ["no-op"], ["read"]) for action in actions)
        )
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, AttributeError):
        raise CatalogError(f"cannot read catalog image inputs from saved plan {plan!r}") from None

    if any(not isinstance(values[field], str) or not values[field] for field in (
        "image_logical_name", "image_artifact_type", "image_artifact_id", "image_version",
    )):
        raise CatalogError(f"cannot identify the catalog image in saved plan {plan!r}")
    return values, destroy_only

def report_stale_tfvars(
    provider: str,
    root: Path,
    terraform_args: list[str],
    catalog: Path = DEFAULT_CATALOG,
    *,
    terraform_bin: str = "terraform",
) -> dict[str, Any] | None:
    """Check catalog freshness and return the saved image inputs, if any."""
    if not terraform_args or terraform_args[0] not in CATALOG_CHECK_COMMANDS:
        return
    command, *args = terraform_args
    if args in (["-help"], ["--help"], ["-h"]):
        return
    strict = strict_catalog(provider)
    saved_image = None
    try:
        positional, var_files, destroy = _catalog_arguments(command, args)
        # The image may be gone from the catalog; that must not block teardown.
        if destroy and positional is None:
            return None
        saved_plan = positional if command == "apply" else None
        if saved_plan is not None:
            saved_image, destroy_only = _saved_plan_image(terraform_bin, root, saved_plan)
            if destroy_only:
                return saved_image
            inputs = [(Path(saved_plan).name, saved_image)]
        else:
            paths = [root / "terraform.tfvars", *sorted(root.glob("*.auto.tfvars"))]
            paths.extend(root / path for path in var_files)
            inputs = [
                (path.name, values)
                for path in dict.fromkeys(paths)
                if (values := read_generated_tfvars(path)) is not None
            ]
        if not inputs:
            if strict:
                print("Warning: no generated image tfvars found for the catalog check", file=sys.stderr)
            return
        images = _read_catalog(catalog)
    except CatalogError as exc:
        if strict:
            raise SystemExit(
                f"Error: cannot compare tfvars with the image catalog: {exc}; "
                "set DIB7_STRICT_CATALOG=0 to continue anyway"
            ) from exc
        print(f"Warning: cannot compare tfvars with the image catalog: {exc}", file=sys.stderr)
        return saved_image
    stale = False
    for source, values in inputs:
        drift = catalog_drift(provider, values, images)
        if drift:
            stale = True
            print(f"Warning: {source}: {drift}", file=sys.stderr)
    if stale and strict:
        action = "regenerate the tfvars and create a new saved plan" if saved_plan is not None else "regenerate the tfvars"
        raise SystemExit(
            f"Error: {action} before continuing, or set "
            "DIB7_STRICT_CATALOG=0 to continue anyway"
        )

    return saved_image

def protect_target(
    provider: str,
    terraform_args: list[str],
    target: str,
    saved_image: dict[str, Any] | None,
) -> list[str]:
    """Bind the selected HashiCorp Vault target to Terraform's actual image inputs."""
    command, *args = terraform_args
    if command not in {"plan", "apply", "destroy", "refresh", "import"} or args in (["-help"], ["--help"], ["-h"]):
        return terraform_args
    try:
        positional, _, destroy = _catalog_arguments(command, args)
    except CatalogError as exc:
        raise SystemExit(f"Error: {exc}") from exc

    if command == "apply" and positional is not None:
        if saved_image is None:
            raise SystemExit("Error: cannot verify the selected HashiCorp Vault target in the saved plan")
        if provider == "openstack":
            image_target = saved_image["image_region"]
        else:
            scope = saved_image["image_scope"]
            image_target = scope.get("vcenter") if isinstance(scope, dict) else None
        if image_target != target:
            raise SystemExit("Error: the selected HashiCorp Vault target does not match the saved plan")
        return terraform_args

    if provider == "openstack":
        target_args = [f"-var=target_region={target}"]
    else:
        target_args = [
            f"-var=target_vcenter_key={target}",
            f"-var=destroy_without_template={str(destroy).lower()}",
        ]
    # Terraform takes the last CLI assignment, after environment and file inputs,
    # and accepts options only before positional arguments such as import's.
    end = _first_positional_index(args)
    return [command, *args[:end], *target_args, *args[end:]]

def run_terraform(
    terraform_bin: str,
    root: Path,
    terraform_args: list[str],
    environment: dict[str, str],
) -> int:
    """Run Terraform from a provider root and report a missing executable."""
    try:
        return subprocess.run(
            [terraform_bin, f"-chdir={root}", *terraform_args],
            env=environment,
        ).returncode
    except FileNotFoundError:
        print(f"Terraform executable not found: {terraform_bin}", file=sys.stderr)
        return 127

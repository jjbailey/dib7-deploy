#!/usr/bin/env python3
# bin/catalog_tfvars.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Shared catalog selection and tfvars generation for provider entry points."""

from __future__ import annotations

import argparse
import json
import os
import re
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

from dib7_paths import default_catalog_path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = default_catalog_path()
LOGICAL_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
EPOCH_VERSION_RE = re.compile(r"^[0-9]+$")
GENERATED_HEADER = "# Generated from the dib7 image catalog. Do not edit by hand."
TFVARS_LINE_RE = re.compile(r"^([a-z_]+) += (.*)$")
HCL_QUOTED_STRING = r'"(?:[^"\\]|\\.)*"'
HCL_STRING_PAIR = rf"({HCL_QUOTED_STRING}) = ({HCL_QUOTED_STRING})"
HCL_STRING_PAIR_RE = re.compile(HCL_STRING_PAIR)
HCL_SCOPE_RE = re.compile(rf"\{{(?: {HCL_STRING_PAIR}(?:, {HCL_STRING_PAIR})* )?\}}")
IMAGE_TARGET_FIELDS = ("logical_name", "artifact_type", "project", "region", "scope")
IMAGE_METADATA_FIELDS = ("architecture", "boot_mode", "ssh_username")

class CatalogError(Exception):
    """An actionable catalog or selector error."""

def _scope_key(image: dict[str, Any]) -> tuple[Any, ...]:
    scope = image.get("scope", {})
    if not isinstance(scope, dict):
        scope = {}
    return (
        image.get("project"),
        image.get("region"),
        tuple(sorted(scope.items())),
    )

def _describe_scope(image: dict[str, Any]) -> str:
    parts = []
    for field in ("project", "region"):
        value = image.get(field)
        if value is not None:
            parts.append(f"{field}={value}")
    scope = image.get("scope", {})
    if isinstance(scope, dict):
        for key, value in sorted(scope.items()):
            parts.append(f"scope.{key}={value}")
    return ", ".join(parts) if parts else "(no recorded scope)"

def _read_catalog(path: Path) -> list[dict[str, Any]]:
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise CatalogError(f"cannot read catalog {path}: {exc}") from exc
    except json.JSONDecodeError as exc:
        raise CatalogError(f"catalog is not valid JSON: {path}: {exc}") from exc

    if not isinstance(document, dict) or document.get("schema_version") != 1:
        raise CatalogError("catalog must be an object with schema_version 1")
    images = document.get("images")
    if not isinstance(images, list) or any(not isinstance(row, dict) for row in images):
        raise CatalogError("catalog images must be an array of objects")
    required_strings = (
        "logical_name",
        "provider",
        "artifact_id",
        "artifact_type",
        "version",
        "architecture",
        "boot_mode",
        "source_build",
        "status",
    )
    allowed_providers = {"aws", "azure", "gcp", "openstack", "vsphere"}
    for index, row in enumerate(images):
        for field in required_strings:
            if not isinstance(row.get(field), str) or not row[field]:
                raise CatalogError(f"images[{index}].{field} must be a non-empty string")
        if row["provider"] not in allowed_providers:
            raise CatalogError(f"images[{index}].provider is not a supported provider")
        if row["status"] not in {"published", "retired"}:
            raise CatalogError(f"images[{index}].status must be published or retired")
        for field in ("project", "region"):
            if field in row and not isinstance(row[field], str):
                raise CatalogError(f"images[{index}].{field} must be a string when present")
        if "ssh_username" in row and (
            not isinstance(row["ssh_username"], str) or not row["ssh_username"].strip()
        ):
            raise CatalogError(f"images[{index}].ssh_username must be a non-empty string")
        if "scope" in row and (
            not isinstance(row["scope"], dict)
            or any(not isinstance(key, str) or not isinstance(value, str) for key, value in row["scope"].items())
        ):
            raise CatalogError(f"images[{index}].scope must be an object of string values")
    return images

def _select_image(
    images: list[dict[str, Any]],
    *,
    provider: str,
    artifact_type: str,
    logical_name: str,
    region: str | None,
    project: str | None,
    scope_selectors: dict[str, str],
) -> dict[str, Any]:
    candidates = [
        row
        for row in images
        if row.get("provider") == provider
        and row.get("artifact_type") == artifact_type
        and row.get("logical_name") == logical_name
        and row.get("status") == "published"
    ]

    if region is not None:
        candidates = [row for row in candidates if row.get("region") == region]
    if project is not None:
        candidates = [row for row in candidates if row.get("project") == project]
    if scope_selectors:
        candidates = [
            row
            for row in candidates
            if isinstance(row.get("scope", {}), dict)
            and all(row.get("scope", {}).get(key) == value for key, value in scope_selectors.items())
        ]

    if not candidates:
        raise CatalogError(
            f"no published {provider}/{artifact_type} entry for {logical_name!r} "
            "matches the supplied scope selectors"
        )

    scopes: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in candidates:
        scopes.setdefault(_scope_key(row), row)
    if len(scopes) > 1:
        available = "; ".join(sorted(_describe_scope(row) for row in scopes.values()))
        raise CatalogError(
            f"{logical_name!r} has entries in multiple target scopes; select one with "
            f"--project, --region, and/or --scope KEY=VALUE. Available: {available}"
        )

    return _latest_image(candidates, logical_name)

def _latest_image(candidates: list[dict[str, Any]], logical_name: str) -> dict[str, Any]:
    if len(candidates) == 1:
        return candidates[0]

    versions = [row.get("version") for row in candidates]
    if any(not isinstance(version, str) or not EPOCH_VERSION_RE.fullmatch(version) for version in versions):
        found = ", ".join(sorted(str(version) for version in versions))
        raise CatalogError(
            f"cannot determine the latest entry for {logical_name!r}: multiple rows have "
            f"non-epoch versions ({found}); publish with a numeric run_id"
        )

    latest_version = max(map(int, versions))
    latest = [row for row in candidates if int(row["version"]) == latest_version]
    if len(latest) != 1:
        raise CatalogError(
            f"catalog has {len(latest)} entries for {logical_name!r} at latest version "
            f"{latest_version}; remove duplicate rows before generating tfvars"
        )
    return latest[0]

def _hcl_string(value: str) -> str:
    # JSON string escaping is compatible with HCL string literals.
    return json.dumps(value, ensure_ascii=False)

def _hcl_scope(scope: dict[str, str]) -> str:
    if not scope:
        return "{}"
    entries = [f"{_hcl_string(key)} = {_hcl_string(value)}" for key, value in sorted(scope.items())]
    return "{ " + ", ".join(entries) + " }"

def _render_tfvars(image: dict[str, Any]) -> str:
    values: list[tuple[str, str]] = [
        ("image_logical_name", _hcl_string(image["logical_name"])),
        ("image_artifact_id", _hcl_string(image["artifact_id"])),
        ("image_artifact_type", _hcl_string(image["artifact_type"])),
        ("image_version", _hcl_string(image["version"])),
        ("image_architecture", _hcl_string(image["architecture"])),
        ("image_boot_mode", _hcl_string(image["boot_mode"])),
        (
            "image_ssh_username",
            _hcl_string(image["ssh_username"]) if image.get("ssh_username") is not None else "null",
        ),
        ("image_project", _hcl_string(image["project"]) if image.get("project") is not None else "null"),
        ("image_region", _hcl_string(image["region"]) if image.get("region") is not None else "null"),
        ("image_scope", _hcl_scope(image.get("scope", {}))),
    ]
    lines = [GENERATED_HEADER]
    lines.extend(f"{name} = {value}" for name, value in values)
    return "\n".join(lines) + "\n"

def read_generated_tfvars(path: Path) -> dict[str, Any] | None:
    """Parse a tfvars file written by this module; return None for any other file.

    Raise CatalogError for a generated file that was edited beyond recognition,
    so that callers cannot mistake it for a hand-written one.
    """
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    if not lines or lines[0] != GENERATED_HEADER:
        return None
    unreadable = CatalogError(f"{path.name} is a generated tfvars file that was edited; regenerate it")
    values: dict[str, Any] = {}
    try:
        for line in lines[1:]:
            if not line.strip():
                continue
            match = TFVARS_LINE_RE.match(line)
            if not match:
                raise unreadable
            name, raw = match.groups()
            if name in values:
                raise unreadable
            if raw == "null":
                values[name] = None
            elif name == "image_scope":
                if not HCL_SCOPE_RE.fullmatch(raw):
                    raise unreadable
                pairs = HCL_STRING_PAIR_RE.findall(raw)
                scope = {json.loads(key): json.loads(value) for key, value in pairs}
                if len(scope) != len(pairs):
                    raise unreadable
                values[name] = scope
            else:
                values[name] = json.loads(raw)
    except json.JSONDecodeError:
        raise unreadable from None
    return values

def catalog_drift(provider: str, tfvars: dict[str, Any], images: list[dict[str, Any]]) -> str | None:
    """Describe how generated tfvars differ from the catalog's current entry, if they do.

    dib7 keeps only the latest row for providers that republish in place,
    so a tfvars file is current only while it names the newest published row
    for its exact target.
    """
    rows = [
        row
        for row in images
        if row["status"] == "published"
        and row["provider"] == provider
        and row["artifact_type"] == tfvars.get("image_artifact_type")
        and row["logical_name"] == tfvars.get("image_logical_name")
        and row.get("project") == tfvars.get("image_project")
        and row.get("region") == tfvars.get("image_region")
        and row.get("scope", {}) == (tfvars.get("image_scope") or {})
    ]
    version = tfvars.get("image_version")
    artifact_id = tfvars.get("image_artifact_id")
    if not rows:
        return (
            f"{tfvars.get('image_logical_name')} version {version} has no published "
            "catalog entry for this target; check the catalog before creating or "
            "replacing instances"
        )
    try:
        latest = _latest_image(rows, tfvars["image_logical_name"])
    except CatalogError as exc:
        return str(exc)
    if latest["version"] != version:
        change = f"the catalog now has version {latest['version']} ({latest['artifact_id']})"
    elif latest["artifact_id"] != artifact_id:
        change = f"its artifact changed from {artifact_id} to {latest['artifact_id']}"
    else:
        changed_fields = [
            field for field in IMAGE_METADATA_FIELDS
            if tfvars.get(f"image_{field}") != latest.get(field)
        ]
        if not changed_fields:
            return None
        change = f"catalog metadata changed ({', '.join(changed_fields)})"
    return (
        f"generated from version {version} ({artifact_id}), but {change}; "
        f"regenerate with bin/generate-{provider}-tfvars.py before creating or "
        "replacing instances"
    )

def _default_output(provider: str, image: dict[str, Any]) -> Path:
    parts = [image["logical_name"]]
    # Keep target geography out of generated filenames so providers use one
    # convention. Project/account and non-location scope still identify the
    # entry. Preserve the same key-value format for non-location scopes across
    # all providers, including vSphere's vCenter and content library.
    for field in ("project",):
        if image.get(field) is not None:
            parts.append(f"{field}-{image[field]}")
    for key, value in sorted(image.get("scope", {}).items()):
        if key.casefold() in {"region", "zone"}:
            continue
        parts.append(f"{key}-{value}")
    filename = "-".join(re.sub(r"[^A-Za-z0-9._-]+", "-", part).strip("-") for part in parts)
    return REPO_ROOT / "inventory" / provider / f"{filename}.tfvars"

def _write_default_output(output: Path, image: dict[str, Any], contents: str) -> None:
    target = {f"image_{field}": image.get(field) for field in IMAGE_TARGET_FIELDS}
    target["image_scope"] = image.get("scope", {})

    stream = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False)
    temporary = Path(stream.name)
    try:
        with stream:
            stream.write(contents)

        # Publish a new file atomically, without racing another generator
        # that selects a different target with the same default filename.
        try:
            os.link(temporary, output)
            return
        except FileExistsError:
            pass

        mode = output.lstat().st_mode
        existing = read_generated_tfvars(output) if stat.S_ISREG(mode) else None
        if existing is None or not target.keys() <= existing.keys():
            raise CatalogError(f"cannot identify the target in {output}. Pass --output to choose a destination")
        if any(existing[name] != value for name, value in target.items()):
            raise CatalogError(f"{output} belongs to a different catalog target. Pass --output to write elsewhere")

        temporary.chmod(stat.S_IMODE(mode))
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)

def _parse_scope_selector(value: str) -> tuple[str, str]:
    if "=" not in value:
        raise argparse.ArgumentTypeError("scope selectors must use KEY=VALUE")
    key, selector_value = value.split("=", 1)
    if not key or not selector_value:
        raise argparse.ArgumentTypeError("scope selectors must use non-empty KEY=VALUE")
    return key, selector_value

def generate(provider: str, artifact_type: str, description: str, argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument("logical_name", help="dib7 logical image name")
    parser.add_argument(
        "--catalog",
        type=Path,
        default=DEFAULT_CATALOG,
        help=f"catalog JSON (default: {DEFAULT_CATALOG})",
    )
    parser.add_argument("--project", help="catalog project selector; for AWS this is the account ID")
    parser.add_argument("--region", help="catalog region selector")
    parser.add_argument(
        "--scope",
        action="append",
        type=_parse_scope_selector,
        default=[],
        metavar="KEY=VALUE",
        help="scope selector; may be repeated",
    )
    parser.add_argument("--output", type=Path, help="output tfvars path (default: scoped path under inventory/<provider>/)")
    args = parser.parse_args(argv)

    if not LOGICAL_NAME_RE.fullmatch(args.logical_name):
        parser.error("logical_name may contain only letters, digits, dot, underscore, and hyphen, and must start with a letter or digit")
    for option, value in (("--project", args.project), ("--region", args.region)):
        if value is not None and not value.strip():
            parser.error(f"{option} must be non-empty when supplied")

    scope_selectors: dict[str, str] = {}
    for key, value in args.scope:
        if key in scope_selectors and scope_selectors[key] != value:
            parser.error(f"conflicting --scope values for {key!r}")
        scope_selectors[key] = value

    try:
        image = _select_image(
            _read_catalog(args.catalog),
            provider=provider,
            artifact_type=artifact_type,
            logical_name=args.logical_name,
            region=args.region,
            project=args.project,
            scope_selectors=scope_selectors,
        )
        output = args.output or _default_output(provider, image)
        output.parent.mkdir(parents=True, exist_ok=True)
        contents = _render_tfvars(image)
        if args.output is None:
            _write_default_output(output, image, contents)
        else:
            output.write_text(contents, encoding="utf-8")
    except (CatalogError, OSError, KeyError, TypeError) as exc:
        print(f"{provider} tfvars generation failed: {exc}", file=sys.stderr)
        return 1

    print(f"Wrote {output} from {provider} catalog version {image['version']} ({_describe_scope(image)})")
    return 0

#!/usr/bin/env python3
# bin/dib7_paths.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""Where dib7 keeps the image catalog and the provider vaults.

This repeats dib7's own rule (bin/reconcile_catalog_common.py there) so
this repo reads the same files dib7 writes. A directory's own variable
wins (DIB7_CATALOG_DIR, DIB7_VAULT_DIR). Otherwise the ARTIFACT_ROOT location
(default /work/dib7) is used when it exists, then the location inside the
sibling dib7 checkout when that exists, and the ARTIFACT_ROOT location
again when neither does. A legacy vault directory must contain a YAML vault.
The catalog check is on the file, so an empty catalogs/ is skipped.
tests/test_dib7_paths.py checks the two copies agree.
"""

from __future__ import annotations

import os
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SOURCE_REPO = REPO_ROOT.parent / "dib7"
DEFAULT_ARTIFACT_ROOT = "/work/dib7"
CATALOG_FILE = "image-catalog.json"

def artifact_root() -> Path:
    return Path(os.environ.get("ARTIFACT_ROOT") or DEFAULT_ARTIFACT_ROOT).expanduser()

def _first_existing(exists, preferred: Path, legacy: Path) -> Path:
    for candidate in (preferred, legacy):
        if exists(candidate):
            return candidate
    return preferred

def default_vault_dir() -> Path:
    override = os.environ.get("DIB7_VAULT_DIR")
    if override:
        return Path(override).expanduser()
    preferred = artifact_root() / "vaults"
    legacy = SOURCE_REPO / "vaults"
    if not preferred.is_dir() and any(path.is_file() for path in legacy.glob("*.yml")):
        return legacy
    return preferred

def default_vault_path(provider: str) -> Path:
    return default_vault_dir() / f"{provider}.yml"

def default_catalog_path() -> Path:
    override = os.environ.get("DIB7_CATALOG_DIR")
    if override:
        return Path(override).expanduser() / CATALOG_FILE
    return _first_existing(Path.is_file, artifact_root() / "catalogs" / CATALOG_FILE,
                           SOURCE_REPO / "catalogs" / CATALOG_FILE)

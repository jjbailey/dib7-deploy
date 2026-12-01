#!/usr/bin/env python3
# tests/test_dib7_paths.py
# vim: set tabstop=4 shiftwidth=4 expandtab:

"""bin/dib7_paths.py finds the catalog and vaults where dib7 keeps them."""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "bin"))

import dib7_paths  # noqa: E402

SOURCE_COMMON = dib7_paths.SOURCE_REPO / "bin" / "reconcile_catalog_common.py"

def populate(root: Path) -> None:
    (root / "vaults").mkdir(parents=True)
    (root / "catalogs").mkdir()
    (root / "catalogs" / "image-catalog.json").write_text("{}")

def paths(env: dict[str, str]) -> tuple[Path, Path]:
    with patch.dict(os.environ, env, clear=True):
        return dib7_paths.default_vault_dir(), dib7_paths.default_catalog_path()

class Dib7PathTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_default_root(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(dib7_paths.artifact_root(), Path("/work/dib7"))

    def test_existing_artifact_root_wins(self) -> None:
        populate(self.root)
        self.assertEqual(paths({"ARTIFACT_ROOT": str(self.root)}),
                         (self.root / "vaults", self.root / "catalogs" / "image-catalog.json"))

    def test_missing_artifact_root_falls_back_to_sibling_checkout(self) -> None:
        source = self.root / "legacy"
        populate(source)
        artifact_root = self.root / "artifacts"
        env = {"ARTIFACT_ROOT": str(artifact_root)}
        with patch.object(dib7_paths, "SOURCE_REPO", source):
            self.assertEqual(paths(env), (
                artifact_root / "vaults", source / "catalogs" / "image-catalog.json",
            ))
            (source / "vaults" / "aws.yml").touch()
            self.assertEqual(paths(env), (
                source / "vaults", source / "catalogs" / "image-catalog.json",
            ))
            (artifact_root / "vaults").mkdir(parents=True)
            self.assertEqual(paths(env)[0], artifact_root / "vaults")

    def test_own_variable_wins(self) -> None:
        populate(self.root)
        env = {"ARTIFACT_ROOT": str(self.root), "DIB7_VAULT_DIR": "/elsewhere/vaults",
               "DIB7_CATALOG_DIR": "/elsewhere/catalogs"}
        self.assertEqual(paths(env), (Path("/elsewhere/vaults"),
                                      Path("/elsewhere/catalogs/image-catalog.json")))

@unittest.skipUnless(SOURCE_COMMON.is_file(), "requires the sibling dib7 checkout")
class MatchesSourceRepoTests(unittest.TestCase):
    """The copy here resolves what dib7 itself resolves."""

    @classmethod
    def setUpClass(cls) -> None:
        spec = importlib.util.spec_from_file_location("source_repo_common", SOURCE_COMMON)
        assert spec is not None and spec.loader is not None
        cls.source = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.source)

    def source_paths(self, env: dict[str, str]) -> tuple[Path, Path]:
        with patch.dict(os.environ, env, clear=True):
            return self.source.default_vault_dir(), self.source.default_catalog_path()

    def test_same_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases = {
                "fallback": {"ARTIFACT_ROOT": str(root)},
                "override": {"ARTIFACT_ROOT": str(root), "DIB7_VAULT_DIR": "/x/v",
                             "DIB7_CATALOG_DIR": "/x/c"},
                "live": {},
            }
            for name, env in cases.items():
                with self.subTest(name):
                    self.assertEqual(paths(env), self.source_paths(env))
            populate(root)
            env = {"ARTIFACT_ROOT": str(root)}
            self.assertEqual(paths(env), self.source_paths(env))

if __name__ == "__main__":
    unittest.main()

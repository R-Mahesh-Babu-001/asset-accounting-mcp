"""Regression tests for locked/pinned Render dependencies (M-3)."""

from __future__ import annotations

import pathlib
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[2]


class TestLockedDependencies(unittest.TestCase):
    def test_render_build_requires_hashes_to_fail_unpinned_installs(self) -> None:
        render_yaml = (ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertIn("pip install --require-hashes -r requirements.txt", render_yaml)

    def test_requirements_txt_is_fully_pinned_and_hashed(self) -> None:
        lines = (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
        pkg_lines = [
            line.strip()
            for line in lines
            if line.strip()
            and not line.strip().startswith("#")
            and not line.strip().startswith("--hash=")
        ]
        self.assertGreater(len(pkg_lines), 10)
        for pkg in pkg_lines:
            self.assertRegex(
                pkg,
                r"^[A-Za-z0-9_.\-]+==[^;\s\\]+",
                f"Unpinned dependency in requirements.txt: {pkg!r}",
            )
        hash_lines = [line for line in lines if "--hash=sha256:" in line]
        self.assertGreaterEqual(len(hash_lines), len(pkg_lines))


if __name__ == "__main__":
    unittest.main()

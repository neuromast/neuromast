"""State and coordination files stay private for both new and upgraded sites."""

import os
import stat
from pathlib import Path

import pytest

from neuromast.fleet import Fleet

from .test_runtime import candidate, setup


@pytest.mark.parametrize("mask", [0, 0o022, 0o077])
def test_owner_files_ignore_permissive_creation_masks(tmp_path: Path, mask: int) -> None:
    initial = os.umask(mask)
    try:
        setup(tmp_path)
        with Fleet(tmp_path) as fleet, fleet.supervisor():
            revision = fleet.plan(candidate("owner_files"))["revision"]
            assert fleet.deploy(revision)["outcome"] == "ok"
            assert fleet.status()["watching"]
        files = list(tmp_path.iterdir())
        assert {"site.json", "fleet.sqlite", "runner.lock", "watch.lock"} <= {p.name for p in files}
        assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in files)
    finally:
        os.umask(initial)


def test_legacy_permissions_are_narrowed_without_replacing_active_locks(tmp_path: Path) -> None:
    setup(tmp_path)
    with Fleet(tmp_path) as original, original.supervisor():
        assert original.status()["watching"]
        paths = [tmp_path / name for name in ("runner.lock", "watch.lock", "fleet.sqlite")]
        original_files = [path.stat().st_ino for path in paths]
        for path in paths:
            path.chmod(0o644)
        with Fleet(tmp_path) as upgraded:
            assert upgraded.status()["watching"]
            assert all(stat.S_IMODE(p.stat().st_mode) == 0o600 for p in paths)
            assert [path.stat().st_ino for path in paths] == original_files

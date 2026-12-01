"""The order of operations in `write_atomic` (flush the file, rename, flush the folder) and its flush failure paths (AC-1).

A flush cannot be seen from outside the process, so this is the one place a test checks how the write is done: the order is the behavior.
"""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest

from shared.dataset import write_atomic


def record_steps(monkeypatch: pytest.MonkeyPatch, folder: Path, fail_on: str | None = None) -> list[str]:
    """Wrap fsync and replace (the real ones still run) and return the steps seen, in order."""
    steps: list[str] = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd: int) -> None:
        mode = os.fstat(fd).st_mode
        what = "fsync folder" if stat.S_ISDIR(mode) else "fsync file"
        if stat.S_ISDIR(mode):
            assert os.path.samestat(os.fstat(fd), folder.stat())  # the folder holding the target
        else:
            (tmp,) = folder.glob(".tmp-*")  # the one temp file beside the target is what gets flushed ...
            assert os.path.samestat(os.fstat(fd), tmp.stat())
            assert (
                tmp.read_text(encoding="utf-8") == "new content"
            )  # ... and already holds everything (flushed from Python)
        steps.append(what)
        if what == fail_on:
            raise OSError("disk trouble")
        real_fsync(fd)

    def replace(src: str | Path, dst: str | Path) -> None:
        assert Path(src).parent == folder and Path(src).name.startswith(".tmp-")  # the temp file, beside the target
        steps.append("rename")
        real_replace(src, dst)

    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    return steps


@pytest.mark.parametrize("existing", [None, "old content"], ids=["new target", "replacing a target"])
def test_the_file_is_flushed_before_the_rename_and_the_folder_after_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: str | None
) -> None:
    target = tmp_path / "data.json"
    if existing is not None:
        target.write_text(existing, encoding="utf-8")
    steps = record_steps(monkeypatch, tmp_path)
    write_atomic(target, "new content")
    assert steps == ["fsync file", "rename", "fsync folder"]
    assert target.read_text(encoding="utf-8") == "new content"
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]


@pytest.mark.parametrize("existing", [None, "old content"], ids=["new target", "replacing a target"])
def test_a_failed_file_flush_leaves_the_target_as_it_was_and_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: str | None
) -> None:
    target = tmp_path / "data.json"
    if existing is not None:
        target.write_text(existing, encoding="utf-8")
    steps = record_steps(monkeypatch, tmp_path, fail_on="fsync file")
    with pytest.raises(OSError, match="disk trouble"):
        write_atomic(target, "new content")
    assert steps == ["fsync file"]  # nothing was renamed
    assert (target.read_text(encoding="utf-8") if target.exists() else None) == existing
    assert [p.name for p in tmp_path.iterdir()] == ([] if existing is None else ["data.json"])


def test_a_failed_folder_flush_reaches_the_caller_after_the_target_holds_the_new_content_with_no_temp_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "data.json"
    target.write_text("old content", encoding="utf-8")
    steps = record_steps(monkeypatch, tmp_path, fail_on="fsync folder")
    with pytest.raises(OSError, match="disk trouble"):
        write_atomic(target, "new content")
    assert steps == ["fsync file", "rename", "fsync folder"]
    assert (
        target.read_text(encoding="utf-8") == "new content"
    )  # the rename had happened: whole new content, never partial
    assert [p.name for p in tmp_path.iterdir()] == ["data.json"]

# atomic-write-fsync: design

Spec: `claude-workspace/specs/gcg-toolkit/atomic-write-fsync/spec.md` (approved 2026-12-01; toolkit issue #37)

## Approach
`write_atomic` keeps its shape (guard, make folder, temp file in the target's folder, rename) and gains two flushes: the temp file is flushed to disk (`f.flush()` then `os.fsync(f.fileno())`) after the bytes are written and before `os.replace`, and the target's folder is flushed after `os.replace` (open the folder read-only with `os.open(folder, os.O_RDONLY)`, `os.fsync`, close). The ordinary `os.fsync` is used, not `F_FULLFSYNC` (owner's decision in the spec). The folder flush needs no portability code: opening a directory read-only and fsyncing it works on macOS and Linux, the only platforms the toolkit runs on; no new dependency.

Failure semantics:
- File flush fails (before the rename): the existing `except BaseException` path removes the temp file and re-raises. The target was never touched, so it is as it was, no `.tmp-` file remains, and the error reaches the caller.
- Folder flush fails (after the rename): the rename already happened, so the target holds the new content and the temp name no longer exists. Nothing can be rolled back (the old content is gone; restoring it would need another write that could itself fail) and there is nothing to clean up (the existing `unlink(missing_ok=True)` is a harmless no-op). Decision: the error is re-raised to the caller through the same path, the target is left holding the complete new content, and no temp file remains. Why raise rather than swallow: the caller asked for a durable write and did not get the guarantee, so it must be told; the content is whole either way (old or new, never partial), which is the property the spec protects. This is the one place the spec's "target is left as it was" cannot hold, because it is only achievable before the rename; the spec's own wording ("fails like any other write failure ... error reaches the caller") is met.

Alternative rejected: a helper per step, or a flag to skip flushing. One path, always flushed (simplest thing that meets AC-1).

## Files and interfaces
- `shared/dataset.py`: `write_atomic(path, text)` signature unchanged; adds the file flush before `os.replace` and a private `_fsync_folder(folder: Path) -> None` called after it. Module docstring unchanged except none needed.
- `shared/test_atomic_write_fsync.py` (new, the one new test module): order and failure tests.
- `.claude/rules/atomic-write.md`, `docs/tool-pattern.md` (line on "written atomically"), `docs/testing.md` only if it states how writes are made (it describes the guard only, so no change expected): mention the flush before the rename and of the folder after. `shared/fetch.py` module docstring line "Cache writes are atomic (temp file, then rename)": add the flush wording.

## Tests
All in `shared/test_atomic_write_fsync.py`, on a `tmp_path` folder (never the real `~/.gcg`), recording calls by wrapping `os.fsync` and `os.replace` in `shared.dataset`; the real calls still run.
- AC-1
  - File content is flushed before the rename (happy): recorded order is fsync of the temp file, then replace; the fsync'd file is the `.tmp-` file in the target's folder.
  - Folder is flushed after the rename (happy): order is file fsync, replace, folder fsync; the last fsync is of the target's folder (checked by the fd's directory identity via `os.fstat` st_ino vs the folder's).
  - Bytes and result unchanged (happy): the target holds exactly the text written, and only the target is in the folder afterwards.
  - Replacing an existing target (warm) and creating a new one (empty): both follow the same order.
  - File flush raises (unhappy): `OSError` reaches the caller, the old target bytes are unchanged, no `.tmp-` file remains, and no rename was attempted.
  - File flush raises with no earlier target (unhappy, empty): no target is created, no temp file.
  - Folder flush raises (unhappy): `OSError` reaches the caller, the target holds the new content in full, no `.tmp-` file remains.
  - Real-data guard still first (unhappy): existing `shared/test_real_data_guard.py` covers it unchanged; no new test.
- Existing tests (stores, fetcher, dataset, interruption and failed-write tests in `test_catalog_refresh.py` and `test_export.py`) pass unchanged.

## Risks
- Every save waits for the disk (milliseconds; largest writes are a few MB once per command). Noticed if the suite slows noticeably; the full suite will show it.
- `os.fsync` on macOS does not force the drive cache (out of scope per spec).
- A folder-flush failure raises although the target holds the new content (see Approach). Callers that retry a failed write simply rewrite the same content; stores treat any write error as a failed command.
- Existing tests that wrap `os.replace` / `os.fdopen` (`test_catalog_refresh.py`, `test_export.py`) keep working: they pass through the real objects, and `fdopen` wrappers raise before the flush.
- Writers outside the helper (search of non-test code for `write_text`, `write_bytes`, `open(`, `mkstemp`, `os.replace`, `shutil`): only two, both user-requested output files, not data files: `tools/gundam_collection/cli.py` (`buy --export` Mass Entry text list) and `tools/gundam_packages/cli.py` (`report --out` markdown), plus `docs/wiki/build.py` (generated docs pages). They are left unchanged (out of scope: the spec covers data files and the helper). Everything else goes through `write_atomic` (stores, `price_refresh.py`, `shared/fetch.py`).
- Contracts made stricter: none.

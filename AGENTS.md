# Building Uoink

Read [CONTRIBUTING.md](CONTRIBUTING.md) and the [CI workflow](.github/workflows/ci.yml).
Work in your assigned checkout. Keep private data, machine paths and credentials out of commits.
Follow [verify.md](verify.md) before calling a change done.
Use [REVIEW.md](REVIEW.md) to decide whether it can merge.

## Protect the library

- Before importing `server` or running tests, set `UOINK_ISOLATED_PROFILE` to a fresh
  absolute directory and `UOINK_ISOLATED_PORT` to a free loopback port other than 5179.
  If your brief provides `safe.sh`, use it to set both. Give concurrent runs separate profiles and ports.
  See [isolation settings](uoink_install_isolation.py) for the supported options.
- Run `python uoink_cli.py` from the checkout. Use offline fixtures for automated
  tests. Never point a test at an installed user's library or active queue.

## Change one behavior at a time

- Follow the action from its entry point to the saved result. Check other callers
  and files that changed together in Git. Try uncertain assumptions on a small fixture first.
- Give parallel changes separate owners and isolated data. Record the revision under
  test. Rerun affected checks if the code changes during a test run.
- Reproduce a bug on the base, then run the same case after the fix. Keep the regression
  test. Explain which requirement changed before editing an existing assertion.
- Preserve successful parts of a save. Check the returned JSON, CLI exit status and
  saved item together. An X post can have `ok: true` for the text and `partial: true`
  for a failed video. See [CLI outcomes](docs/cli.md).
- When a job can resume, interrupt it and reopen the same isolated profile.
  Check that retrying preserves completed work and shelf memberships without duplicates.
  For reports and exports, compare source IDs and list omissions. Equal totals can hide a swap.

## Run the checks that cover your change

Run the fast lane before every push. It needs [uv](https://docs.astral.sh/uv/) and
Node.js. It builds its own Python 3.11 with CI's packages, gives each run a disposable
library and port, and runs all but 14 of about 14,590 tests in 6 to 10 minutes on a
16-thread Windows PC. With the processor already full, some tests time out. Rerun
those when it is quieter before you blame the change.

```sh
python scripts/run_tests.py
```

While you work, start with the tests for the changed code and its callers. These
commands cover capture and research, then packaging and upgrades.

```sh
python scripts/run_tests.py tests/cli/test_note_roundtrip.py
python scripts/run_tests.py tests/test_partial_saves.py tests/test_capture_queue_lane.py tests/test_audit_coverage.py
python scripts/run_tests.py tests/test_installer_files_complete.py tests/test_install_receipt_schema_target.py
```

- Run `python scripts/run_tests.py --full` when you change the installer or its
  receipt kit, helper start, stop or restart, the job queue, stdio or HTTP serving,
  a migration, or the test setup. CI runs everything on Windows and Ubuntu either way.
- To save time, the fast lane starts most new databases from a migrated copy. `--full`
  and CI replay every migration in every test.
- The slow tests are listed in `tests/slow_tests.txt`, each with a reason. Naming a
  file, or narrowing a run with `-k`, `--lf` or `PYTEST_ADDOPTS`, keeps the slow tests
  in. Before adding an entry, try to remove the wait. Never list a test because it fails.
- CI and `--full` make two passes. The tests in `tests/alone_tests.txt` hold the app to
  a real time limit, so they run second, one at a time. Keep the limit. Don't raise it.
- Each file must also pass alone in a fresh process, because workers start wherever
  the last file ended.
- Tests run in parallel, one file per worker. Take a free port and `tmp_path` in new
  tests. A fixed port, a shared folder or a machine-wide name will collide.
- On Windows, don't use a virtual environment. Its `python.exe` starts the real one
  as a child, which breaks the process and port checks.

- For a new top-level runtime module, update the input, copy and compile steps in
  `build.ps1`, plus `installer/uoink.iss`, `installer/verify_install.ps1` and
  `scripts/mac/payload.json`. For modules in packages, check that Git tracks the
  new files and each platform includes the package. Verify the installed copy.
- For a migration, update `CURRENT_SCHEMA_TARGET` in `scripts/install_receipt/constants.py`
  and `inventory_installed` in `scripts/install_receipt/launcher.py`. Check that Git tracks
  the SQL file and that it reaches each installer. Test a fresh database and a populated upgrade.
- For MCP changes, check the affected clients, schemas and tool descriptions in
  `.mcpb/manifest.json` against the registry in `uoink_mcp_tools.py`. Run
  `python scripts/check_mcp_inventory.py` and `python scripts/build_agent_kit.py --check`.
  For description-only changes, follow the [metadata refresh](docs/GLAMA-BUILD.md)
  and review the fixture diff. If an input changed, verify the new contract with
  the client before updating expected results.
- Before handoff, check the combined diff and the changed user flow. Run the full
  applicable suites from CI. Compare failures with the base by cause and output.
  Investigate intermittent failures even when a rerun passes.
- When a repeat failure slips through, add a check that catches it. If a command here
  changes, run its replacement from a fresh checkout and update this guide.
- In the PR, record the behavior change, checks and results, failed approaches worth
  remembering and any untested platforms. Separate source, installed and live results.

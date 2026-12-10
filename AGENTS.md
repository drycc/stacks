# AGENTS.md

Binary package build farm for `install-stack`. Each directory under
`stacks/` is one "stack" (a toolchain or service binary), built inside
the buildpack-dep container and uploaded to OSS as
`stacks/<stack>/<stack>-<version>-linux-<arch>-<flavour>.tar.gz`.

## Adding a stack

Two files only; everything else (planner, cleaner, tag workflow,
failure issues) is stack-agnostic:

1. `stacks/<name>/build.sh` — implement `build()`, place payload files
   under `${DATA_DIR}/bin`, end with `build-stack "${1}"`. Source
   `/usr/bin/stack-utils` for the helpers. Prefer downloading upstream
   prebuilt binaries over building from source; build from source only
   when upstream publishes no binaries (mongodb_exporter) or the build
   needs custom options (haproxy, mysql).
2. `scripts/checker.py` → `repo_info_table` — one entry for upstream
   version discovery. `tests/test_checker.py::RepoInfoTableTest`
   enforces an exact match between entries and `stacks/` directories,
   so adding one without the other fails the suite.

Watch out for tag naming: `normalize_version` strips the leading
alphabetic prefix and stops at the first digit. A tag like
`mountpoint-s3-1.25.0` normalizes to the wrong version (`3.1.25.0`);
match only tags whose prefix strips cleanly (the `v1.25.0` style) and
lock the pattern with a tag-pattern test.

Also watch out for stacks whose binaries are not GitHub release
assets: upstream tags can land days before the artifacts are
uploaded (mountpoint-s3 publishes to S3 only when the release is
cut, and S3 answers anonymous requests for missing keys with 403
AccessDenied, not 404). Give those entries a `source_url` so
discovery HEAD-checks the real download URL and skips tags whose
artifacts are not published yet.

## Binary stripping is central, never per-stack

`build-stack` (in `scripts/stack-utils`) runs `strip-stack-payload`
between the dependency scan and packaging: every ELF executable and
shared object under `${DATA_DIR}` is stripped, selected by `file(1)`
type. Relocatable objects (`.o`), static archives (`.a`), scripts,
symlinks and **foreign-architecture ELF files** are skipped, and a
strip failure aborts the build before packaging. Foreign-arch ELF
files are skipped because they are payload data, not host binaries
(go's source tree ships riscv64/ppc64be test fixtures under
`src/**/testdata`), and the native strip cannot parse them; the host
machine string (`x86-64`/`ARM aarch64` from `file(1)`) gates the
selection.

- Do **not** add `strip`/`strip-<stack>-binaries` calls to individual
  `stacks/*/build.sh` — the central pass already covers the payload,
  including downloaded prebuilt binaries. mysql's local helper was
  removed for exactly this reason.
- Do **not** reintroduce `upx`. It compressed harder than strip but
  cost ~400ms startup, +40% non-reclaimable RSS (the self-extracting
  stub decompresses into private anonymous pages), and an RWX section
  that trips EDR scanners. strip removes only symbol tables and DWARF
  debug sections; the dynamic symbol table stays, so runtime behaviour
  is unchanged. Verified by building and running stripped rustfs,
  prometheus and geesefs binaries.
- strip is a post-processing step on the finished ELF, not a compile
  flag: that is why it lives in the packaging pipeline, where it also
  covers stacks that only download upstream binaries.

## Development

Run the full suite before committing:

```bash
./build.sh test          # requires podman: builds buildpack-dep and runs everything
# or directly:
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v
for test_script in tests/test_*.sh; do bash "$test_script"; done
```

Tests are pure and offline: shell tests replace external commands with
recorders, Python tests inject fake sessions. Never make a test hit the
network or the package manager. New stack behaviour needs a failing
test first (TDD); see `tests/test_stack_utils.sh` for the recorder
patterns.

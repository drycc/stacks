# gVisor Stack Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `gvisor` stack that packages upstream's prebuilt release tarball (`runsc`, `containerd-shim-runsc-v1`, and the `gvisor-bin/` sidecar directory) with version discovery from `release-YYYYMMDD.N` tags.

**Architecture:** Download-only stack following the prometheus/wal-g pattern: `stacks/gvisor/build.sh` maps the build arch to upstream's asset naming, downloads the `.tar.bz2` release asset, and extracts the whole archive into `${DATA_DIR}/bin` unchanged — `gvisor-bin/` stays a subdirectory next to `runsc` because runsc locates it relative to its own executable at runtime. `scripts/checker.py` gains one `repo_info_table` entry whose `match` regex accepts exactly the tags the URL can reconstruct.

**Tech Stack:** Bash (stack build), Python 3 + unittest (checker tests), Bash recorder-style shell tests.

**Spec:** `docs/superpowers/specs/2026-12-11-gvisor-stack-design.md`

## Global Constraints

- Two-file rule: only `stacks/gvisor/build.sh` and the `gvisor` entry in `scripts/checker.py`'s `repo_info_table` change; no other repo files. (`RepoInfoTableTest` enforces the exact set equality — both must land together.)
- Payload layout: the whole upstream archive is extracted into `${DATA_DIR}/bin` with `gvisor-bin/` preserved as a subdirectory of `bin/`, next to `runsc` and `containerd-shim-runsc-v1`. Never flattened or moved elsewhere.
- No local `strip`/`strip-<stack>-binaries` calls in `build.sh` — the central `strip-stack-payload` pass covers the payload recursively (AGENTS.md rule).
- Download the `.tar.bz2` asset, not `.tar.zstd`: the buildpack-dep image installs `bzip2` (Dockerfile) but no `zstd`.
- Download URL reconstructs the upstream tag as `release-${STACK_VERSION}` where `STACK_VERSION` is the normalized version (e.g. tag `release-20261207.3` → version `20261207.3` → URL `.../download/release-20261207.3/...`).
- Arch mapping: `amd64`→`x86_64` and `arm64`→`aarch64` (both differ from `OS_ARCH`).
- `match` pattern is `^release-[0-9]{1,}\.[0-9]{1,}$` — `normalize_version("release-20261207.3")` strips the alphabetic prefix cleanly to `"20261207.3"`; tags without the point-release component or with suffixes must be rejected (their versions cannot reconstruct a downloadable URL).
- Tests are pure and offline: Python tests use the existing `FakeSession`/`edge` helpers; the shell test uses recorder stubs for `curl` and real `tar` on a locally built fixture (requires `bzip2` on the test host — present on this machine and in the buildpack-dep image).
- Do not run `git commit`, `git push`, or other git mutations without separate explicit user confirmation; checkpoints below are test/diff reviews, not automatic commits (project convention).

## Review Focus

- `gvisor-bin/` must survive extraction as a subdirectory of `bin/` — flattening it breaks runsc, which locates `gvisor-bin/` next to its own binary: pinned by the Task 1 shell test's layout assertions.
- Both arch mappings are needed (unlike mountpoint-s3/wal-g which each remap only one arch); a missing `aarch64` mapping 404s on arm64 builds: pinned by the Task 1 shell test looping `amd64` and `arm64`.
- The URL must rebuild the `release-` tag from the normalized version — a bare `${STACK_VERSION}` URL 404s: pinned by the Task 1 shell test's exact curl-command assertion.
- Tags that normalize badly (no point component, suffixes) must never become build requests, because their reconstructed URL does not exist: pinned by the Task 1 tag-pattern and discovery tests.
- Discovery output for `release-20261207.3` must be version `20261207.3` with upstream tag preserved: pinned by the Task 1 discovery test.

---

### Task 1: gvisor stack — discovery entry, build script, and tests

**Files:**
- Modify: `scripts/checker.py` (insert one entry into `repo_info_table` after the `grafana` entry, lines ~100-104)
- Create: `stacks/gvisor/build.sh`
- Modify: `tests/test_checker.py` (add `GvisorTagPatternTest` and `GvisorDiscoveryTest` near the other per-stack tag-pattern/discovery classes)
- Modify: `tests/test_stack_builds.sh` (add `test_gvisor_installs_prebuilt_release_layout`, register it in `main()`)

**Interfaces:**
- Produces: `repo_info_table["gvisor"] == {"name": "gvisor", "type": "github", "owner": "gvisor", "match": r"^release-[0-9]{1,}\.[0-9]{1,}$"}`.
- Produces: `stacks/gvisor/build.sh` — standard stack shape (`source /usr/bin/stack-utils`, `build()` starting with `generate-stack-path`, ends with `build-stack "${1}"`); consumes `STACK_VERSION` and `OS_ARCH` from the environment; payload lands under `${DATA_DIR}/bin`.

- [ ] **Step 1: Write the failing Python tests**

Add to `tests/test_checker.py`, after `WalGTagPatternTest` (ends at line 497, before `VersionSeriesTest`):

```python
class GvisorTagPatternTest(unittest.TestCase):
    """gVisor tags point releases as release-<yyyymmdd>.<n>. The leading
    alphabetic prefix strips cleanly (normalize_version stops at the first
    digit), so "release-20261207.3" normalizes to "20261207.3". The pattern
    must reject tags without the point-release component or with pre-release
    suffixes: build.sh reconstructs the download URL as
    release-${STACK_VERSION}, so a version those tags normalize to has no
    published archive."""

    def setUp(self):
        self.pattern = checker.repo_info_table["gvisor"]["match"]

    def test_matches_stable_release_tags(self):
        for tag in [
            "release-20261207.0",
            "release-20261207.3",
            "release-20261123.2",
            "release-20250101.10",
        ]:
            with self.subTest(tag=tag):
                self.assertIsNotNone(re.fullmatch(self.pattern, tag))

    def test_rejects_unstable_or_malformed_tags(self):
        for tag in [
            "release-20261207",
            "20261207.3",
            "release-20261207.3-rc1",
            "release-20261207.3.4",
            "master",
        ]:
            with self.subTest(tag=tag):
                self.assertIsNone(re.fullmatch(self.pattern, tag))

    def test_normalizes_to_the_point_release_version(self):
        self.assertEqual(
            checker.normalize_version("release-20261207.3"), "20261207.3"
        )
```

Add a discovery test after `HaproxyDiscoveryTest` (ends at line 211; it needs no `setUp`/`tearDown` — it passes the fake session explicitly, like `HaproxyDiscoveryTest`):

```python
class GvisorDiscoveryTest(unittest.TestCase):
    def test_discovers_normalized_point_releases(self):
        self.assertIn("gvisor", checker.repo_info_table)
        edges = [
            edge("release-20261207.3", "a3", "2026-12-10T12:32:33Z"),
            edge("release-20261207.2", "a2", "2026-12-09T11:05:29Z"),
            edge("release-20261207", "a1", "2026-12-08T10:00:00Z"),  # unmatched
        ]
        candidates = checker.discover_candidates("gvisor", session=github_session(edges))
        self.assertEqual(
            [candidate["version"] for candidate in candidates],
            ["20261207.3", "20261207.2"],
        )
        self.assertEqual(candidates[0]["upstream"], "release-20261207.3")
```

- [ ] **Step 2: Run Python tests to verify RED**

Run: `.venv/bin/python -m unittest discover -s tests -p 'test_checker.py' -v 2>&1 | tail -20`
Expected: FAIL — the two new classes error with `KeyError: 'gvisor'` in `setUp`/`test_discovers_normalized_point_releases`. All pre-existing tests still pass.

- [ ] **Step 3: Write the failing shell test**

Add to `tests/test_stack_builds.sh` (after `test_wal_g_installs_prebuilt_pg_release_binary`, before `main()`), and register `test_gvisor_installs_prebuilt_release_layout` in `main()`:

```bash
test_gvisor_installs_prebuilt_release_layout() {
  # gVisor releases a multi-file layout: runsc and the containerd shim at
  # the top level plus sidecar binaries under gvisor-bin/, which runsc
  # locates next to its own executable at runtime. The build must download
  # the arch-correct prebuilt archive (assets are named x86_64/aarch64,
  # unlike OS_ARCH) and preserve that layout under bin/.
  local root rc arch expected_arch case_rc
  rc=0
  for arch in amd64 arm64; do
    if [ "${arch}" = "amd64" ]; then expected_arch="x86_64"; else expected_arch="aarch64"; fi
    root="$(mktemp -d)"
    CASE_ROOT="${root}"
    DATA_DIR="${root}/data"
    STACK_VERSION="20261207.3"
    OS_ARCH="${arch}"
    mkdir -p "${DATA_DIR}/bin" "${root}/fixture/gvisor-bin" "${root}/work"
    printf '#!/bin/sh\n' > "${root}/fixture/runsc"
    printf '#!/bin/sh\n' > "${root}/fixture/containerd-shim-runsc-v1"
    printf 'sentry\n' > "${root}/fixture/gvisor-bin/gvisor_sentry"
    tar -cjf "${CASE_ROOT}/gvisor.tar.bz2" -C "${root}/fixture" .
    (
      set -e
      cd "${root}/work"
      function . {
        if [ "${1:-}" = "/usr/bin/stack-utils" ]; then
          :
        else
          builtin . "$@"
        fi
      }
      build-stack() { build "$@"; }
      generate-stack-path() { :; }
      curl() {
        local output="" url="${*: -1}"
        printf 'curl %s\n' "$*" >> "${CASE_ROOT}/commands"
        while [ "$#" -gt 0 ]; do
          if [ "$1" = "-o" ]; then output="$2"; shift 2; else shift; fi
        done
        case "${url}" in
          *"releases/download/release-20261207.3/gvisor-${expected_arch}.tar.bz2")
            command cp "${CASE_ROOT}/gvisor.tar.bz2" "${output}"
            ;;
          *)
            return 2
            ;;
        esac
      }
      . "${SCRIPT_DIR}/stacks/gvisor/build.sh" "${root}/dist"
    ) > "${root}/out.log" 2>&1
    case_rc=$?
    if [ "${case_rc}" -ne 0 ]; then
      echo "  gvisor ${arch} prebuilt build failed" >&2
      cat "${root}/out.log" >&2
      rc=1
    elif ! grep -Fqx "curl -fsSL -o gvisor.tar.bz2 https://github.com/gvisor/gvisor/releases/download/release-20261207.3/gvisor-${expected_arch}.tar.bz2" "${root}/commands"; then
      echo "  gvisor ${arch} did not download the ${expected_arch} release archive" >&2
      cat "${root}/commands" >&2
      rc=1
    elif [ ! -f "${DATA_DIR}/bin/runsc" ] || [ ! -f "${DATA_DIR}/bin/containerd-shim-runsc-v1" ] || [ ! -f "${DATA_DIR}/bin/gvisor-bin/gvisor_sentry" ]; then
      echo "  gvisor ${arch} did not preserve the installed layout" >&2
      find "${DATA_DIR}" -type f -print >&2
      rc=1
    elif grep -nE 'strip[ (]' "${SCRIPT_DIR}/stacks/gvisor/build.sh"; then
      echo "  gvisor build contains local strip logic" >&2
      rc=1
    fi
    rm -rf "${root}"
  done
  report "gvisor installs the prebuilt release layout per arch" "${rc}"
}
```

Notes: `tar` and `mkdir`/`rm` run for real (the fixture is a genuine local bz2 archive), only `curl` is stubbed; the subshell runs in `${root}/work` so `gvisor.tar.bz2` lands there.

- [ ] **Step 4: Run the shell test to verify RED**

Run: `bash tests/test_stack_builds.sh`
Expected: FAIL — `FAIL: gvisor installs the prebuilt release layout per arch` (sourcing `stacks/gvisor/build.sh` fails: file does not exist). All other cases still PASS.

- [ ] **Step 5: Implement the checker entry and the build script**

Insert into `repo_info_table` in `scripts/checker.py` after the `"grafana"` entry (keeping the g-cluster together):

```python
    "gvisor": {
        "name": "gvisor",
        "type": "github",
        "owner": "gvisor",
        "match": r"^release-[0-9]{1,}\.[0-9]{1,}$",
    },
```

Create `stacks/gvisor/build.sh` (executable bit not required by the framework — top-level build.sh runs `./build.sh`, so set `+x` like every sibling stack):

```bash
#!/bin/bash

# Load stack utils
. /usr/bin/stack-utils

# Implement build function
function build() {
  generate-stack-path
  # Release assets are named x86_64/aarch64 rather than amd64/arm64.
  case "${OS_ARCH}" in
    amd64) OS_ARCH="x86_64" ;;
    arm64) OS_ARCH="aarch64" ;;
  esac

  BIN_DIR="${DATA_DIR}"/bin
  mkdir -p "${BIN_DIR}"

  # The release tarball ships runsc, the containerd shim and the sidecar
  # binaries under gvisor-bin/, which runsc locates next to its own
  # executable at runtime: extract the whole layout into bin unchanged.
  # STACK_VERSION is the normalized tag version, so rebuild the release-
  # prefixed tag for the download URL.
  curl -fsSL -o gvisor.tar.bz2 https://github.com/gvisor/gvisor/releases/download/release-${STACK_VERSION}/gvisor-${OS_ARCH}.tar.bz2
  tar -xjf gvisor.tar.bz2 -C "${BIN_DIR}"
  rm -f gvisor.tar.bz2
}

# call build stack
build-stack "${1}"
```

- [ ] **Step 6: Run both suites to verify GREEN**

Run: `.venv/bin/python -m unittest discover -s tests -p 'test_checker.py' -v 2>&1 | tail -5`
Expected: OK — including `GvisorTagPatternTest`, `GvisorDiscoveryTest`, and `RepoInfoTableTest` (the `stacks/gvisor` directory now matches the table entry).

Run: `bash tests/test_stack_builds.sh`
Expected: all cases PASS, ending `20 passed, 0 failed` (19 existing + 1 new).

- [ ] **Step 7: Review the checkpoint**

Run: `git status --short && git diff -- scripts/checker.py tests/test_checker.py tests/test_stack_builds.sh && ls -l stacks/gvisor/`
Expected: exactly the four files from this task touched; the diff contains no unrelated changes. Do not commit without confirmation.

### Task 2: Full-suite verification

**Files:**
- No new modifications — this task only verifies.

**Interfaces:**
- Consumes: everything from Task 1.

- [ ] **Step 1: Run the complete offline suite**

Run:
```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py' -v 2>&1 | tail -5
for test_script in tests/test_*.sh; do bash "$test_script" || exit 1; done
```
Expected: all Python tests OK; every shell script exits 0 (`test_build.sh`, `test_stack_builds.sh`, `test_stack_utils.sh`).

- [ ] **Step 2: Review the final diff**

Run: `git status --short && git diff --stat`
Expected: changes limited to `scripts/checker.py`, `stacks/gvisor/build.sh` (new), `tests/test_checker.py`, `tests/test_stack_builds.sh`, plus the two new docs under `docs/superpowers/`. Report the summary to the user and wait for their confirmation before any commit.

- [ ] **Step 3: Optional container-parity check**

Only if podman and the image registry env are available: `./build.sh test` (AGENTS.md's full-suite path). The offline suite above is the required gate; this is belt-and-braces for the buildpack-dep image's `bzip2`/`tar` environment.

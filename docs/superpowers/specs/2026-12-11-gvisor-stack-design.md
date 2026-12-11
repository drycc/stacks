# gVisor Stack Design

**Date:** 2026-12-11
**Status:** Approved (conversation)

## Intent

Add a `gvisor` stack packaging the gVisor container runtime (`runsc`) and its
runtime sidecar binaries, built from upstream's prebuilt release archives and
uploaded as `stacks/gvisor/gvisor-<version>-linux-<arch>-<flavour>.tar.gz`.

## Why

gVisor is an application kernel providing sandboxed container runtimes; the
binary package build farm has no stack for it. Upstream publishes prebuilt
per-arch release tarballs, so this is a download-only stack like prometheus
or wal-g — building from source needs Bazel and hours.

## Upstream facts (verified 2026-12-11)

- Tags: `release-YYYYMMDD.N` (e.g. `release-20261207.3`). The leading
  `release-` prefix strips cleanly under `normalize_version` (the first digit
  starts the version), yielding `YYYYMMDD.N` — no `mountpoint-s3`-style
  prefix trap.
- GitHub release assets: `gvisor-{x86_64,aarch64}.tar.bz2` and `.tar.zstd`,
  plus `SHA256SUMS`/`SHA512SUMS`. Tags and assets are published by the same
  workflow (recent releases all carry complete assets), so no `source_url`
  probe is needed.
- Archive layout (from `tools/release.bzl`): top-level `runsc` and
  `containerd-shim-runsc-v1`, plus a `gvisor-bin/` directory of sidecar
  binaries (`gvisor_sentry`, `checkpointgofer`, `runsc-netgofer`, …), all
  mode 0755. `runsc` requires `gvisor-bin/` to sit **next to its own
  executable** at runtime; the legacy auto-download fallback is being
  removed upstream (end of September 2026).

## Goals

- `stacks/gvisor` + `repo_info_table` entry, following the two-file rule.
- Payload: whole upstream tarball extracted into `${DATA_DIR}/bin`,
  preserving `bin/gvisor-bin/` as a subdirectory next to `runsc`.
- Discovery picks stable `release-YYYYMMDD.N` tags only.

## Non-goals

- No source builds, no `zstd` (the build image has `bzip2`, not `zstd`).
- No checksum verification step (no other download-only stack does one).
- No local `strip` calls (central `strip-stack-payload` covers the payload
  recursively, including `gvisor-bin/`).

## Approach

Download-and-extract, arch-mapped (`amd64`→`x86_64`, `arm64`→`aarch64`):

```bash
curl -fsSL -o gvisor.tar.bz2 \
  https://github.com/gvisor/gvisor/releases/download/release-${STACK_VERSION}/gvisor-${ARCH}.tar.bz2
tar -xjf gvisor.tar.bz2 -C "${DATA_DIR}/bin"
```

The URL reconstructs the upstream tag from the normalized version — safe
because the `match` regex accepts exactly `release-<digits>.<digits>`.

## Alternatives rejected

- **Source build via Bazel:** hours per build, enormous dependency tree;
  repo convention prefers prebuilt binaries when upstream publishes them.
- **zstd asset:** smaller, but the buildpack-dep image ships `bzip2` and no
  `zstd` binary.
- **Flattening `gvisor-bin/` into `bin/`:** runsc locates `gvisor-bin/`
  relative to its own executable; flattening breaks the runtime.

## Tests

- `tests/test_checker.py`: tag-pattern test (match/normalize/reject) and a
  discovery test with fake GraphQL edges.
- `tests/test_stack_builds.sh`: wal-g-style recorder test looping both
  arches, asserting the exact download URL and that the extracted layout
  keeps `gvisor-bin/` under `bin/`.
- `RepoInfoTableTest` enforces the two-file rule automatically.

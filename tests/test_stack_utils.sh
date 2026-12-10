#!/usr/bin/env bash
# tests/test_stack_utils.sh
#
# Empty-payload guard tests for scripts/stack-utils.
#
# validate-stack-data must reject any build whose DATA_DIR contains nothing
# but scaffolding (empty directories and data/profile.d), so a failed build
# can no longer be packaged and uploaded as an empty tar.gz. build-stack must
# call it after build and before generate-stack-dependencies/package.
#
# Run: bash tests/test_stack_utils.sh

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
STACK_UTILS="${SCRIPT_DIR}/scripts/stack-utils"

passed=0
failed=0

report() {
  local name="$1" rc="$2"
  if [ "${rc}" -eq 0 ]; then
    echo "PASS: ${name}"
    passed=$((passed + 1))
  else
    echo "FAIL: ${name}"
    failed=$((failed + 1))
  fi
}

# Reproduce what generate-stack-template leaves behind, plus the empty bin
# directory a failed build (e.g. teststack) typically creates before downloading.
make_scaffold() {
  local root="$1"
  mkdir -p "${root}/data/bin" "${root}/data/profile.d" "${root}/meta"
  touch "${root}/meta/dependencies" "${root}/meta/preinstall" "${root}/meta/postinstall"
  printf 'export PATH="/opt/drycc/teststack/bin:$PATH"\n' > "${root}/data/profile.d/teststack.sh"
}

# Prepare an isolated environment inside a subshell: source stack-utils the
# same way stack build.sh scripts do, then redirect the /workspace paths into
# the case's temp directory. Must be the first command inside the subshell.
setup_case() {
  export STACK_NAME="teststack"
  export STACK_VERSION="1.0.0"
  # shellcheck source=/dev/null
  . "${STACK_UTILS}"
  export DATA_DIR="${CASE_ROOT}/data"
  export META_DIR="${CASE_ROOT}/meta"
  export PROFILE_DIR="${CASE_ROOT}/data/profile.d"
}

# Fail fast with a clear message while the guard does not exist yet.
require_guard() {
  if ! declare -F validate-stack-data > /dev/null; then
    echo "  validate-stack-data is not defined" >&2
    exit 1
  fi
}

# Replace packaging steps with recorders so tests can observe whether the
# pipeline moved past validation. Must run after setup_case.
mock_packaging() {
  generate-stack-dependencies() { :; }
  generate-stack-package() { touch "${CASE_ROOT}/pkg.called"; }
}

# Replace file/strip with recorders so the strip selection can be observed
# without real ELF fixtures. Must run after setup_case.
mock_strippers() {
  file() {
    case "$2" in
      *bin/teststack) echo 'ELF 64-bit LSB pie executable, x86-64' ;;
      *lib/libdemo.so) echo 'ELF 64-bit LSB shared object, x86-64' ;;
      *lib/rel.o) echo 'ELF 64-bit LSB relocatable, x86-64' ;;
      *lib/libdemo.a) echo 'current ar archive' ;;
      *) echo 'POSIX shell script, ASCII text executable' ;;
    esac
  }
  strip() {
    printf '%s\n' "$1" >> "${CASE_ROOT}/strip-commands"
  }
}

# Replace file/strip with recorders whose file(1) types mimic a go-style
# payload: a host-arch binary plus foreign-architecture ELF test fixtures
# shipped inside src/**/testdata. The host machine string follows OS_ARCH so
# each case can simulate either buildfarm arch. Must run after setup_case
# (and after the case overrides OS_ARCH).
mock_go_strippers() {
  file() {
    case "$2" in
      *bin/teststack)
        case "${OS_ARCH}" in
          arm64) echo 'ELF 64-bit LSB pie executable, ARM aarch64' ;;
          *) echo 'ELF 64-bit LSB pie executable, x86-64' ;;
        esac
        ;;
      *src/debug/elf/testdata/gcc-riscv64-linux-exec)
        echo 'ELF 64-bit LSB executable, UCB RISC-V, version 1 (SYSV), statically linked, stripped'
        ;;
      *src/runtime/pprof/testdata/test64be)
        echo 'ELF 64-bit MSB executable, 64-bit PowerPC, version 1 (SYSV), statically linked, stripped'
        ;;
      *)
        echo 'ASCII text'
        ;;
    esac
  }
  strip() {
    printf '%s\n' "$1" >> "${CASE_ROOT}/strip-commands"
  }
}

# A payload containing only profile.d and empty directories must be rejected.
test_scaffold_only_payload_is_rejected() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    require_guard
    if validate-stack-data > /dev/null 2>&1; then
      echo "  accepted a payload containing only profile.d and empty directories" >&2
      exit 1
    fi
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "scaffold-only payload is rejected" "${rc}"
}

# Even a build function that returns success must be rejected when it only
# creates scaffolding; validation runs before dependency scanning/package.
test_scaffold_only_build_is_rejected() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    mock_packaging
    build() {
      mkdir -p "${DATA_DIR}/bin"
    }
    build-stack "${CASE_ROOT}/dist"
  ) || rc=$?
  if [ "${rc}" -eq 0 ]; then
    echo "  build-stack exited 0 with a scaffold-only payload" >&2
    report "scaffold-only build is rejected" 1
  elif [ -e "${root}/pkg.called" ]; then
    echo "  generate-stack-package ran despite an empty payload" >&2
    report "scaffold-only build is rejected" 1
  else
    report "scaffold-only build is rejected" 0
  fi
  rm -rf "${root}"
}

# A failed command inside build must stop later commands even when the
# payload is otherwise valid. Running `build || exit 1` disables errexit
# throughout the function and incorrectly lets packaging continue.
test_build_failure_skips_remaining_commands() {
  local root rc
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    mock_packaging
    build() {
      echo payload > "${DATA_DIR}/bin/teststack"
      false
      touch "${CASE_ROOT}/after-failure"
    }
    build-stack "${CASE_ROOT}/dist"
  ) > "${root}/out.log" 2>&1
  rc=$?
  if [ "${rc}" -eq 0 ]; then
    echo "  build-stack exited 0 after a command inside build failed" >&2
    report "build failure skips remaining commands" 1
  elif [ -e "${root}/after-failure" ] || [ -e "${root}/pkg.called" ]; then
    echo "  commands or packaging continued after the build failure" >&2
    report "build failure skips remaining commands" 1
  else
    report "build failure skips remaining commands" 0
  fi
  rm -rf "${root}"
}

# A regular payload file under data/bin must pass validation.
test_regular_file_payload_is_accepted() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    require_guard
    echo payload > "${DATA_DIR}/bin/teststack"
    validate-stack-data || {
      echo "  rejected a regular payload file" >&2
      exit 1
    }
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "regular file payload is accepted" "${rc}"
}

# A payload outside bin (e.g. data/lib) must pass validation.
test_payload_outside_bin_is_accepted() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    require_guard
    mkdir -p "${DATA_DIR}/lib"
    echo payload > "${DATA_DIR}/lib/libdemo.so"
    validate-stack-data || {
      echo "  rejected a payload file outside bin" >&2
      exit 1
    }
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "payload outside bin is accepted" "${rc}"
}

# A symlink payload must pass validation.
test_symlink_payload_is_accepted() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    require_guard
    echo payload > "${DATA_DIR}/bin/real"
    ln -s real "${DATA_DIR}/bin/link"
    validate-stack-data || {
      echo "  rejected a symlink payload" >&2
      exit 1
    }
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "symlink payload is accepted" "${rc}"
}

# Regression guard: a valid build must still reach generate-stack-package.
test_valid_build_still_packages() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    mock_packaging
    build() {
      mkdir -p "${DATA_DIR}/bin"
      echo payload > "${DATA_DIR}/bin/teststack"
    }
    build-stack "${CASE_ROOT}/dist" || {
      echo "  build-stack failed for a valid build" >&2
      exit 1
    }
    [ -e "${CASE_ROOT}/pkg.called" ] || {
      echo "  generate-stack-package was not called for a valid build" >&2
      exit 1
    }
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "valid build still packages" "${rc}"
}

# strip-stack-payload must strip ELF executables and shared objects under
# DATA_DIR, and skip ELF relocatable objects (strip removes the symbol
# table later linking needs), static archives, scripts and symlinks.
test_strip_stack_payload_strips_only_elf_payloads() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=amd64  # mock_strippers reports x86-64 machine strings
    mock_strippers
    mkdir -p "${DATA_DIR}/lib"
    echo payload > "${DATA_DIR}/bin/teststack"
    echo payload > "${DATA_DIR}/lib/libdemo.so"
    echo payload > "${DATA_DIR}/lib/rel.o"
    echo payload > "${DATA_DIR}/lib/libdemo.a"
    echo payload > "${DATA_DIR}/bin/helper"
    strip-stack-payload || {
      echo "  strip-stack-payload failed on a mixed payload" >&2
      exit 1
    }
    printf '%s\n%s\n' \
      "${DATA_DIR}/bin/teststack" \
      "${DATA_DIR}/lib/libdemo.so" | sort > "${CASE_ROOT}/expected"
    if ! diff -u "${CASE_ROOT}/expected" <(sort "${CASE_ROOT}/strip-commands"); then
      echo "  strip selection was not ELF executables and shared objects only" >&2
      exit 1
    fi
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "strip-stack-payload strips only ELF executables and shared objects" "${rc}"
}

# A strip failure must abort the build before packaging, mirroring the
# validate-stack-data guard.
test_strip_failure_aborts_packaging() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=amd64  # mock_strippers reports x86-64 machine strings
    mock_packaging
    mock_strippers
    strip() { return 23; }
    build() { echo payload > "${DATA_DIR}/bin/teststack"; }
    build-stack "${CASE_ROOT}/dist"
  ) > "${root}/out.log" 2>&1
  rc=$?
  if [ "${rc}" -eq 0 ]; then
    echo "  build-stack exited 0 after a strip failure" >&2
    report "strip failure aborts packaging" 1
  elif [ -e "${root}/pkg.called" ]; then
    echo "  generate-stack-package ran despite the strip failure" >&2
    report "strip failure aborts packaging" 1
  else
    report "strip failure aborts packaging" 0
  fi
  rm -rf "${root}"
}

# A valid build must run the payload strip as part of build-stack.
test_valid_build_strips_payload() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=amd64  # mock_strippers reports x86-64 machine strings
    mock_packaging
    mock_strippers
    build() { echo payload > "${DATA_DIR}/bin/teststack"; }
    build-stack "${CASE_ROOT}/dist" || {
      echo "  build-stack failed for a valid build" >&2
      exit 1
    }
    grep -Fqx "${DATA_DIR}/bin/teststack" "${CASE_ROOT}/strip-commands" || {
      echo "  build-stack did not strip the payload binary" >&2
      exit 1
    }
    [ -e "${CASE_ROOT}/pkg.called" ] || {
      echo "  generate-stack-package was not called for a valid build" >&2
      exit 1
    }
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "valid build strips the payload" "${rc}"
}

# Foreign-architecture ELF fixtures (go ships riscv64/ppc64be test binaries
# inside src/**/testdata) are payload data, not host binaries: the native
# strip cannot parse them, so the selection must skip them instead of
# failing the whole build.
test_strip_stack_payload_skips_foreign_arch_elf() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=amd64
    mock_go_strippers
    mkdir -p "${DATA_DIR}/src/debug/elf/testdata" "${DATA_DIR}/src/runtime/pprof/testdata"
    echo payload > "${DATA_DIR}/bin/teststack"
    echo payload > "${DATA_DIR}/src/debug/elf/testdata/gcc-riscv64-linux-exec"
    echo payload > "${DATA_DIR}/src/runtime/pprof/testdata/test64be"
    strip-stack-payload || {
      echo "  strip-stack-payload failed on foreign-architecture ELF fixtures" >&2
      exit 1
    }
    printf '%s\n' "${DATA_DIR}/bin/teststack" > "${CASE_ROOT}/expected"
    if ! diff -u "${CASE_ROOT}/expected" "${CASE_ROOT}/strip-commands"; then
      echo "  strip selection did not skip foreign-architecture ELF fixtures" >&2
      exit 1
    fi
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "strip-stack-payload skips foreign-architecture ELF fixtures" "${rc}"
}

# arm64 hosts match the "ARM aarch64" machine string from file(1); foreign
# fixtures must be skipped there too.
test_strip_stack_payload_strips_arm64_host_elf() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=arm64
    mock_go_strippers
    mkdir -p "${DATA_DIR}/src/debug/elf/testdata" "${DATA_DIR}/src/runtime/pprof/testdata"
    echo payload > "${DATA_DIR}/bin/teststack"
    echo payload > "${DATA_DIR}/src/debug/elf/testdata/gcc-riscv64-linux-exec"
    echo payload > "${DATA_DIR}/src/runtime/pprof/testdata/test64be"
    strip-stack-payload || {
      echo "  strip-stack-payload failed on an arm64 host payload" >&2
      exit 1
    }
    printf '%s\n' "${DATA_DIR}/bin/teststack" > "${CASE_ROOT}/expected"
    if ! diff -u "${CASE_ROOT}/expected" "${CASE_ROOT}/strip-commands"; then
      echo "  arm64 strip selection did not skip foreign-architecture ELF fixtures" >&2
      exit 1
    fi
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "strip-stack-payload strips arm64 host binaries, skips foreign ELF" "${rc}"
}

# A build whose payload contains foreign-architecture ELF fixtures (the
# go@1.27.5 tag failure) must still complete, strip the host binary and
# reach packaging.
test_foreign_arch_fixture_build_still_packages() {
  local root rc=0
  root="$(mktemp -d)"
  make_scaffold "${root}"
  CASE_ROOT="${root}"
  (
    setup_case
    export OS_ARCH=amd64
    mock_packaging
    mock_go_strippers
    build() {
      mkdir -p "${DATA_DIR}/src/debug/elf/testdata"
      echo payload > "${DATA_DIR}/bin/teststack"
      echo payload > "${DATA_DIR}/src/debug/elf/testdata/gcc-riscv64-linux-exec"
    }
    build-stack "${CASE_ROOT}/dist" || {
      echo "  build-stack failed on a payload with foreign-architecture ELF fixtures" >&2
      exit 1
    }
    [ -e "${CASE_ROOT}/pkg.called" ] || {
      echo "  generate-stack-package was not called for the foreign-fixture build" >&2
      exit 1
    }
    grep -Fqx "${DATA_DIR}/bin/teststack" "${CASE_ROOT}/strip-commands" || {
      echo "  build-stack did not strip the host-arch payload binary" >&2
      exit 1
    }
    if grep -Fqx "${DATA_DIR}/src/debug/elf/testdata/gcc-riscv64-linux-exec" "${CASE_ROOT}/strip-commands"; then
      echo "  strip selection included the foreign-architecture fixture" >&2
      exit 1
    fi
    exit 0
  ) || rc=$?
  rm -rf "${root}"
  report "build with foreign-arch ELF fixtures still packages" "${rc}"
}

main() {
  test_scaffold_only_payload_is_rejected
  test_scaffold_only_build_is_rejected
  test_build_failure_skips_remaining_commands
  test_regular_file_payload_is_accepted
  test_payload_outside_bin_is_accepted
  test_symlink_payload_is_accepted
  test_valid_build_still_packages
  test_strip_stack_payload_strips_only_elf_payloads
  test_strip_failure_aborts_packaging
  test_valid_build_strips_payload
  test_strip_stack_payload_skips_foreign_arch_elf
  test_strip_stack_payload_strips_arm64_host_elf
  test_foreign_arch_fixture_build_still_packages

  echo
  echo "${passed} passed, ${failed} failed"
  [ "${failed}" -eq 0 ]
}

main "$@"

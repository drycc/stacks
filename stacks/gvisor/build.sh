#!/bin/bash

# Load stack utils
. /usr/bin/stack-utils

# Implement build function
function build() {
  generate-stack-path
  # Release assets are named x86_64/aarch64 rather than amd64/arm64.
  # Keep the remap in a local variable: OS_ARCH is exported by
  # stack-utils and strip-stack-payload's foreign-architecture gate
  # keys off its dpkg value (amd64/arm64).
  local asset_arch
  case "${OS_ARCH}" in
    amd64) asset_arch="x86_64" ;;
    arm64) asset_arch="aarch64" ;;
  esac

  BIN_DIR="${DATA_DIR}"/bin
  mkdir -p "${BIN_DIR}"

  # The release tarball ships runsc, the containerd shim and the sidecar
  # binaries under gvisor-bin/, which runsc locates next to its own
  # executable at runtime: extract the whole layout into bin unchanged.
  # STACK_VERSION is the normalized tag version, so rebuild the release-
  # prefixed tag for the download URL.
  curl -fsSL -o gvisor.tar.bz2 https://github.com/gvisor/gvisor/releases/download/release-${STACK_VERSION}/gvisor-${asset_arch}.tar.bz2
  tar -xjf gvisor.tar.bz2 -C "${BIN_DIR}"
  rm -f gvisor.tar.bz2
}

# call build stack
build-stack "${1}"

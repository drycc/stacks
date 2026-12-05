#!/bin/bash

# Load stack utils
. /usr/bin/stack-utils

# Implement build function
function build() {
  generate-stack-path
  # Release assets are published per Ubuntu release and arch; the 24.04
  # build runs on the current Debian base (glibc 2.41 >= Ubuntu 24.04's
  # 2.39). arm64 assets are named aarch64.
  if [ "${OS_ARCH}" = "arm64" ]; then
    OS_ARCH="aarch64"
  fi

  BIN_DIR="${DATA_DIR}"/bin
  mkdir -p "${BIN_DIR}"

  # Building from source no longer works: go mod download fails to
  # extract mongo-tools testdata whose file name exceeds the 255-byte
  # NAME_MAX on every Linux filesystem. Install the upstream prebuilt
  # PG binary (the flavor the previous source build produced) instead.
  curl -fsSL -o wal-g.tar.gz https://github.com/wal-g/wal-g/releases/download/v${STACK_VERSION}/wal-g-pg-24.04-${OS_ARCH}.tar.gz
  tar -xzf wal-g.tar.gz
  mv "wal-g-pg-24.04-${OS_ARCH}" "${BIN_DIR}"/wal-g
  rm -f wal-g.tar.gz
  chmod +x "${BIN_DIR}"/wal-g
}

# call build stack
build-stack "${1}"

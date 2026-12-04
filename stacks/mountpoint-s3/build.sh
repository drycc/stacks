#!/bin/bash

# Load stack utils
. /usr/bin/stack-utils

# Implement build function
function build() {
  generate-stack-path
  # The release archive layout uses x86_64 while arm64 matches OS_ARCH.
  if [ "${OS_ARCH}" = "amd64" ]; then
    OS_ARCH="x86_64"
  fi

  BIN_DIR="${DATA_DIR}"/bin
  mkdir -p "${BIN_DIR}"

  # Binaries are published on Amazon S3, not as GitHub release assets.
  curl -fsSL -o mount-s3.tar.gz https://s3.amazonaws.com/mountpoint-s3-release/${STACK_VERSION}/${OS_ARCH}/mount-s3-${STACK_VERSION}-${OS_ARCH}.tar.gz
  tmp_dir="$(mktemp -d)"
  tar -xzf mount-s3.tar.gz -C "${tmp_dir}"
  mv "${tmp_dir}/bin/mount-s3" "${BIN_DIR}"/mount-s3
  rm -rf "${tmp_dir}" mount-s3.tar.gz
  chmod +x "${BIN_DIR}"/mount-s3
  strip "${BIN_DIR}"/mount-s3
}

# call build stack
build-stack "${1}"

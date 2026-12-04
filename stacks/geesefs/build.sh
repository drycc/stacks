#!/bin/bash

# Load stack utils
. /usr/bin/stack-utils

# Implement build function
function build() {
  generate-stack-path
  BIN_DIR="${DATA_DIR}"/bin
  mkdir -p "${BIN_DIR}"

  curl -fsSL -o "${BIN_DIR}/${STACK_NAME}" https://github.com/yandex-cloud/geesefs/releases/download/v${STACK_VERSION}/geesefs-linux-${OS_ARCH}
  chmod +x "${BIN_DIR}/${STACK_NAME}"
  strip "${BIN_DIR}/${STACK_NAME}"
}

# call build stack
build-stack "${1}"

#!/usr/bin/env bash
# Build the pinned Ahkmed nsjail fork without installing packages or changing the host.
set -euo pipefail

REPO="https://github.com/rcash7730/nsjail-ahkmed.git"
BRANCH="ahkmed-sandbox"
EXPECTED_COMMIT="dd41ddd0b8df31fa8da8897a3603acc40d45aaae"
WORK_ROOT="${AHKMED_NSJAIL_BUILD_DIR:-${TMPDIR:-/tmp}/ahkmed-nsjail-build}"
INSTALL_PATH="${AHKMED_NSJAIL_INSTALL_PATH:-$HOME/.local/bin/nsjail-ahkmed}"

if ! command -v git >/dev/null 2>&1 || ! command -v make >/dev/null 2>&1; then
  echo "git and make are required. Install the nsjail build dependencies first." >&2
  exit 1
fi

mkdir -p "$WORK_ROOT" "$(dirname "$INSTALL_PATH")"
rm -rf "$WORK_ROOT/source"
git clone --depth 1 --branch "$BRANCH" "$REPO" "$WORK_ROOT/source"
cd "$WORK_ROOT/source"

ACTUAL_COMMIT="$(git rev-parse HEAD)"
if [[ "$ACTUAL_COMMIT" != "$EXPECTED_COMMIT" ]]; then
  echo "Unexpected nsjail source commit: $ACTUAL_COMMIT" >&2
  echo "Expected pinned commit: $EXPECTED_COMMIT" >&2
  exit 1
fi

CXXFLAGS='-O2 -c -D_GNU_SOURCE -D_FILE_OFFSET_BITS=64 -fPIE -Wformat -Wformat-security -Wno-format-nonliteral -Wall -Wextra -Werror -Ikafel/include -pthread -std=c++2a -fno-exceptions -Wno-unused -Wno-unused-parameter -I/usr/include/libnl3'
make -j1 CXXFLAGS="$CXXFLAGS"
install -D -m 0755 ./nsjail "$INSTALL_PATH"

echo "Built nsjail commit: $ACTUAL_COMMIT"
echo "Installed executable: $INSTALL_PATH"
echo "Set AHKMED_NSJAIL_PATH=$INSTALL_PATH in the Ahkmed service environment."

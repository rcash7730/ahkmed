#!/usr/bin/env bash
# Provision an isolated Python root filesystem for Ahkmed's nsjail worker.
# This changes host packages, mounts, and /etc/fstab; inspect before running.
set -euo pipefail

if [[ "$EUID" -ne 0 ]]; then
  echo "Run with sudo: sudo $0" >&2
  exit 1
fi
if ! command -v apt-get >/dev/null 2>&1; then
  echo "This helper supports Debian/Ubuntu/Linux Mint hosts using APT." >&2
  exit 1
fi

NSJAIL="${AHKMED_NSJAIL_PATH:-$(command -v nsjail || true)}"
if [[ -z "$NSJAIL" || ! -x "$NSJAIL" ]]; then
  echo "A built, executable nsjail binary is required." >&2
  echo "Build the Ahkmed fork and set AHKMED_NSJAIL_PATH=/absolute/path/to/nsjail." >&2
  exit 1
fi

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y debootstrap util-linux
SOURCE=/var/lib/ahkmed/python-rootfs
TARGET=/srv/ahkmed-python-rootfs
SUITE=bookworm
ARCH="$(dpkg --print-architecture)"

if [[ -e "$SOURCE" && -n "$(find "$SOURCE" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  echo "Refusing to overwrite existing non-empty rootfs: $SOURCE" >&2
  exit 1
fi
install -d -o root -g root -m 0755 "$SOURCE" "$TARGET"

if [[ -z "$(find "$SOURCE" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
  debootstrap --arch="$ARCH" --variant=minbase --include=python3-minimal \
    "$SUITE" "$SOURCE" https://deb.debian.org/debian
fi

test -x "$SOURCE/usr/bin/python3"
chown -R root:root "$SOURCE"
chmod -R go-w "$SOURCE"

if ! mountpoint -q "$TARGET"; then
  mount --bind "$SOURCE" "$TARGET"
fi
mount -o remount,bind,ro "$TARGET"
if ! findmnt -no OPTIONS "$TARGET" | tr ',' '\n' | grep -qx ro; then
  echo "Rootfs did not become read-only." >&2
  exit 1
fi

fstab_line="$SOURCE $TARGET none bind,ro 0 0"
if ! grep -Fqx "$fstab_line" /etc/fstab; then
  printf '%s\n' "$fstab_line" >> /etc/fstab
fi

"$NSJAIL" --help >/dev/null 2>&1 || {
  echo "nsjail executable failed its basic startup check." >&2
  exit 1
}

echo "Provisioned rootfs: $TARGET"
echo "nsjail: $NSJAIL"
echo "Configure Ahkmed service environment:"
echo "  AHKMED_NSJAIL_PATH=$NSJAIL"
echo "  AHKMED_PYTHON_ROOTFS=$TARGET"
echo
echo "Run integration tests as the same service identity and with the same"
echo "namespace privileges as Ahkmed:"
echo "  AHKMED_RUN_SANDBOX_INTEGRATION=1 python -m unittest tests.test_agent_framework.SandboxIntegrationTests -v"
echo
echo "Do NOT grant python.execute or expose the worker until every integration"
echo "and adversarial check passes on the deployment host."

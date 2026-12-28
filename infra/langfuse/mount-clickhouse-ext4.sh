#!/bin/sh
set -eu
image='/mnt/host/e/Codex/评测中台/infra/langfuse/data/clickhouse-ext4.img'
target=/mnt/evaluation-clickhouse
mkdir -p "$target"
if mountpoint -q "$target"; then
  test "$(stat -f -c %T "$target")" = ext2/ext3
  device=$(findmnt -n -o SOURCE --target "$target")
  test "$(losetup -n -O BACK-FILE "$device")" = "$image"
  exit 0
fi
if [ ! -e "$image" ]; then
  test -d '/mnt/host/e/Codex/评测中台/infra/langfuse/data'
  truncate -s 3G "$image"
  mkfs.ext4 -F "$image"
fi
mount -o loop "$image" "$target"
chmod 777 "$target"
stat -f -c %T "$target"

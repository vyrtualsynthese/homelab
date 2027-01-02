# shellcheck shell=sh
set -eu
src_root=/config-template
dst_root=/data
mkdir -p "$dst_root"
# The server container runs as uid 1000 without the root entrypoint, so the claim
# root itself must be writable on a fresh volume; child dirs and files are chowned below.
chmod 0777 "$dst_root"
# Copy every managed config file except the datapack tree; datapacks are
# copied into the primary server world below on every pod start (idempotent;
# Paper loads worldgen/function datapacks globally from the primary save).
# kubelet mounts a ConfigMap through an atomic ..data directory and makes every
# top-level item path a symlink through it, including directory symlinks. Follow
# symlinks with -L, keep only regular files for the copy loop, and prune hidden
# ..* entries so the ..data target is neither walked twice nor copied.
find -L "$src_root" -mindepth 1 -name '..*' -prune -o -type f -print | while IFS= read -r src; do
  rel="${src#"$src_root"/}"
  case "$rel" in
    datapacks/*) continue ;;
  esac
  dst="$dst_root/$rel"
  dir="${dst%/*}"
  mkdir -p "$dir"
  cp "$src" "$dst"
  chown 1000:1000 "$dst"
done
find -L "$src_root" -mindepth 1 -name '..*' -prune -o -type d -print | while IFS= read -r dir; do
  rel="${dir#"$src_root"}"
  if [ -n "$rel" ]; then
    case "$rel" in
      /datapacks|/datapacks/*) continue ;;
    esac
    target="$dst_root$rel"
    chown 1000:1000 "$target"
  fi
done
# Every managed datapack directory (lobby-strip and guide) is copied into the
# primary world's datapacks folder before generation/start; never per world.
datapacks_src="$src_root/datapacks"
world_dir="$dst_root/world"
datapacks_dir="$world_dir/datapacks"
mkdir -p "$datapacks_dir"
chown 1000:1000 "$world_dir"
chown 1000:1000 "$datapacks_dir"
# The documented destination is /data/world/datapacks/lobby-strip; guide is
# copied beside it the same way. Never copy a pack into a per-world folder.
find -L "$datapacks_src" -mindepth 1 -maxdepth 1 -type d | while IFS= read -r pack_src; do
  pack_name="${pack_src##*/}"
  pack_dst="$datapacks_dir/$pack_name"
  find -L "$pack_src" -type d | while IFS= read -r src_dir; do
    rel="${src_dir#"$pack_src"}"
    target="$pack_dst$rel"
    mkdir -p "$target"
    chown 1000:1000 "$target"
  done
  find -L "$pack_src" -type f | while IFS= read -r src; do
    rel="${src#"$pack_src"/}"
    dst="$pack_dst/$rel"
    cp "$src" "$dst"
    chown 1000:1000 "$dst"
  done
done

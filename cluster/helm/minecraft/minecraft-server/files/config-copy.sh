set -eu
src_root=/config-template
dst_root=/data
# Copy every managed config file except the datapack tree; the datapack is
# copied into the primary server world below on every pod start (idempotent;
# Paper loads worldgen datapacks globally from the primary save).
find "$src_root" -type f | while IFS= read -r src; do
  rel="${src#$src_root/}"
  case "$rel" in
    datapacks/*) continue ;;
  esac
  dst="$dst_root/$rel"
  dir="${dst%/*}"
  mkdir -p "$dir"
  cp "$src" "$dst"
  chown 1000:1000 "$dst"
done
find "$src_root" -type d | while IFS= read -r dir; do
  rel="${dir#$src_root}"
  if [ -n "$rel" ]; then
    case "$rel" in
      /datapacks|/datapacks/*) continue ;;
    esac
    target="$dst_root$rel"
    chown 1000:1000 "$target"
  fi
done
# The global dungeon feature datapack must be in the primary world's
# datapacks folder before first generation; it is never copied per world.
pack_src="$src_root/datapacks/lobby-strip"
world_dir="$dst_root/world"
datapacks_dir="$world_dir/datapacks"
pack_dst="$dst_root/world/datapacks/lobby-strip"
mkdir -p "$datapacks_dir"
chown 1000:1000 "$world_dir"
chown 1000:1000 "$datapacks_dir"
find "$pack_src" -type d | while IFS= read -r src_dir; do
  rel="${src_dir#$pack_src}"
  target="$pack_dst$rel"
  mkdir -p "$target"
  chown 1000:1000 "$target"
done
find "$pack_src" -type f | while IFS= read -r src; do
  rel="${src#$pack_src/}"
  dst="$pack_dst/$rel"
  cp "$src" "$dst"
  chown 1000:1000 "$dst"
done

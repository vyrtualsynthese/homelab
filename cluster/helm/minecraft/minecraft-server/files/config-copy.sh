set -eu
src_root=/config-template
dst_root=/data
# Copy every managed config file except the datapack tree; the datapack is
# copied into each lobby world below so it is not dropped in a global path.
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
# The lobby worldgen datapack must land in datapacks/ of each lobby overworld
# folder before first generation. Farm worlds are deliberately not touched.
pack_src="$src_root/datapacks/lobby-strip"
for world in friends community vip; do
  world_root="$dst_root/$world"
  datapacks_dir="$world_root/datapacks"
  pack_dst="$dst_root/$world/datapacks/lobby-strip"
  mkdir -p "$datapacks_dir"
  chown 1000:1000 "$world_root"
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
done

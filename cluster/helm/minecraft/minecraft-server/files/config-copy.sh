set -eu
src_root=/config-template
dst_root=/data
find "$src_root" -type f | while IFS= read -r src; do
  rel="${src#/config-template/}"
  dst="$dst_root/$rel"
  dir="${dst%/*}"
  mkdir -p "$dir"
  cp "$src" "$dst"
  chown 1000:1000 "$dst"
done
find "$src_root" -type d | while IFS= read -r dir; do
  rel="${dir#/config-template}"
  if [ -n "$rel" ]; then
    target="$dst_root$rel"
    chown 1000:1000 "$target"
  fi
done

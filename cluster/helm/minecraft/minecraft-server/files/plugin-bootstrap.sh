# shellcheck shell=sh
set -eu
manifest=/plugin-manifest/manifest
dst_root=/data
plugins_dir="$dst_root/plugins"
expected_file="$dst_root/.plugin-bootstrap-expected"

if [ ! -f "$manifest" ]; then
  echo "plugin bootstrap: manifest not found at $manifest; refusing to start" >&2
  exit 1
fi

mkdir -p "$plugins_dir"
: > "$expected_file"

# Each manifest line is "<sha256> <url>". Verify an existing jar offline and
# download only when it is missing or its hash does not match; fail the pod
# before the server starts if the downloaded bytes do not match the pin.
while read -r sha url; do
  [ -n "${sha:-}" ] || continue
  if [ -z "${url:-}" ]; then
    rm -f "$expected_file"
    echo "plugin bootstrap: malformed manifest line; refusing to start" >&2
    exit 1
  fi
  name="${url##*/}"
  if [ -z "$name" ]; then
    rm -f "$expected_file"
    echo "plugin bootstrap: manifest URL has no file name: $url; refusing to start" >&2
    exit 1
  fi
  printf '%s\n' "$name" >> "$expected_file"
  dest="$plugins_dir/$name"
  if [ -f "$dest" ] && [ "$(sha256sum "$dest" | cut -d' ' -f1)" = "$sha" ]; then
    chown 1000:1000 "$dest"
    continue
  fi
  tmp="$plugins_dir/.$name.download.$$"
  if ! wget -q -T 60 -O "$tmp" "$url"; then
    rm -f "$tmp" "$expected_file"
    echo "plugin bootstrap: download failed for $name ($url); refusing to start" >&2
    exit 1
  fi
  actual="$(sha256sum "$tmp" | cut -d' ' -f1)"
  if [ "$actual" != "$sha" ]; then
    rm -f "$tmp" "$expected_file"
    echo "plugin bootstrap: SHA-256 mismatch for $name: expected $sha, got $actual; refusing to start" >&2
    exit 1
  fi
  mv "$tmp" "$dest"
  chown 1000:1000 "$dest"
done < "$manifest"

# Drop stale top-level plugin jars from an earlier pinned set, matching what the
# image did for removed PLUGINS entries; never touch plugin data directories.
for jar in "$plugins_dir"/*.jar; do
  [ -f "$jar" ] || continue
  name="${jar##*/}"
  if ! grep -Fxq "$name" "$expected_file"; then
    rm -f "$jar"
  fi
done

rm -f "$expected_file"

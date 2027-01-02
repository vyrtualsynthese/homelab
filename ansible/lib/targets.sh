# shellcheck shell=bash
# targets.sh — the shared "name=host" target-list parser for network-audit.sh and
# switch-change.sh. Each script defines die() first, so an error names the script the
# operator ran, and passes its own target-list variable as the argument.

# Die on a list that is not "name=host", before any pair is printed or fetched: a malformed list
# that emitted the pairs it had already read would look like a good run that lost targets.
validate_targets() {                    # validate_targets <list>
  local list="$1" pair name host
  for pair in $list; do
    name="${pair%%=*}"; host="${pair#*=}"
    [ "$name" != "$host" ] || die "target '$pair' is not name=host"
  done
}

# One "name host" pair per line, from a target list.
targets() {                             # targets <list>
  local list="$1" pair name host
  validate_targets "$list"
  for pair in $list; do
    name="${pair%%=*}"; host="${pair#*=}"
    printf '%s %s\n' "$name" "$host"
  done
}

# The address of a target by name, 1 when the name is unknown.
host_of() {                             # host_of <device> <list>
  local device="$1" list="$2" name host
  while read -r name host; do
    if [ "$name" = "$device" ]; then printf '%s\n' "$host"; return 0; fi
  done < <(targets "$list")
  return 1
}

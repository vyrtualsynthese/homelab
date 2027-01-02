#!/bin/bash
# Written by ansible/pi/hosts-pi.sh; an edit here is reverted on the next setup.
# One wg-easy database backs both edge Panels. The authority keeps it, the
# standby copies it every minute so it can answer with peers added while it was
# not the one carrying the address, and this script is the only writer of that
# database other than the Panel itself.
#
# Four rules are what make an unattended run every minute safe:
#
# - It refuses to overwrite a database that was edited on this host. The stamp
#   holds one line per table, hashed, as the database stood after the last
#   install this script made. A line that moved means somebody changed the local
#   copy, and their change is named on stderr rather than erased: the operator
#   decides, and WG_SYNC_FORCE=1 is that decision.
# - It does nothing while this host holds the shared address. Restarting the
#   Panel here is what drops the tunnel, so a run in that state reports healthy
#   and leaves everything alone.
# - It is the only run at a time. A manual `vpn-sync --force` and the timer both
#   stop the Panel and swap the database, so a run takes a lock before it starts
#   and the second one waits rather than interleaving with it.
# - It leaves no Panel stopped behind it. A run whose copy does not move starts
#   the Panel when it finds it stopped: the run that installed the copy wrote the
#   stamp before the start, so every later run would otherwise take the
#   nothing-changed path and report healthy over a host serving nothing.
#
# The series are how a standby that stopped updating becomes visible. The
# timestamp moves only on a run that left the database current, so a host that
# fails every minute keeps counting from the last run that worked.
set -euo pipefail

WG_ROOT="${WG_ROOT:-}"
WG_ROOT="${WG_ROOT%/}"
STACK_DIR="@STACK_DIR@"
DB="$WG_ROOT@WG_DB@"
KEY="$WG_ROOT/etc/wg-sync/id_ed25519"
STAMP="$WG_ROOT@WG_SYNC_DIR@/last-installed"
# The copy lives beside the snapshot and is removed on every exit that did not
# install it: it holds every peer's private key.
DL="$WG_ROOT@WG_SYNC_DIR@/incoming.db"
PROM="$WG_ROOT@TEXTFILE_DIR@/wg-vpn-sync.prom"
VRRP_STATE="$WG_ROOT@VRRP_STATE_FILE@"
AUTHORITY="@WG_SYNC_AUTHORITY@"
WG_SYNC_FORCE="${WG_SYNC_FORCE:-0}"
COMPOSE=(docker compose -f "$STACK_DIR/docker-compose.yml")

# The fetched copy and the half-built database both hold every peer's key, so
# everything this script creates is owner-only from the first byte.
umask 077

# The tables the Panel writes and the column each is ordered by. They are one
# list on purpose: a line added here is a line in the stamp, and the five cannot
# drift apart. A peer added, a key rotated or an interface renamed moves exactly
# one line, and that table's name is what the operator reads when the two hosts
# disagree.
#
# `users_table` names its columns instead of asking for `*`: `updated_at` is the
# one field a panel login can rewrite, so including it would make a login on
# either host look like an edit — a refusal on the standby, a pointless restart
# when it arrives in a snapshot. Everything that describes the account stays.
USERS_COLUMNS="id,username,password,email,name,role,totp_key,totp_verified,enabled,oauth_provider,oauth_id,created_at"
TABLES="clients_table:id:* hooks_table:id:* interfaces_table:name:* user_configs_table:id:* users_table:id:$USERS_COLUMNS"

# `<table> <sha256>` per line, over the rows in a fixed order: the same bytes on
# both hosts for the same content, which is what makes a stamp portable.
fingerprint() {
    local db="$1" entry table rest key columns line

    for entry in $TABLES; do
        table="${entry%%:*}"
        rest="${entry#*:}"
        key="${rest%%:*}"
        columns="${rest#*:}"
        if ! line="$(sqlite3 -readonly "$db" "select $columns from $table order by $key;" |
            sha256sum)"; then
            return 1
        fi
        printf '%s %s\n' "$table" "${line%% *}"
    done
}

# The line of one table from a fingerprint held in a variable.
fp_line() {
    local table="$1" fingerprint="$2"
    sed -n "s/^$table //p" <<<"$fingerprint"
}

# The tables whose line differs, one name per line. The caller sends it to
# stderr: it is a message for a human, not for the next command.
name_differences() {
    local left="$1" right="$2" pair table

    for pair in $TABLES; do
        table="${pair%%:*}"
        if [ "$(fp_line "$table" "$left")" != "$(fp_line "$table" "$right")" ]; then
            printf '%s\n' "$table"
        fi
    done
}

# Both series go out on every run that reaches this function: a run that stayed
# silent would look exactly like a run that never happened, and the alert reads
# `ok`. On a failure the timestamp is read back from the file rather than stamped
# with the clock, because the staleness rule counts from it: a fresh one would
# hide a sync that has been failing all along.
publish() {
    local ok="$1" diverged="$2" timestamp=""
    ( umask 022; mkdir -p "$(dirname "$PROM")"; chmod 0755 "$(dirname "$PROM")" )
    if [ "$ok" = 1 ]; then
        timestamp="$(date +%s)"
    elif [ -f "$PROM" ]; then
        timestamp="$(sed -n '/^wg_vpn_sync_timestamp_seconds /{s///;p;q;}' "$PROM")"
    fi
    {
        [ -z "$timestamp" ] ||
            printf 'wg_vpn_sync_timestamp_seconds %s\n' "$timestamp"
        printf 'wg_vpn_sync_ok %s\n' "$ok"
        printf 'wg_vpn_sync_diverged %s\n' "$diverged"
    } > "$PROM.tmp"
    chmod 0644 "$PROM.tmp"
    mv -f "$PROM.tmp" "$PROM"
}

# One exit for every path that leaves the database as it was. The fetched copy is
# removed first, whatever the reason: it is the one file here that holds every
# peer's key.
fail() {
    local diverged="$1"
    shift
    rm -f "$DL"
    echo "sync: $*" >&2
    publish 0 "$diverged"
    exit 1
}

# A copy that did not move is not a Panel that runs. The run that installed the
# database writes the stamp before it starts the Panel, so a start that failed
# leaves the next run with nothing to install — and it would publish `ok 1` over
# a standby that answers no tunnel, surfacing only at failover. Starting it is
# the repair; a start that fails is the failure the operator has to see now.
ensure_panel_running() {
    if grep -qx wg-easy <<< "$("${COMPOSE[@]}" ps --status running --services 2>/dev/null)"; then
        return 0
    fi
    if ! "${COMPOSE[@]}" start wg-easy; then
        fail 0 "wg-easy was not running and would not start; the Panel is down"
    fi
}

# Both directories are this script's to create, and they are made under a umask
# of their own: the run's 077 would leave a directory 0700, which node-exporter
# cannot read and the `wg-sync` account cannot traverse. Each names the mode
# `setup` declares for it, and the owner is set the way the copy's own `chown`
# sets it — on the host itself, best effort, and never under WG_ROOT.
( umask 022; mkdir -p "$(dirname "$DL")"; chmod 0750 "$(dirname "$DL")" )
( umask 022; mkdir -p "$(dirname "$PROM")"; chmod 0755 "$(dirname "$PROM")" )
[ -z "$WG_ROOT" ] && chown root:wg-sync "$(dirname "$DL")" || true

# One run at a time. systemd starts no second copy of a oneshot, but a by-hand
# `vpn-sync` overlaps the tick, and both write the same $DL: on rbp1's first
# forced run the timer's refusal deleted the fetched copy while the manual run
# was still reading it, and the manual run reported "the database ... sent could
# not be read". A second run waits for the first to finish instead of skipping:
# a `--force` that exited quietly would tell the operator its copy was installed
# when nothing was, and the run it waits on is a few seconds of fetch and swap.
# The wait is bounded so a run that wedges on the fetch cannot hold this one
# forever; a run that cannot take the lock exits without publishing, because the
# run holding it is the one that records the result, and exits 1 so a by-hand
# `--force` that lost the wait reads as the failure it is.
LOCK="@WG_SYNC_DIR@/sync.lock"
LOCK_WAIT="${WG_SYNC_LOCK_WAIT:-20}"
exec 9>>"$WG_ROOT$LOCK"
if ! flock -w "$LOCK_WAIT" 9; then
    echo "sync: another run held $WG_ROOT$LOCK for ${LOCK_WAIT}s; nothing done" >&2
    exit 1
fi

# Only now, with the lock in hand, does this run own `$DL` and `$DB.tmp`, so only
# now may it remove them however it ends — including a kill or a failure inside
# `publish`, which the per-path removals could not cover. A run still waiting
# above shares neither file with the holder it waits for, and a trap set before
# the lock would have deleted the holder's in-flight copy on a timeout or a
# Ctrl-C: the cross-run deletion this lock exists to prevent.
trap 'rm -f "$DL" "$DB.tmp"' EXIT

# The host that holds the address is the host clients are using. Fetching is
# harmless, but the swap stops the Panel, and that drops every tunnel this host
# is carrying. So it defers, and reports healthy: the copy it has is as current
# as it needs to be while the authority is the one being read. The Panel is not
# started here, though the nothing-changed path below is: keepalived's track
# script drops the address when the container is down, so this state belongs to
# the handover, and a `compose` call here would be a second writer on the host
# carrying the traffic.
if [ -f "$VRRP_STATE" ] &&
    [ "$(tr -d '[:space:]' < "$VRRP_STATE")" = master ]; then
    publish 1 0
    exit 0
fi

# The authority hands out one file through one restricted key: the account's
# authorized_keys runs `cat` on the snapshot and nothing else, so a range of
# addresses and a command are the whole of what this connection can do.
# `-T` is not decoration: ssh asks for a pty when a person runs this from an
# interactive session, and a pty rewrites a binary database on the way through
# (line endings, echo). The timer's stdin is /dev/null and never asks, so the
# corruption would only ever appear on a by-hand run.
if ! ssh -T -i "$KEY" -o BatchMode=yes -o StrictHostKeyChecking=accept-new \
    -o ConnectTimeout=5 -o ServerAliveInterval=5 -o ServerAliveCountMax=3 \
    "wg-sync@$AUTHORITY" > "$DL"; then
    fail 0 "could not fetch the database from wg-sync@$AUTHORITY"
fi

# A zero-byte answer is what a failed copy looks like once the redirect has
# already created the file, and an integrity check on a torn one prints anything
# but ok. Neither may take the place of the database.
if [ ! -s "$DL" ] ||
    [ "$(sqlite3 -readonly "$DL" 'pragma integrity_check;' 2>/dev/null || true)" != ok ]; then
    fail 0 "what $AUTHORITY sent is empty, or not a sound database"
fi

local_fp="$(fingerprint "$DB")" ||
    fail 0 "could not read $DB; is wg-easy's database where the stack puts it?"

stamp_fp=""
if [ -s "$STAMP" ]; then
    stamp_fp="$(cat "$STAMP")"
fi

# Two refusals, both about the same thing: this host's copy is not the one the
# stamp describes, so writing over it could erase a peer the operator added here.
# A host that has never installed is the same case with nothing to compare, and
# it is the first tick after the account was made.
if [ -z "$stamp_fp" ] && [ "$WG_SYNC_FORCE" != 1 ]; then
    fail 1 "no stamp at $STAMP: this host has never installed the authority's database" \
        "and the local copy may hold peers that would be lost"
fi
if [ -n "$stamp_fp" ] && [ "$local_fp" != "$stamp_fp" ] &&
    [ "$WG_SYNC_FORCE" != 1 ]; then
    {
        echo "sync: $DB differs from the stamp at $STAMP; these tables moved:"
        name_differences "$local_fp" "$stamp_fp"
        echo "sync: refusing to overwrite this host's copy. WG_SYNC_FORCE=1 installs anyway."
    } >&2
    rm -f "$DL"
    publish 0 1
    exit 1
fi

snapshot_fp="$(fingerprint "$DL")" ||
    fail 0 "the database $AUTHORITY sent could not be read"

# Nothing anywhere has changed: no table differs between the local copy, the
# stamp and what arrived. Comparing all three is what keeps a forced run able to
# repair a local edit while the authority itself stands still.
if [ -n "$stamp_fp" ] && [ "$snapshot_fp" = "$stamp_fp" ] &&
    [ "$local_fp" = "$stamp_fp" ]; then
    rm -f "$DL"
    ensure_panel_running
    publish 1 0
    exit 0
fi

# The Panel holds the database open and writes to it, so it is stopped before the
# file under it is replaced. The window is a few seconds on a host no client is
# using: this host does not hold the address, which the defer above established.
if ! "${COMPOSE[@]}" stop wg-easy; then
    fail 0 "could not stop wg-easy; the database was not replaced"
fi

# 0600 root: a fixture runs as a normal account with no root to give the file to,
# and WG_ROOT is set under that seam alone. The copy lands beside the live file
# and is renamed over it, so a run that dies mid-write leaves the old database
# whole: `install` writes in place, and half a database is not a database.
if [ -n "$WG_ROOT" ]; then
    installed=0
    install -m 0600 "$DL" "$DB.tmp" || installed=1
else
    installed=0
    install -m 0600 -o root -g root "$DL" "$DB.tmp" || installed=1
fi
if [ "$installed" -ne 0 ]; then
    rm -f "$DB.tmp"
    "${COMPOSE[@]}" start wg-easy || true
    fail 0 "could not stage the fetched database over $DB"
fi
# The rename is the last step that can leave the panel stopped, and `set -e`
# would end the run before publishing anything: the metric would freeze at the
# last healthy timestamp while the host serves nothing.
if ! mv -f "$DB.tmp" "$DB"; then
    "${COMPOSE[@]}" start wg-easy || true
    fail 0 "could not rename $DB.tmp over $DB"
fi

# The stamp is the fingerprint of the fetched file, taken before the swap, not a
# re-read of the database afterwards: `install` copies the bytes that were just
# checked and fingerprinted, and its exit code says whether that landed, so a
# second read could only prove what the first already did. It is written before
# the start, because it describes what is on disk now: a panel that fails to
# start must not leave the next run refusing its own install as a local edit.
# Temp-then-mv: a half-written stamp would refuse every run.
printf '%s\n' "$snapshot_fp" > "$STAMP.tmp"
chmod 0644 "$STAMP.tmp"
mv -f "$STAMP.tmp" "$STAMP"

# A Panel that does not come back is the one failure the operator has to see now:
# the file is in place and the tunnels are down until somebody starts it.
if ! "${COMPOSE[@]}" start wg-easy; then
    fail 0 "installed the database but wg-easy did not start; the Panel is down"
fi

rm -f "$DL"
publish 1 0

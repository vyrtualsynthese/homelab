# Restore a PostgreSQL database

> **In one line.** The command sequence: find the newest dump, prove it in a scratch instance, then
> — only when the choice is made — restore production, `globals.sql` first.
>
> **Use it when** a database on the shared instance is lost, or the drill that proves the dumps
> restore is due · **Verified** 2026-12-15 · **Kind:** how-to
>
> **Sources** `cluster/helm/backup/values.yaml`, `docs/how-it-works/backups.md`,
> `docs/backup/postgresql.md`, the drill log in `docs/runbooks/restore.md`

**Destructive.** A restore decides what the target database holds, and it does not ask. Pointed at
a rebuilt database it fills it; pointed at one that still has its own data, it stops at the first
object that already exists and leaves the restored objects mixed into that database. Anything
written after the dump is gone once the restore completes. The drill path below restores into a
throwaway instance and only *reads* production.

This runbook has two uses. The first is the **drill**, run before anything goes wrong: it proves the
dumps restore and that the person doing it knows the steps. The second is the **real restore**, after
data loss. The commands are the same; only the target changes, see
[Restoring the production instance](#restoring-the-production-instance).

## Preconditions

- A dump exists, no older than 14 days (the retention on the `postgres-dumps` claim).
- `kubectl` access to the cluster, namespace `databases`, and the ability to create a pod there.
- No dump run in progress, because the claim is ReadWriteOnce (one node's disk, one writer of
  record — several pods on the *same* node can mount it):

  ```bash
  kubectl -n databases get pods -l app=postgres-dump
  ```

  Empty output means the 03:30 job is not running. Both pods below are pinned to `nas`, where the
  claim lives; a pod scheduled elsewhere stays `Pending` on the volume.
- `<db>` and `<role>` are known: they are in the log of
  [`postgres-add-database.md`](postgres-add-database.md). A database on this instance was created
  only by that procedure, so the log is the authority on the pair.
- The image `postgres:18.7` is already on `nas` (the instance runs it), so the pods below start
  without a pull.

## Step 1 — find the newest dump

**If the claim itself is gone** — the case after `nas` lost its disk — the dumps are not on it: they
are in the `nodes-nas` restic repository in the OVH bucket, and
[`restore.md`](restore.md) section 1 brings them back, including the `globals.sql` this procedure
needs when the roles are gone too. Restore those files to a working directory first, then run the
steps below against it as if it were `/dumps`.
Mount the claim read-only in a pod that does nothing but list it. It stays up for the rest of the
procedure, so the dump file is one `ls` away.

```bash
kubectl -n databases apply -f - <<'EOF'
apiVersion: v1
kind: Pod
metadata:
  name: dumps-ls
spec:
  restartPolicy: Never
  nodeSelector:
    kubernetes.io/hostname: nas
  securityContext:
    runAsUser: 999
    runAsGroup: 999
  containers:
    - name: ls
      image: postgres:18.7
      command: ["sh", "-c", "sleep 7200"]
      volumeMounts:
        - name: dumps
          mountPath: /dumps
          readOnly: true
  volumes:
    - name: dumps
      persistentVolumeClaim:
        claimName: postgres-dumps
EOF
kubectl -n databases exec dumps-ls -- ls -lt /dumps
```

The newest file is the first line. Names are `<db>-<UTC>.dump`, for example
`koillection-20261113T033002Z.dump`, so the timestamp in the name is the moment the dump was taken —
`ls -lt` sorts by modification time, which is when the dump finished writing.

Success: the list contains `<db>-<recent>.dump` and a few older ones. What a failure means:

| Output | Cause |
|---|---|
| directory empty | No application database has been dumped, or the job has been failing; check `kubectl -n databases get jobs -l app=postgres-dump`. |
| only `<db>-…dump.partial` | The last run died mid-dump. It is not verified and must not be used; take an older `.dump`. |
| no file for `<db>` | The database did not exist at 03:30 the night before, or the run failed on it. Check the dump Job's logs. |

Only files ending in `.dump` are good: the script writes `.partial`, checks the file is non-empty
and that `pg_restore --list` can read it, and only then renames it.

## Step 2 — start a scratch instance

A separate, empty PostgreSQL of the same major version, in the same namespace, with its own
`emptyDir` as data directory and the dumps claim mounted read-only. It listens on `127.0.0.1` only,
so nothing else in the cluster can reach it while it exists.

```bash
kubectl -n databases apply -f - <<'EOF'
apiVersion: v1
kind: Pod
metadata:
  name: postgres-restore
spec:
  restartPolicy: Never
  nodeSelector:
    kubernetes.io/hostname: nas
  securityContext:
    runAsUser: 999
    runAsGroup: 999
    fsGroup: 999
  containers:
    - name: postgres
      image: postgres:18.7
      args: ["-c", "listen_addresses=127.0.0.1"]
      env:
        - name: PGDATA
          value: /var/lib/postgresql/data/pgdata
        - name: POSTGRES_PASSWORD
          valueFrom:
            secretKeyRef:
              name: postgres-superuser
              key: postgres-password
      volumeMounts:
        - name: data
          mountPath: /var/lib/postgresql/data
        - name: dumps
          mountPath: /dumps
          readOnly: true
  volumes:
    - name: data
      emptyDir: {}
    - name: dumps
      persistentVolumeClaim:
        claimName: postgres-dumps
EOF
kubectl -n databases wait --for=condition=Ready pod/postgres-restore --timeout=120s
kubectl -n databases logs postgres-restore
```

Success: the log ends with `database system is ready to accept connections`. The `wait` above only
proves the container started; the log line is the real readiness check. The `emptyDir` is deleted
with the pod, so nothing here can be confused with the real data later.

`POSTGRES_PASSWORD` is required by the image on first start; with `listen_addresses=127.0.0.1` and
`pg_hba` defaults it is only reachable from inside the pod's own network namespace, which is all
this procedure needs.

## Step 3 — restore the dump

Open a shell in the scratch pod. Everything below runs inside it, as the `postgres` OS user, over
the local socket — no password, nothing on the cluster network.

```bash
kubectl -n databases exec -it postgres-restore -- bash
```

```bash
# 1. The role the restored objects will belong to. No password: it never logs in here.
psql -U postgres -d postgres -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE <role> LOGIN NOSUPERUSER NOCREATEROLE NOCREATEDB NOREPLICATION;"

# 2. The target database, owned by the role exactly as in production. Ownership matters:
#    from PostgreSQL 15 on, schema "public" belongs to the database owner, so a role that
#    does not own the target cannot create tables in it.
createdb -U postgres -O <role> "<db>_restore"

# 3. The dump itself.
pg_restore -U postgres -d "<db>_restore" --no-owner --role=<role> --exit-on-error \
  /dumps/<db>-<UTC>.dump
echo "exit status: $?"
```

Any statement in the dump that names a role — a table grant to `backup`, an extension owned by
another role — needs that role to exist in the scratch instance too, or it fails. The dump's table
of contents lists them: `pg_restore --list /dumps/<db>-<UTC>.dump` before running the restore.

Why these flags:

| Flag | Effect |
|---|---|
| `--no-owner` | Does not replay the original `ALTER … OWNER TO`. Ownership in the scratch instance comes from the role the restore runs as, which is what makes a dump restorable on a rebuilt cluster where object OIDs and owners differ. |
| `--role=<role>` | Runs the restore session as the application's role, so the objects it creates belong to that role. The role must exist first (statement 1), or `SET ROLE` fails immediately. |
| `--exit-on-error` | Stops at the first failing statement instead of collecting warnings. Without it a partially restored database can still exit 0 with `warning: errors ignored on restore: N`, and the row counts later would not tell you which tables are missing. |

If the dump contains `CREATE EXTENSION`, the restore may stop there: `SET ROLE <role>` is not a
superuser, and most extensions require one. Create the extensions first, as the superuser:

```bash
psql -U postgres -d "<db>_restore" -c "CREATE EXTENSION IF NOT EXISTS <extension>;"
```

`pg_restore --list /dumps/<db>-<UTC>.dump | grep -i 'EXTENSION'` says which ones, without touching
the target.

Success: `pg_restore` prints nothing, and `echo $?` prints `0`. It printing `errors ignored on
restore` means the restore is **not** good — stop here and read the errors.

Leave the shell with `exit` when done; the pod keeps running for the checks below.

## Step 4 — check the row counts

Two or three tables, counted on both sides. Pick tables that the application writes to, not lookup
tables that never change: a restore that drops every row of a static table looks identical to a
correct one.

List the tables first, in the scratch instance:

```bash
kubectl -n databases exec -it postgres-restore -- \
  psql -U postgres -d "<db>_restore" -c '\dt'
```

Then count, from the production instance (a count only, as the superuser over the local socket — no
password needed) and from the scratch instance:

```bash
kubectl -n databases exec -it statefulset/postgres -c postgres -- \
  psql -U postgres -d "<db>" -c 'SELECT count(*) FROM <table1>;' -c 'SELECT count(*) FROM <table2>;'

kubectl -n databases exec -it postgres-restore -- \
  psql -U postgres -d "<db>_restore" -c 'SELECT count(*) FROM <table1>;' -c 'SELECT count(*) FROM <table2>;'
```

Success: identical numbers for every table counted. Which is exact for a fresh dump and the right
expectation in a disaster. In a drill, production keeps writing: a difference has to be explained by
the time between the dump and the count — check the dump's timestamp in its name — and a table that
lost rows instead of gaining them is not explained by time.

Do not use `pg_stat_user_tables.n_live_tup` for this: it is an estimate refreshed by the statistics
collector, and a fresh restore has not been analysed yet. Row counts prove that the rows arrived;
they say nothing about constraints, indexes or sequences — a restore that loses those still passes
this check, which is why `--exit-on-error` and the silence in Step 3 matter as much as the numbers.

## Step 5 — teardown

```bash
kubectl -n databases delete pod postgres-restore dumps-ls
kubectl -n databases get pods
```

Deleting `postgres-restore` deletes its `emptyDir`; deleting `dumps-ls` releases the read-only mount
on the claim. The claim, the StatefulSet and the Service are untouched — never delete those as part
of a drill.

Success: `get pods` no longer lists either pod, and `postgres-0` is still `Running`.

## Step 6 — record the drill

A drill that is not written down did not happen; the next person has to assume the dumps are
untested.

| Date (UTC) | Database | Dump restored | Tables checked | Source rows | Restored rows | Result | Operator |
|---|---|---|---|---|---|---|---|

The dump side is proved: on 2026-11-13 the CronJob produced dumps of the `acceptance` database and
`pg_restore --list` read each one clean. **No restore has been recorded here yet**, so this runbook
stays `pending`: a dump nobody has restored from is a file, not a backup. The first row is written
when the drill is run — the steps below are what produces it.

## Restoring the production instance

The same steps, with the target being the real instance instead of the scratch one. This is the case
after `nas` survives but the database pod or its claim did not.

1. Recreate the data claim, let the Application rebuild the pod, then force the bootstrap Job. In
   order.

   First, switch auto-sync off for the `postgres` Application in the ArgoCD UI. That is where
   automation lives in this repo — no Application file records `syncPolicy.automated` — and with it
   on, `selfHeal` puts the replica back within seconds of the scale below.

   ```bash
   # 1. Take the StatefulSet out of the way before touching the claim. Deleting the pod alone
   #    deadlocks: the StatefulSet recreates it at once, the new pod names the claim, and
   #    kubernetes.io/pvc-protection holds the claim in Terminating for as long as ANY pod
   #    references it — whatever phase that pod is in.
   kubectl -n databases scale statefulset postgres --replicas=0
   kubectl -n databases wait --for=delete pod/postgres-0 --timeout=120s
   # 2. Delete the damaged claim. That is destructive to the claim, not to the bytes:
   #    local-path runs reclaimPolicy: Retain, so deleting the claim leaves the
   #    backing directory on nas in place and turns the PV Released. A new claim of
   #    the same name provisions a fresh, empty directory; the old Released PV has
   #    to be deleted by hand, and its directory removed when the space is wanted.
   #    This is still the step that loses the data path when the dumps were the only copy.
   kubectl -n databases delete pvc postgres-data
   # 3. Recreate the claim, the StatefulSet and the pod from git. The sync restores the
   #    replica count to the chart's value.
   argocd app sync postgres
   # 4. Wait for the new server, not for pod Ready: the exporter sidecar cannot
   #    authenticate until the Job below has created its role, so the pod stays
   #    NotReady until then and `--for=condition=Ready` would time out.
   kubectl -n databases wait --for=jsonpath='{.status.phase}'=Running pod/postgres-0 --timeout=300s
   timeout 300 bash -c 'until kubectl -n databases exec postgres-0 -c postgres -- pg_isready -U postgres >/dev/null 2>&1; do sleep 3; done'
   ```

   Switch auto-sync back on once the instance answers.

   If only the pod was lost, none of that is needed: `kubectl -n databases delete pod postgres-0`
   and the StatefulSet recreates it on the surviving claim, with every row intact. The claim is the
   data; the pod is not. Do not delete the claim to "restart cleanly".

   Then force the bootstrap Job:

   ```bash
   kubectl -n databases delete job -l app=postgres-bootstrap
   kubectl -n databases wait --for=condition=complete job -l app=postgres-bootstrap --timeout=300s
   ```

   That Job is what creates the `backup` and `postgres_exporter` roles, and it will not do so by
   itself: its name is content-addressed (`postgres-bootstrap-<digest>`) and it has no TTL, so the
   completed object from before the rebuild is still in the namespace and never runs again. Without
   this step `backup` does not exist, the restore's `GRANT CONNECT … TO backup` fails, and the
   nightly dump breaks. Deleting the object is how it is re-run: its SQL is idempotent
   (`CREATE ROLE … WHERE NOT EXISTS … \gexec`), so it changes nothing that already exists.

   If the `wait` answers `no matching resources found`, the Job has not been recreated yet — sync
   the `postgres` Application (it is a normal resource in the chart, not a sync hook) and repeat the
   `wait`. The four instance Secrets from [`../secrets.md`](../secrets.md) must exist first: a
   missing `pg-backup` leaves the Job's pod in `CreateContainerConfigError`, which the `wait` will
   report only as a timeout.

2. For each database in the add-database log, settle its password **before** touching the role,
   because a role whose password no Secret holds is an application that cannot log in. The Secrets
   are not inside the dumps.

   - If `databases/pg-<role>` survived, read the password from it and use that value verbatim. Do
     not create or overwrite anything:

     ```bash
     kubectl -n databases get secret "pg-<role>" -o jsonpath='{.data.password}' | base64 -d
     ```

   - If it is gone, generate one (`openssl rand -hex 24`) and create both copies, as in steps 1–2 of
     [`postgres-add-database.md`](postgres-add-database.md). Where the application's Secret also
     survived, only its password key is written; where it did not, recreate it with every key its
     chart reads — the list is in [`../secrets.md`](../secrets.md). `kubectl create secret` fails
     hard on an existing name, so check before running it.

3. Recreate the role and the database with the password from step 2: the SQL block of step 3 in
   [`postgres-add-database.md`](postgres-add-database.md) — `CREATE ROLE … LOGIN PASSWORD …`, the
   `CREATE DATABASE … OWNER`, `REVOKE ALL ON DATABASE … FROM PUBLIC` and both `GRANT CONNECT`
   statements. The database must exist and be empty; the restore fills it.

4. Before step 5 touches it, check whether the target database still holds data, and dump it if it
   does. Step 5 does not ask twice, and both of its failures are quiet about what they cost:
   against an empty database it simply fills it — including the wrong one — and against a database
   that still holds its data it stops at the first object that already exists, leaving the restored
   objects mixed into the old database with nothing left to separate them.

   Step 3 recreates the database, so a restore that followed it finds nothing here. The listing is
   what proves that — any table it prints means the database survived with its data:

   ```bash
   kubectl -n databases exec statefulset/postgres -c postgres -- \
     psql -U postgres -d "<db>" -c '\dt'
   ```

   Dump it to the pod's `/tmp`, copy the file off before the pod is recreated — the writable layer
   goes with it — then delete the copy on the pod, so no export of production data stays there:

   ```bash
   kubectl -n databases exec -it statefulset/postgres -c postgres -- bash
   # inside: pg_dump -U postgres -Fc -d "<db>" -f /tmp/<db>-pre-restore-<UTC>.dump
   kubectl -n databases cp postgres-0:/tmp/<db>-pre-restore-<UTC>.dump ./
   kubectl -n databases exec postgres-0 -c postgres -- rm /tmp/<db>-pre-restore-<UTC>.dump
   ```

   The dump is custom-format (`-Fc`), so `pg_restore --list` reads it and `pg_restore` restores it
   with the flags of step 5. It holds the database only: the roles and their passwords come from the
   Secrets, not from a dump. Put it back into a database emptied first (step 3), because a dump
   carries no `DROP` statements; against the database it came from, `pg_restore --clean --if-exists`
   is what removes the objects it replaces.

5. Get the chosen dump onto the database pod and restore it. The database pod does not mount the
   dumps claim, so the file is copied over first.

   The restore reads `postgres-dumps`. That claim survives losing the pod or the StatefulSet, but
   **not** deleting the claim or the `databases` namespace: `helm.sh/resource-policy: keep` only
   covers a `helm uninstall`, and `argocd.argoproj.io/sync-options: Delete=false` only covers an
   ArgoCD prune — neither intercepts a namespace deletion. Because the class is `Retain`, the bytes
   are still on `nas` after a namespace deletion, but the claim object is gone and nothing here
   rebuilds it, so treat a namespace deletion as "no local copy". If step 1 deleted the claim too,
   or the disk under it is gone, there is no local copy either: the dumps are in the `nodes-nas`
   stream in the OVH bucket, mirrored nightly at Scaleway, and
   [`restore.md`](restore.md) section 1 brings them back. Check the claim before promising a
   restore:

   ```bash
   kubectl -n databases get pvc postgres-dumps
   ```

   The dump is only readable through the `dumps-ls` helper pod: no dump run is in progress and
   therefore nothing else is mounting it right now, and the drill's teardown deletes it.
   **`dumps-ls` must exist before the copy runs** — create it with the manifest from
   [Step 1](#step-1-find-the-newest-dump) when the `get` below is empty:

   ```bash
   kubectl -n databases get pod dumps-ls   # empty: create it with the manifest from Step 1
   kubectl -n databases exec dumps-ls -- ls -lt /dumps
   kubectl -n databases cp dumps-ls:/dumps/<db>-<UTC>.dump postgres-0:/tmp/
   kubectl -n databases exec -it statefulset/postgres -c postgres -- bash
   # inside: pg_restore -U postgres -d "<db>" --no-owner --role=<role> --exit-on-error \
   #           /tmp/<db>-<UTC>.dump
   ```

   The restore must finish **before** the application pod starts, otherwise it writes into a
   database that is still being filled and the row counts never match again.

The case this runbook does not cover alone: **`nas`'s disk is lost.** The dumps are not lost with
it — they are in the `nodes-nas` stream in the OVH bucket, mirrored at Scaleway, and
[`restore.md`](restore.md) section 1 brings them back first. Run that, then this procedure against
the recovered claim.

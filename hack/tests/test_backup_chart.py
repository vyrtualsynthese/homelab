"""Tests for the backup chart's rendered shapes.

Every assertion here is about something the cluster will do later: which node a job is
pinned to, which directories it may write, and whether restic is told to resume from the
previous night's snapshot. The chart is rendered with `helm template` rather than parsed
as YAML so that a template error fails the suite.
"""

import json
import pathlib
import subprocess
import unittest

import yaml

CHART = pathlib.Path(__file__).resolve().parents[2] / "cluster/helm/backup"


def render():
    out = subprocess.run(
        ["helm", "template", "backup", str(CHART), "-f", str(CHART / "values.yaml"), "--namespace", "backup"],
        check=True, capture_output=True, text=True,
    ).stdout
    return [d for d in yaml.safe_load_all(out) if d]


def crons():
    return [d for d in render() if d["kind"] == "CronJob"]


def pod_of(name):
    return next(c for c in crons() if c["metadata"]["name"] == name)["spec"]["jobTemplate"]["spec"]["template"]["spec"]


def values():
    return yaml.safe_load((CHART / "values.yaml").read_text())


def scripts():
    return {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}["backup-scripts"]


class NodeJobTests(unittest.TestCase):
    def test_one_job_per_node_with_its_stream_label(self):
        labels = {c["metadata"]["name"]: c["metadata"]["labels"]["homelab.io/backup-stream"] for c in crons()}
        self.assertEqual(labels["backup-node-nas"], "nodes-nas")
        self.assertEqual(labels["backup-node-nuc0"], "nodes-nuc0")
        self.assertEqual(labels["backup-node-streaming"], "nodes-streaming")

    def test_node_jobs_are_forbid_and_pinned(self):
        node_jobs = [c for c in crons() if c["metadata"]["name"].startswith("backup-node-")]
        self.assertEqual(len(node_jobs), 3)
        for c in node_jobs:
            self.assertEqual(c["spec"]["concurrencyPolicy"], "Forbid")
            node = c["metadata"]["name"].removeprefix("backup-node-")
            self.assertEqual(c["spec"]["jobTemplate"]["spec"]["template"]["spec"]["nodeSelector"],
                             {"kubernetes.io/hostname": node})

    def test_every_row_reaches_its_rows_configmap(self):
        cms = {d["metadata"]["name"]: json.loads(d["data"]["rows.json"]) for d in render()
               if d["kind"] == "ConfigMap" and d["metadata"]["name"].startswith("backup-rows-")}
        for node, cfg in values()["nodes"].items():
            self.assertEqual(len(cms[f"backup-rows-{node}"]["claims"]), len(cfg["claims"]))

    def test_rows_are_unique(self):
        rows = [(r["namespace"], r["claim"]) for cfg in values()["nodes"].values() for r in cfg["claims"]]
        self.assertEqual(len(rows), len(set(rows)))

    def test_no_job_initialises_a_repository(self):
        self.assertNotIn("restic init", json.dumps(render()))

    def test_every_restic_call_retries_the_lock(self):
        script = scripts()["backup-node.py"]
        self.assertIn('"--retry-lock"', script)
        self.assertIn('"2h"', script)

    def test_snapshots_are_grouped_by_node_not_by_pod(self):
        # Without an explicit host, restic names each snapshot after the pod, never finds a
        # parent, and rescans every gigabyte every night.
        script = scripts()["backup-node.py"]
        self.assertIn('"--host"', script)
        self.assertIn('f"node={node}"', script)

    def test_each_root_reaches_the_backup_container(self):
        for node, cfg in values()["nodes"].items():
            args = pod_of(f"backup-node-{node}")["containers"][0]["args"]
            self.assertEqual(args.count("--root"), len(cfg["roots"]))

    def test_the_streaming_job_guards_minecraft_with_rcon_and_a_secret_ref(self):
        pod = pod_of("backup-node-streaming")
        env = {e["name"]: e for e in pod["containers"][0]["env"]}
        self.assertEqual(env["SNAPSHOT_RCON_HOST"]["value"],
                         "minecraft-server-rcon.minecraft.svc.cluster.local")
        self.assertEqual(env["SNAPSHOT_RCON_PORT"]["value"], "25575")
        secret = env["SNAPSHOT_RCON_PASSWORD"]
        self.assertNotIn("value", secret)
        self.assertEqual(secret["valueFrom"]["secretKeyRef"],
                         {"name": "backup-minecraft-rcon", "key": "password"})
        self.assertIn("rcon_hook.py", scripts())

    def test_other_node_jobs_have_no_rcon_hook(self):
        for node in ("nas", "nuc0"):
            env = {e["name"] for e in pod_of(f"backup-node-{node}")["containers"][0]["env"]}
            self.assertFalse(any(name.startswith("SNAPSHOT_RCON_") for name in env), node)

    def test_the_node_job_owns_the_whole_sequence_in_one_python_container(self):
        pod = pod_of("backup-node-streaming")
        self.assertEqual([c["name"] for c in pod["initContainers"]], ["restic-binary"])
        self.assertEqual([c["name"] for c in pod["containers"]], ["backup"])
        self.assertIn("python", pod["containers"][0]["command"][0])
        self.assertIn("/scripts/backup-node.py", pod["containers"][0]["command"])

    def test_host_data_is_never_mounted_writable(self):
        # The claims and the node's /etc arrive by hostPath, so the only thing that may be
        # labelled writable is the empty staging volume. A hostPath mounted writable would let
        # a job write into a live claim.
        for c in crons():
            pod = c["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            kinds = {}
            for volume in pod["volumes"]:
                kinds[volume["name"]] = (
                    "hostPath" if "hostPath" in volume
                    else "configMap" if "configMap" in volume
                    else "emptyDir"
                )
            for container in pod.get("initContainers", []) + pod["containers"]:
                for mount in container["volumeMounts"]:
                    if kinds[mount["name"]] == "emptyDir":
                        continue
                    self.assertTrue(
                        mount.get("readOnly"),
                        f"{c['metadata']['name']} {container['name']} {mount['mountPath']}")

    def test_no_node_job_copies_the_etcd_snapshot_directory(self):
        # The interim bridge until 2026-11-25: the two control-plane jobs mounted the directory
        # and handed it to restic. Each server uploads its own snapshots to the bucket now, so a
        # mount here would carry the same data a second time.
        snap = "/var/lib/rancher/k3s/server/db/snapshots"
        for name in ("backup-node-nas", "backup-node-nuc0", "backup-node-streaming"):
            hosts = {v["hostPath"]["path"] for v in pod_of(name)["volumes"] if "hostPath" in v}
            self.assertNotIn(snap, hosts)
            args = pod_of(name)["containers"][0]["args"]
            self.assertNotIn("/host/etcd-snapshots", args)


class NfsJobTests(unittest.TestCase):
    def test_one_backup_per_row(self):
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        lines = [line for line in cms["backup-nfs-paths"]["nfs-paths.txt"].splitlines() if line.strip()]
        self.assertEqual(len(lines), len(values()["nfs"]["paths"]))

    def test_the_exclude_words_are_not_shell_expanded(self):
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        self.assertIn("set -f", cms["backup-scripts"]["backup-nfs.sh"])

    def test_missing_export_fails_the_run(self):
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        self.assertIn('[ -d "$path" ] ||', cms["backup-scripts"]["backup-nfs.sh"])

    def test_exports_are_mounted_read_only(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-nfs")
        nfs = [v for v in job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["volumes"] if "nfs" in v]
        self.assertTrue(nfs)
        for v in nfs:
            self.assertTrue(v["nfs"]["readOnly"])

    def test_every_export_is_mounted_from_the_configured_server(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-nfs")
        nfs = [v["nfs"] for v in job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["volumes"] if "nfs" in v]
        self.assertEqual({n["server"] for n in nfs}, {values()["nfs"]["server"]})
        self.assertEqual({n["path"] for n in nfs}, {row["path"] for row in values()["nfs"]["paths"]})

    def test_job_runs_on_nas_with_its_stream_label(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-nfs")
        self.assertEqual(job["metadata"]["labels"]["homelab.io/backup-stream"], "nfs")
        self.assertEqual(job["spec"]["jobTemplate"]["spec"]["template"]["spec"]["nodeSelector"],
                         {"kubernetes.io/hostname": "nas"})

    def test_nfs_backup_pins_the_host_too(self):
        self.assertIn('--host nas', scripts()["backup-nfs.sh"])

    def test_an_excluded_word_that_matches_nothing_is_named_before_the_run(self):
        # The node rows are checked by prepare.py; the nfs exports have no prepare step, so the
        # job checks its own words, with the same reading: a name at any depth, a path from the
        # export's root. The line is printed before the restic call of that export.
        script = scripts()["backup-nfs.sh"]
        self.assertIn("matches_exclusion()", script)
        self.assertIn('echo "exclude-unused path=$tag pattern=$pattern"', script)
        self.assertIn('find "$root" -name "$word"', script)
        self.assertIn('-path "$root/$trimmed"', script)
        self.assertLess(script.index("exclude-unused path="), script.index("restic backup"))

    def test_an_unused_word_does_not_fail_the_night(self):
        # A warning, not a failure: an export whose versioning is off has no .stversions yet,
        # and an exclusion that matches nothing costs space rather than data.
        script = scripts()["backup-nfs.sh"]
        block = script[script.index("if ! matches_exclusion"):script.index('set -- "$@" --exclude')]
        self.assertIn('echo "exclude-unused', block)
        self.assertNotIn("exit", block)

    def test_koillection_row_names_the_directory_its_pv_mounts(self):
        paths = [row["path"] for row in values()["nfs"]["paths"]]
        self.assertTrue(any(p.startswith("/mnt/storage/nfs/stash/koillection-") for p in paths))

    def test_excluded_exports_are_absent_not_excluded(self):
        # The operator's decisions: music, media, stash's library, downloads and (2026-11-20) the
        # books library stay on `nas`. An out-of-scope export is a row that does not exist, so the
        # job cannot reach it; an `exclude` is for files inside an export that is backed up.
        paths = [row["path"] for row in values()["nfs"]["paths"]]
        for out_of_scope in ("/mnt/storage/nfs/books", "/mnt/storage/nfs/audio",
                             "/mnt/storage/nfs/plexmedia", "/mnt/storage/nfs/stash"):
            self.assertNotIn(out_of_scope, paths)


class PruneTests(unittest.TestCase):
    def test_runs_sunday_at_noon_outside_every_backup(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-prune")
        self.assertEqual(job["spec"]["schedule"], "0 12 * * 0")

    def test_forgets_each_repository_with_the_agreed_retention(self):
        script = scripts()["prune.sh"]
        for flag in ("--keep-daily", "--keep-weekly", "--keep-monthly", "--prune",
                     "--retry-lock 6h"):
            self.assertIn(flag, script)
        for repo in ("nodes-nas", "nodes-nuc0", "nodes-streaming", "nfs"):
            self.assertIn(repo, script)
        self.assertIn('forget "$RESTIC_PASSWORD" "s3:', script)

    def prune_block(self, script, name):
        start = script.index(f'echo "prune {name}:')
        end = script.find('echo "prune ', start + 1)
        return script[start:end if end != -1 else len(script)]

    def test_only_the_irreplaceable_stream_keeps_years(self):
        # The operator's decision on 2026-11-22 (task #541): the Syncthing photos and the
        # koillection uploads stay recoverable for ten years. The nfs stream inherits the
        # daily and weekly tail and overrides the monthly one; the other three keep 7/4/12 and
        # pass an empty yearly, which the function reads as "no --keep-yearly flag".
        script = scripts()["prune.sh"]
        nfs = self.prune_block(script, "nfs")
        self.assertIn('7 4 24 "10"', nfs)
        for repo in ("nodes-nas", "nodes-nuc0", "nodes-streaming"):
            block = self.prune_block(script, repo)
            self.assertIn('7 4 12 ""', block)

    def test_retention_comes_from_values(self):
        text = (CHART / "values.yaml").read_text()
        self.assertIn("retention:", text)
        self.assertEqual(values()["retention"],
                         {"keepDaily": 7, "keepWeekly": 4, "keepMonthly": 12, "keepYearly": 0})
        nfs = next(s for s in values()["streams"] if s["name"] == "nfs")
        self.assertEqual(nfs["retention"], {"keepMonthly": 24, "keepYearly": 10})
        for stream in values()["streams"]:
            if stream["name"] != "nfs":
                self.assertNotIn("retention", stream)

    def test_prune_finishes_every_repository_before_failing(self):
        # A repository that fails on Sunday must not leave the other three unpruned for the
        # week: the loop remembers the failure and the last test fails the job. Each cluster
        # stream is pruned twice — the primary, then its mirror — so the count is doubled.
        script = scripts()["prune.sh"]
        self.assertNotIn("set -eu", script)
        self.assertIn("failed=0", script)
        self.assertEqual(script.count("|| failed=1"),
                         2 * len([s for s in values()["streams"] if not s.get("external")]))
        self.assertIn('[ "$failed" -eq 0 ]', script)

    def test_prune_runs_one_repository_at_a_time(self):
        # Two restic processes on one repository would fight over the lock; the loop is a
        # sequence, not a fan-out. Each stream's mirror is a repository of its own, pruned
        # after its primary in the same pass through the one `forget` function.
        script = scripts()["prune.sh"]
        self.assertEqual(script.count("restic -r"), 1)
        self.assertEqual(script.count("forget \""),
                         2 * len([s for s in values()["streams"] if not s.get("external")]))

    def test_each_mirror_is_pruned_with_the_primarys_flags(self):
        # `restic copy` never removes a snapshot, so without this second `forget` the mirror
        # would keep every snapshot ever taken. One function carries the flags for both sides,
        # and the retention numbers come from the same `backup.retention` helper.
        script = scripts()["prune.sh"]
        fn = script[script.index("forget() {"):script.index('echo "prune 4')]
        for flag in ("--keep-daily", "--keep-weekly", "--keep-monthly", "--prune"):
            self.assertIn(flag, fn)
        for name in ("nodes-nas", "nodes-nuc0", "nodes-streaming", "nfs"):
            mirror = script[script.index(f'echo "prune {name} mirror:'):]
            mirror = mirror[:mirror.index('|| failed=1')]
            self.assertIn(f"rclone:scw:{values()['mirror']['bucket']}/{name}", mirror)
            self.assertIn('forget "$MIRROR_PASSWORD"', mirror)
        nfs = script[script.index('echo "prune nfs mirror:'):]
        nfs = nfs[:nfs.index('|| failed=1')]
        self.assertIn('7 4 24 "10"', nfs)
        for name in ("nodes-nas", "nodes-nuc0", "nodes-streaming"):
            block = script[script.index(f'echo "prune {name} mirror:'):]
            block = block[:block.index('|| failed=1')]
            self.assertIn('7 4 12 ""', block)

    def test_the_prune_leaves_the_pi_streams_to_their_hosts(self):
        # A Pi writes and prunes its own repository; a prune from the cluster would race the
        # host's own `forget` over the lock.
        script = scripts()["prune.sh"]
        self.assertNotIn("edge-rbp0", script)
        self.assertNotIn("edge-rbp1", script)
        self.assertEqual(len([s for s in values()["streams"] if s.get("external")]), 2)


class CopyTests(unittest.TestCase):
    """The second copy: four cluster repositories written to Scaleway every night."""

    def test_runs_after_the_last_backup_and_before_the_verifier(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-copy")
        self.assertEqual(job["spec"]["schedule"], "0 7 * * *")
        self.assertEqual(job["spec"]["timeZone"], "Europe/Paris")
        self.assertEqual(job["metadata"]["labels"]["homelab.io/backup-stream"], "copy")

    def test_the_copy_job_owns_no_local_data_and_no_token(self):
        pod = pod_of("backup-copy")
        self.assertEqual(pod["nodeSelector"], {"kubernetes.io/hostname": "nas"})
        self.assertFalse(pod["automountServiceAccountToken"])
        self.assertEqual(pod["restartPolicy"], "Never")
        self.assertEqual([m["name"] for m in pod["volumes"]], ["scripts", "bin", "primary-password"])

    def test_one_copy_per_cluster_stream_and_none_for_the_pis(self):
        script = scripts()["copy.sh"]
        self.assertEqual(script.count("copy --from-repo"),
                         len([s for s in values()["streams"] if not s.get("external")]))
        for name in ("nodes-nas", "nodes-nuc0", "nodes-streaming", "nfs"):
            self.assertIn(f"copy {name}", script)
            self.assertIn(f"rclone:scw:{values()['mirror']['bucket']}/{name}", script)
            self.assertIn(f"ashudev-homelab-backup/{name}", script)
        self.assertNotIn("edge-rbp", script)
        self.assertNotIn("restic init", script)

    def test_the_source_password_is_a_file_not_an_env_variable(self):
        # restic 0.19 reads no RESTIC_FROM_PASSWORD for `copy`; the source's password is only
        # a file or a command. The Secret key is mounted as a file.
        script = scripts()["copy.sh"]
        self.assertIn("--from-password-file /secrets/primary/password", script)
        pod = pod_of("backup-copy")
        volume = next(v for v in pod["volumes"] if v["name"] == "primary-password")
        self.assertEqual(volume["secret"]["items"],
                         [{"key": "RESTIC_PASSWORD", "path": "password"}])
        mounts = pod["containers"][0]["volumeMounts"]
        self.assertIn({"name": "primary-password", "mountPath": "/secrets/primary", "readOnly": True}, mounts)

    def test_rclone_is_on_the_path_of_both_jobs(self):
        # The binary is copied into /shared by the init container; restic's rclone backend
        # runs `rclone` from PATH.
        for name in ("backup-copy", "backup-prune"):
            pod = pod_of(name)
            env = {e["name"]: e for e in pod["containers"][0]["env"]}
            self.assertEqual(env["PATH"]["value"], "/shared:/usr/local/bin:/usr/bin:/bin")

    def test_the_job_carries_both_providers_credentials(self):
        pod = pod_of("backup-copy")
        env = {e["name"]: e for e in pod["containers"][0]["env"]}
        self.assertEqual(env["RESTIC_PASSWORD"]["valueFrom"]["secretKeyRef"]["key"], "MIRROR_PASSWORD")
        self.assertEqual(env["RCLONE_CONFIG_SCW_PROVIDER"]["value"], "Scaleway")
        self.assertEqual(env["RCLONE_CONFIG_SCW_REGION"]["value"], values()["mirror"]["region"])
        self.assertEqual(env["RCLONE_CONFIG_SCW_ENDPOINT"]["value"],
                         "https://" + values()["mirror"]["endpoint"])
        self.assertEqual(env["RCLONE_CONFIG_SCW_ACCESS_KEY_ID"]["valueFrom"]["secretKeyRef"]["key"],
                         "SCW_ACCESS_KEY_ID")
        self.assertEqual(env["RCLONE_CONFIG_SCW_SECRET_ACCESS_KEY"]["valueFrom"]["secretKeyRef"]["key"],
                         "SCW_SECRET_ACCESS_KEY")
        # The key writes objects only: rclone must not check or create the bucket.
        self.assertEqual(env["RCLONE_CONFIG_SCW_NO_CHECK_BUCKET"]["value"], "true")

    def test_the_mirror_keys_live_in_their_own_secret(self):
        # Every job on every node reads `backup-restic`, so a key that writes the second copy
        # must not be in it: the mirror's password and Scaleway pair are `backup-mirror`, read
        # by the copy and prune jobs alone.
        self.assertEqual(values()["mirror"]["secretName"], "backup-mirror")
        for name in ("backup-copy", "backup-prune"):
            pod = pod_of(name)
            container = pod["containers"][0]
            self.assertEqual([e["secretRef"]["name"] for e in container["envFrom"]],
                             ["backup-restic"])
            for var in container["env"]:
                ref = var.get("valueFrom", {}).get("secretKeyRef")
                if ref and ref["key"] in ("MIRROR_PASSWORD", "SCW_ACCESS_KEY_ID", "SCW_SECRET_ACCESS_KEY"):
                    self.assertEqual(ref["name"], "backup-mirror", var["name"])

    def test_rclone_and_the_secret_file_are_least_privilege(self):
        pod = pod_of("backup-copy")
        init = pod["initContainers"][0]
        self.assertFalse(init["securityContext"]["allowPrivilegeEscalation"])
        self.assertEqual(init["securityContext"]["capabilities"]["drop"], ["ALL"])
        volume = next(v for v in pod["volumes"] if v["name"] == "primary-password")
        self.assertEqual(volume["secret"]["defaultMode"], 0o400)

    def test_rclone_is_copied_out_of_its_pinned_image(self):
        pod = pod_of("backup-copy")
        init = pod["initContainers"][0]
        self.assertEqual(init["image"], "rclone/rclone:" + values()["image"]["rclone"]["tag"])
        self.assertIn("/shared/rclone", " ".join(init["args"]))


class VerifyTests(unittest.TestCase):
    def test_runs_after_every_backup_and_carries_its_label(self):
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-verify")
        self.assertEqual(job["spec"]["schedule"], "30 8 * * *")
        self.assertEqual(job["metadata"]["labels"]["homelab.io/backup-stream"], "verify")

    def test_every_repository_is_checked(self):
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        streams = json.loads(cms["backup-streams"]["streams.json"])
        self.assertEqual({s["name"] for s in streams},
                         {"nodes-nas", "nodes-nuc0", "nodes-streaming", "nfs",
                          "edge-rbp0", "edge-rbp1"})
        edge = next(s for s in streams if s["name"] == "edge-rbp0")
        self.assertTrue(edge["external"])
        self.assertEqual(edge["mustMatch"], ["dockers/etc-pihole/gravity.db",
                                             "dockers/config/wg-easy.db"])

    def test_the_verifier_asks_the_api_with_its_own_identity(self):
        # The only job in the chart with a token: it asks which servers exist and what etcd
        # snapshots K3s has published, which no restic repository can answer.
        job = next(c for c in crons() if c["metadata"]["name"] == "backup-verify")
        pod = job["spec"]["jobTemplate"]["spec"]["template"]["spec"]
        self.assertEqual(pod["serviceAccountName"], "backup-verify")
        self.assertTrue(pod["automountServiceAccountToken"])
        for cron in crons():
            if cron["metadata"]["name"] == "backup-verify":
                continue
            spec = cron["spec"]["jobTemplate"]["spec"]["template"]["spec"]
            self.assertFalse(spec.get("automountServiceAccountToken", True),
                             f"{cron['metadata']['name']} carries a token")

    def test_the_role_grants_only_the_two_reads_the_verifier_makes(self):
        docs = render()
        role = next(d for d in docs if d["kind"] == "ClusterRole")
        self.assertEqual(role["metadata"]["name"], "backup-verify")
        granted = sorted(
            (rule["apiGroups"][0], rule["resources"][0], tuple(rule["verbs"]))
            for rule in role["rules"]
        )
        self.assertEqual(granted, [
            ("", "nodes", ("get", "list")),
            ("k3s.cattle.io", "etcdsnapshotfiles", ("get", "list")),
        ])
        binding = next(d for d in docs if d["kind"] == "ClusterRoleBinding")
        self.assertEqual(binding["roleRef"]["name"], "backup-verify")
        self.assertEqual(binding["subjects"][0]["name"], "backup-verify")

    def test_the_verifier_cannot_initialise_a_repository(self):
        self.assertNotIn("restic init", scripts()["verify.py"])
        self.assertNotIn("forget", scripts()["verify.py"])

    def test_each_stream_carries_the_sqlite_rows_it_must_have_staged(self):
        # The verifier cannot read values.yaml: the streams file it mounts is its whole
        # input, so the rows travel in it. A `files` row stages nothing and must not appear.
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        streams = {s["name"]: s for s in json.loads(cms["backup-streams"]["streams.json"])}
        for node, cfg in values()["nodes"].items():
            expected = [{"namespace": r["namespace"], "claim": r["claim"]}
                        for r in cfg["claims"] if r.get("kind") == "sqlite"]
            self.assertEqual(streams[f"nodes-{node}"].get("staged", []), expected, node)
        self.assertEqual(streams["nfs"].get("staged", []), [])

    def test_the_verifier_looks_where_the_node_job_stages(self):
        staging = pod_of("backup-node-nuc0")["containers"][0]["args"]
        staging = staging[staging.index("--staging") + 1]
        source = (CHART / "files/verify.py").read_text()
        self.assertIn(f'STAGED_PREFIX = "{staging}/claims/"', source)

    def test_each_stream_says_whether_a_node_job_stages_claims_into_it(self):
        # The verifier reads the unused-exclusion report from a snapshot a node job wrote. The
        # nfs stream is a shell job with no prepare.py, so it must not be asked for one.
        cms = {d["metadata"]["name"]: d["data"] for d in render() if d["kind"] == "ConfigMap"}
        streams = {s["name"]: s for s in json.loads(cms["backup-streams"]["streams.json"])}
        for node in values()["nodes"]:
            self.assertIs(streams[f"nodes-{node}"]["claims"], True, node)
        self.assertIs(streams["nfs"]["claims"], False)

    def test_the_verifier_reads_the_report_the_prepare_step_writes(self):
        # Two files, one path: the verifier dumps it, the node job writes it. A rename on one
        # side would leave the morning check reading a file that never appears, silently.
        name = "exclude-unused.json"
        self.assertIn(f'EXCLUDE_REPORT = "{name}"',
                      (CHART / "files/prepare.py").read_text())
        self.assertIn(f'EXCLUDE_REPORT = f"{{STAGED_PREFIX}}{name}"',
                      (CHART / "files/verify.py").read_text())


if __name__ == "__main__":
    unittest.main()

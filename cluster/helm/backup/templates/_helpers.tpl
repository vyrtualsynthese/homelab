{{/*
The S3 URL of one restic repository.
Call: include "backup.repository" (dict "root" $ "name" "nodes-nas")
*/}}
{{- define "backup.repository" -}}
{{- $r := .root.Values.repository -}}
s3:https://{{ $r.endpoint }}/{{ $r.bucket }}/{{ .name }}
{{- end -}}

{{/*
The rclone URL of one stream's second copy. The remote `scw` is not in a config file: every
RCLONE_CONFIG_SCW_* variable is set on the job from values.mirror and the Secret, so the URL
holds only what rclone cannot take from the environment.
Call: include "backup.mirrorRepository" (dict "root" $ "name" "nodes-nas")
*/}}
{{- define "backup.mirrorRepository" -}}
{{- $m := .root.Values.mirror -}}
rclone:scw:{{ $m.bucket }}/{{ .name }}
{{- end -}}

{{/*
The mirror's rclone environment: the remote `scw` exists only in these variables, so no config
file carries a key. Both jobs that reach Scaleway include this, so they cannot drift.
Call: include "backup.rcloneEnv" (dict "root" $) | nindent 16
*/}}
{{- define "backup.rcloneEnv" -}}
{{- $m := .root.Values.mirror -}}
- {name: RCLONE_CONFIG_SCW_TYPE, value: s3}
- {name: RCLONE_CONFIG_SCW_PROVIDER, value: Scaleway}
- {name: RCLONE_CONFIG_SCW_REGION, value: {{ $m.region | quote }}}
- {name: RCLONE_CONFIG_SCW_ENDPOINT, value: "https://{{ $m.endpoint }}"}
# The Scaleway key may write objects and nothing else, so rclone must not try to confirm or
# create the bucket: it would call CreateBucket and be refused.
- {name: RCLONE_CONFIG_SCW_NO_CHECK_BUCKET, value: "true"}
- name: RCLONE_CONFIG_SCW_ACCESS_KEY_ID
  valueFrom:
    secretKeyRef:
      name: {{ $m.secretName }}
      key: SCW_ACCESS_KEY_ID
- name: RCLONE_CONFIG_SCW_SECRET_ACCESS_KEY
  valueFrom:
    secretKeyRef:
      name: {{ $m.secretName }}
      key: SCW_SECRET_ACCESS_KEY
{{- end -}}

{{/*
The init container that copies the rclone binary out of its pinned image into the shared
volume: the restic image carries no rclone, and restic must be the process that runs.
Call: include "backup.rcloneInit" (dict "root" $) | nindent 12
*/}}
{{- define "backup.rcloneInit" -}}
- name: rclone-binary
  image: {{ include "backup.image" (dict "root" .root "name" "rclone") }}
  command: ["/bin/sh", "-c"]
  args: ["cp /usr/local/bin/rclone /shared/rclone && chmod 0755 /shared/rclone"]
  securityContext:
    allowPrivilegeEscalation: false
    capabilities:
      drop: ["ALL"]
  volumeMounts:
    - {name: bin, mountPath: /shared}
{{- end -}}

{{/*
One image from values.image, as <repository>:<tag>.
Call: include "backup.image" (dict "root" $ "name" "restic")
*/}}
{{- define "backup.image" -}}
{{- $img := index .root.Values.image .name -}}
{{ $img.repository }}:{{ $img.tag }}
{{- end -}}

{{/*
The retention one repository is pruned with: the shared policy, with any key the stream
overrides on top. Returns JSON so the prune script can read it one key at a time.
Call: include "backup.retention" (dict "root" $ "stream" .)
*/}}
{{- define "backup.retention" -}}
{{- $shared := .root.Values.retention -}}
{{- $own := .stream.retention | default (dict) -}}
{{- $policy := dict
      "daily" ($own.keepDaily | default $shared.keepDaily)
      "weekly" ($own.keepWeekly | default $shared.keepWeekly)
      "monthly" ($own.keepMonthly | default $shared.keepMonthly)
      "yearly" ($own.keepYearly | default $shared.keepYearly | default 0) -}}
{{- $policy | toJson -}}
{{- end -}}

{{/*
The standard labels of a backup object.
Call: include "backup.labels" (dict "root" $ "stream" "nodes-nas")
*/}}
{{- define "backup.labels" -}}
app.kubernetes.io/name: backup
app.kubernetes.io/instance: {{ .root.Release.Name }}
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
homelab.io/backup-stream: {{ .stream }}
{{- end -}}

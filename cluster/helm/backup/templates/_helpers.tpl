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
app.kubernetes.io/managed-by: {{ .root.Release.Service }}
homelab.io/backup-stream: {{ .stream }}
{{- end -}}

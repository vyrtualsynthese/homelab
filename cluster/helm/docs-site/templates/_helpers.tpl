{{/*
Expand the name of the chart.
*/}}
{{- define "docs-site.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" }}
{{- end }}

{{/*
The fully qualified app name. The Application is released as `docs-site`, so
this resolves to `docs-site`; the truncation is the usual DNS-name guard.
*/}}
{{- define "docs-site.fullname" -}}
{{- if .Values.fullnameOverride }}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- $name := default .Chart.Name .Values.nameOverride }}
{{- if contains $name .Release.Name }}
{{- .Release.Name | trunc 63 | trimSuffix "-" }}
{{- else }}
{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" }}
{{- end }}
{{- end }}
{{- end }}

{{- define "docs-site.chart" -}}
{{- printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{- end }}

{{- define "docs-site.labels" -}}
helm.sh/chart: {{ include "docs-site.chart" . }}
{{ include "docs-site.selectorLabels" . }}
{{- if .Chart.AppVersion }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
{{- end }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end }}

{{- define "docs-site.selectorLabels" -}}
app.kubernetes.io/name: {{ include "docs-site.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end }}

{{/*
The path `/` opens on, relative to the served tree: one segment for a repository
that publishes one branch (`handbook`), two for one that publishes both
(`handbook/develop`). It is checked where it is rendered, because nginx pastes
it into a file path and a `return` target: a blank value would render a redirect
to `/` itself, and `..` would point outside the served tree.
*/}}
{{- define "docs-site.frontPage" -}}
{{- $value := .Values.frontPage | default "" | toString -}}
{{- $segments := splitList "/" $value -}}
{{- if or (gt (len $segments) 2) (eq $value "") -}}
{{- fail (printf "frontPage must be a served path of one or two segments, got %q" $value) -}}
{{- end -}}
{{- range $segments -}}
{{- if or (not (regexMatch "^[A-Za-z0-9._-]+$" .)) (has . (list "." "..")) -}}
{{- fail (printf "frontPage segment %q is not a safe path segment" .) -}}
{{- end -}}
{{- end -}}
{{- $value -}}
{{- end }}

# Paperless-ngx first start and migration

> **In one line.** The steps a person runs once to bring `paperless.kub.internal` up, close regular login behind authentik, configure the two Gmail IMAP archives and move the Google Drive documents into the archive.
>
> **Use it when** the document archive is first deployed or rebuilt · **Verified** 2026-12-23 · **Kind:** how-to
>
> **Sources** `cluster/helm/paperless-ngx/README.md`, `docs/secrets.md`, `cluster/helm/authentik/files/app-paperless.yaml`

## Before the first sync

1. Create the PostgreSQL role and database with `docs/runbooks/postgres-add-database.md` (`APP=paperless`, `APP_NS=paperless`, `APP_SECRET=paperless-db`, `APP_SECRET_KEY=PAPERLESS_DBPASS`).
2. Create the paperless namespace Secrets. Values are generated with `openssl rand -hex 24` and stored in Bitwarden.
   - `paperless/paperless-secret` key `PAPERLESS_SECRET_KEY`: Django secret key, `openssl rand -base64 50 | tr -d '\n'` (the app refuses to start without it).
   - `paperless/paperless-db` key `PAPERLESS_DBPASS`: same value as `databases/paperless-db` key `password`.
   - `paperless/paperless-admin` key `PAPERLESS_ADMIN_PASSWORD`: the `admin` account's first password.
   - `paperless/paperless-mcp` key `PAPERLESS_TOKEN`: filled after the first API token exists; a placeholder lets the pod start, the MCP endpoint only works with a real token.
   - `authentik/authentik-sso` key `PAPERLESS_CLIENT_SECRET`: `openssl rand -hex 32`.
3. Build `paperless/paperless-oidc` key `SOCIALACCOUNT_PROVIDERS` from that same client secret:

```json
{"openid_connect":{"APPS":[{"provider_id":"authentik","name":"authentik","client_id":"paperless","secret":"<PAPERLESS_CLIENT_SECRET>","settings":{"server_url":"https://authentik.kub.home.ashudev.com/application/o/paperless/.well-known/openid-configuration","uid_field":"preferred_username"}}]}}
```

4. Apply the `nfs` role for `nas` so `/mnt/storage/nfs/paperless` is exported with `fsid=13`. The new export needs its directory created and owned by `1100:1100` before the class's provisioner can write.
5. Restart authentik's worker after `authentik-sso` changes, so the blueprint re-applies and resolves `!Env PAPERLESS_CLIENT_SECRET`.

## First sign-in

Sync the Applications (`nfs-paperless`, then `network-policy-paperless` and `paperless-ngx`). Open `https://paperless.kub.internal`; the login page redirects to authentik, where only `vyrtualsynthese` is admitted. After signing in, create an API token for `admin` under Settings → API tokens and put it into `paperless/paperless-mcp` key `PAPERLESS_TOKEN`; restart the paperless pod (or wait for the secret's next rollout). Then create one token per MCP user and give each client its own `Authorization: Bearer <token>` to `https://paperless-mcp.kub.internal/mcp`.

## OCR languages

The archive OCRs French, English and Japanese (`fra+eng+jpn`). The image ships the `tessdata_fast` models for German, English, French, Italian and Spanish only, and the image's own installer (`PAPERLESS_OCR_LANGUAGES`) runs `apt-get` as root — the pod runs as uid 1100, so it cannot install anything. Instead the `ocr-langs` init container copies the image's tessdata into an emptyDir and downloads `jpn.traineddata` from the pinned `tessdata_fast` 4.1.0 tag, checking its SHA-256; the paperless container mounts that directory over `/usr/share/tesseract-ocr/5/tessdata`. To add a language, add its file, URL and checksum to `paperless.ocrLanguages.files` in `cluster/helm/paperless-ngx/values.yaml`, then name it in `PAPERLESS_OCR_LANGUAGE`. Vertical Japanese (`jpn_vert.traineddata`) is not installed; add it the same way and include `jpn_vert` in the language list if needed.

## Filing scheme

The archive files every document under one of nine storage paths — `Fiscal`, `Banque`, `Paie`, `Santé`, `Assurance`, `Logement`, `Entreprise`, `Formation` and `Divers` — assigned by the document type. The storage paths and their nine assignment workflows live in Paperless's database (created through the REST API, not in git); the chart sets `PAPERLESS_FILENAME_FORMAT` to `{created_year}/{created_year}-{created_month}-{created_day} {document_type} - {correspondent} - {title}`, so a file lands as `Fiscal/2024/2024-03-12 Avis d'impôt - DGFiP - Avis 2024.pdf`. `PAPERLESS_FILENAME_FORMAT_REMOVE_NONE` drops empty fields. Changing the format or a storage path only affects future documents; reprocess the existing ones through Settings → Tasks or `POST /api/documents/reprocess/` with `{"all": true}` to move the files already stored.

## Email archiving

Two Gmail accounts are archived by IMAP from Paperless's Mail settings: add each account with its Gmail address, IMAP host `imap.gmail.com`, port `993`, SSL, and an app password (both accounts keep two-step verification). Gmail requires an app password; the account's normal password is refused. Processing is per-mailbox and each message link lands in the archive; mail stays in Gmail unless the account's own retention says otherwise.

## Moving the Google Drive documents

1. Freeze the Drive: stop adding new files there and record the folder tree and file count as the baseline.
2. Download the Drive contents (takeout or `rclone`), keeping the folder structure.
3. Copy PDFs, DOCX, PPT and XLS into the consume folder on the NAS export (`/mnt/storage/nfs/paperless/consume`, or through the `paperless-consume` claim). Paperless ingests, OCRs and tags them; a PDF copied in is searchable by its text afterwards.
4. Check the count and spot-check content search; then set the Drive folder read-only and remove the old sync if one remains.

## Backup and restore check

The `nfs` stream carries tag `paperless` and the `postgres` dump carries the database. After the first night, replace the comment in `cluster/helm/backup/values.yaml` with the measured size of the `paperless` tag. A restore check reads one document back from `nodes-nas` or the `nfs` stream per `docs/runbooks/restore.md`.

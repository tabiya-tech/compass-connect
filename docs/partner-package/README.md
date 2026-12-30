# Partner package (proof of concept)

The content of a deployment (logos, documents, conversation files) in a folder outside this repository. The application
reads the same folder on every deployment target. Only the way the folder gets into the containers differs.

This is the proof of concept of the CORE-962 spike. It covers one logo, one Markdown document and one region context.

## Layout

```text
partner/
  public/                                       served to browsers under /partner/
    branding/logo.svg
    legal/privacy-policy.md, legal/terms-of-use.md
  private/                                      read by the backend only
    conversation/region_contexts/<id>.yaml
```

Never put prompts, quiz answers or anything else that users must not see in `public/`. [`example/`](example) is a
complete package with invented content.

## Settings

| Variable | Value |
| --- | --- |
| `COMPASS_PARTNER_DIR` | backend: the folder of the package in the container. The start-up fails when it is set and missing |
| `FRONTEND_LOGO_URL` | `/partner/branding/logo.svg` |
| `FRONTEND_SKILLS_REPORT_OUTPUT_CONFIG` | a logo with the `url` `/partner/branding/logo.svg` |
| `BACKEND_CONVERSATION_FLOW_REGION_CONTEXT_ID` | the `id` of the region context. It must differ from the bundled ones |

The legal pages use the package's documents when it has them.

## Docker Compose

```bash
PARTNER_DIR=/srv/compass/partner docker compose -f docker-compose.yml -f docker-compose.partner.yml up -d
```

To change content, edit the files and restart the services that read them:

```bash
PARTNER_DIR=/srv/compass/partner docker compose -f docker-compose.yml -f docker-compose.partner.yml restart backend frontend
```

## Google Cloud

- **Frontend:** set `PARTNER_DIR` in the environment of the deployment to the path of the package. `prepare_frontend.py`
  adds its public files to the ones that are uploaded to the bucket.
- **Backend:** mount the package read-only at `/partner` in the Cloud Run service and set
  `COMPASS_PARTNER_DIR=/partner`. The Pulumi code does not do this yet. In the service's YAML it is:

```yaml
spec:
  template:
    spec:
      containers:
        - env:
            - name: COMPASS_PARTNER_DIR
              value: /partner
          volumeMounts:
            - name: partner
              mountPath: /partner
      volumes:
        - name: partner
          csi:
            driver: gcsfuse.run.googleapis.com
            readOnly: true
            volumeAttributes:
              bucketName: <bucket>
              # one folder per version of the package, so that a running revision never sees a half-finished update
              mountOptions: "only-dir=<version of the package>"
```

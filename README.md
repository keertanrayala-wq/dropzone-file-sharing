# Dropzone

Dropzone is a temporary file handoff app. Senders create an account, upload a file in resumable 5 MiB parts, and share an eight-character code. Recipients can download with the code without an account. Senders can inspect transfer history and revoke access.

## Public deployment with free tiers

The Streamlit Community Cloud app is the interface. A Cloudflare Worker provides the API, D1 stores accounts and transfer metadata, and R2 stores file bytes. No local disk is used by the public service.

### 1. Set up Cloudflare

Create a Cloudflare account, then install Node.js and run these commands from the repository root:

```sh
npx wrangler login
npx wrangler r2 bucket create dropzone-files
npx wrangler d1 create dropzone
```

Copy the D1 database ID printed by Wrangler into `database_id` in `worker/wrangler.toml`. Then create the tables and deploy the API:

```sh
npx wrangler d1 execute dropzone --remote --file=worker/schema.sql --config=worker/wrangler.toml
npx wrangler deploy --config worker/wrangler.toml
```

Wrangler prints the Worker URL, such as `https://dropzone-api.<your-account>.workers.dev`.

### 2. Publish Streamlit

At [Streamlit Community Cloud](https://share.streamlit.io), create an app from this public repository, branch `main`, with `streamlit_app.py` as the entry point. In the app's settings, add:

```toml
API_BASE_URL = "https://dropzone-api.<your-account>.workers.dev"
```

Use the resulting `*.streamlit.app` link to share the app.

### Free-tier capacity

Cloudflare currently lists 10 GB-month of R2 storage, 1 million Class A operations, and 10 million Class B operations per month at no charge. Workers Free lists 100,000 requests per day. A file may be up to 500 MiB; storage capacity is shared across all active files. These are provider quotas, not guarantees: traffic or storage beyond a free allocation can require a paid plan or be throttled. Review [R2 pricing](https://developers.cloudflare.com/r2/pricing/) and [Workers pricing](https://developers.cloudflare.com/workers/platform/pricing/) before deployment.

Activating R2 in the dashboard may ask for a payment method even though its listed base tier is $0/month. The activation page separately offers an opt-in to charges for usage beyond the free limits. Do not accept that option unless you want to authorize overage billing. If you do not want to enter a payment method, stop at R2 activation; the file service cannot be deployed until R2 is active.

Share bytes are removed on revocation and within an hour after expiry by the Worker cron. Incomplete uploads are aborted and removed after 48 hours. Transfer history metadata remains in D1 after file bytes expire. The Streamlit interface can hibernate after inactivity; waking the interface does not affect files stored in R2.

## Local development

The original Python standard-library API can be run locally for development:

```sh
python3 server.py
```

Open [http://localhost:8000](http://localhost:8000). For the Streamlit interface, run `streamlit run streamlit_app.py` and set `API_BASE_URL` to the local API address in `.streamlit/secrets.toml` or the shell environment. The Python server stores its database and files under `work/data` by default; set `DROPZONE_DATA` to move them.

## Transfer and access design

- The browser sends 5 MiB chunks directly to the Worker, with up to three concurrent requests. R2 multipart upload state and per-part ETags are persisted in D1, so retrying an identical part is safe and a page reload can resume missing parts after the sender signs in and reselects the same file.
- The Worker enforces a 500 MiB maximum, checks exact part lengths, and stores each uploaded part in R2 multipart storage. R2 verifies the uploaded part ETags when it assembles the object. To avoid buffering a 500 MiB file in browser memory, the Streamlit uploader hashes one part at a time and submits a SHA-256 manifest of the ordered part digests; the Worker checks that manifest against the digests it calculated while receiving parts. The original Python API also accepts this manifest and still checks its assembled whole-file SHA-256.
- Passwords use salted PBKDF2-SHA-256. Random bearer session tokens are stored in D1. Authenticated upload, history, resume, and revoke endpoints check ownership. Sharing codes are bearer secrets; anyone with a valid code can download until expiry or revocation.
- Codes expire after 24 hours, 7 days, or 30 days. Lookup and download check revocation and expiry on every request. Range requests are supported for interrupted downloads.
- The Worker is stateless. D1 is the source of upload and share metadata; R2 is the source of file bytes. Multiple Worker instances can handle concurrent requests without local coordination.

## Edge cases and limits

- A disconnected upload keeps already accepted parts. Selecting the same file again resumes missing parts. Selecting another file with the same name and size can resume the wrong transfer; completion may then combine chunks from different files. The current UI matches pending uploads by name and size, so users should reselect the original file.
- Repeated part requests with the same bytes return success without another R2 write. A part retry with different bytes replaces that multipart part. Completion rejects missing parts or a total byte count mismatch.
- Completion retries are idempotent after a share row is created. If R2 completes but D1 fails before the share row is written, that upload can be left in an inconsistent state; operators can inspect and remove it. Incomplete R2 multipart uploads also have Cloudflare's automatic expiry.
- Revoked and expired codes use the same not-found response as unknown codes. A download already streaming when a sender revokes can finish; later requests fail.
- The hourly cleanup job processes up to 500 expired shares and 100 abandoned uploads per run. Larger bursts take multiple runs to clear. D1 transfer-history metadata is retained; operators should plan account and history retention if the app grows.
- Public endpoints currently have no custom per-account or per-IP rate limits. Cloudflare quotas and platform protections apply. Add stronger abuse controls and monitoring before relying on the app for sensitive or high-volume transfers.

## API outline

`POST /api/register`, `POST /api/login`, `POST /api/logout`; authenticated `POST /api/uploads`, `PUT /api/uploads/{id}/parts/{index}`, `POST /api/uploads/{id}/complete`, `GET /api/uploads`, `DELETE /api/uploads/{id}`, `GET /api/shares`, and `DELETE /api/shares/{id}`. Public recipient routes are `GET /api/share/{code}` and `GET /api/download/{code}`. Authenticated routes use `Authorization: Bearer <token>`.

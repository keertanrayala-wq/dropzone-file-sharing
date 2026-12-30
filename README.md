# Dropzone

Temporary file sharing with resumable uploads and expiring access codes. Senders create an account, upload a file, and share its code. Recipients can download with the code without an account. Senders can view their transfers and revoke access.

## Features

- Resumable uploads in 5 MiB parts
- Files up to 500 MiB
- Share codes that expire after 24 hours, 7 days, or 30 days
- Transfer history and revocation for senders

## Run locally

Run the Python API:

```sh
python3 server.py
```

Open [http://localhost:8000](http://localhost:8000). To run the Streamlit interface instead, install the packages in `requirements.txt`, then run:

```sh
streamlit run streamlit_app.py
```

Set `API_BASE_URL` to the API address in `.streamlit/secrets.toml` or your shell environment. The Python API stores files and its database under `work/data` by default; set `DROPZONE_DATA` to change that location.

## Deploy

The public setup uses Streamlit Community Cloud for the interface and a Cloudflare Worker, D1, and R2 for the API and storage.

1. Create a Cloudflare R2 bucket and D1 database:

   ```sh
   npx wrangler login
   npx wrangler r2 bucket create dropzone-files
   npx wrangler d1 create dropzone
   ```

2. Put the D1 database ID in `worker/wrangler.toml`, then initialize the database and deploy the Worker:

   ```sh
   npx wrangler d1 execute dropzone --remote --file=worker/schema.sql --config=worker/wrangler.toml
   npx wrangler deploy --config=worker/wrangler.toml
   ```

3. Create a Streamlit Community Cloud app from this repository using `streamlit_app.py` as the entry point. Set `API_BASE_URL` in the app secrets to the deployed Worker URL.

**Billing note:** Cloudflare may request a payment method to activate R2. Its activation page also offers optional overage billing; leave that off unless you intend to allow charges beyond the free limits.

## Important behavior

- Share codes work like passwords: anyone with a code can download the file until it expires or is revoked.
- To resume an interrupted upload, select the same original file again. Pending uploads are matched by filename and size.
- Revoked and expired file data is cleaned up automatically. Transfer history remains in the database after file data expires.
- The public API has no custom per-account or per-IP rate limits. Avoid using this deployment for sensitive or high-volume transfers without adding abuse controls.

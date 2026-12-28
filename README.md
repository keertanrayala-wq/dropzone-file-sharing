# Dropzone

Dropzone is a small, self-hosted file handoff app. Senders create an account, upload a file, then share an eight-character code. Recipients can use that code from another device without an account. Senders can review download counts, revoke access, and choose a 24-hour, 7-day, or 30-day expiry.

## Run locally

Requirements: Python 3.10 or newer. The server uses only the Python standard library.

```sh
python3 server.py
```

Open [http://localhost:8000](http://localhost:8000), create an account, and upload a file. Set `PORT` to change the listening port. Set `DROPZONE_DATA` to move the SQLite database and uploaded file data out of the project directory. For example:

```sh
PORT=8080 DROPZONE_DATA=/var/lib/dropzone python3 server.py
```

The server creates the data directory if needed. Back up that directory to preserve accounts, active transfers, and shared files. Run behind a TLS terminating reverse proxy for any deployment beyond local development; TLS protects credentials and file contents in transit. Keep the data directory private and include it in your storage and backup capacity planning.

## Public hosting with Docker

The included `Dockerfile` builds a container that listens on port `10000` and stores account and file data in `/var/data/dropzone`. On a hosting provider, mount a **persistent volume** at `/var/data` and allow inbound HTTPS traffic to the app. Set `PORT` to the port required by the provider and keep `DROPZONE_DATA` on that persistent mount. Do not deploy with an ephemeral-only filesystem: restarts or redeploys would erase active transfers, accounts, and shared files. This single-process app expects one writable instance so its SQLite database and local lock stay coherent.

For local Docker use:

```sh
docker build -t dropzone .
docker run --rm -p 8000:10000 -v dropzone-data:/var/data dropzone
```

Then open [http://localhost:8000](http://localhost:8000). Public hosting needs a provider account and persistent storage; review its current plan and bandwidth costs before creating a service.

## Design

- **Transfer protocol:** Files are split into 5 MiB parts. Three browser workers upload parts concurrently. Each part is written to a temporary file, flushed, atomically renamed, and recorded in SQLite with its byte count and SHA-256 digest. Repeating a request for an identical part returns success without writing it again. Failed requests retry with exponential backoff. The browser checks its connection state and retains successfully uploaded parts on the server, so selecting the same file again resumes missing parts after a reload or network interruption.
- **Completion and integrity:** Completion is idempotent for an already completed upload. The server requires the full indexed part set, rehashes every stored part, assembles the file in order, checks the final byte count, and compares the browser's whole-file SHA-256. Only then does the completed file become downloadable. Files up to 500 MiB are accepted.
- **Authentication and access:** Sender passwords are salted and derived with scrypt. Authentication uses random bearer tokens stored in SQLite; the browser keeps its token in local storage. Upload, history, resume, and revoke endpoints check ownership. Recipients need only the code. Codes have 8 characters from an alphabet that omits easily confused characters. Download and lookup requests recheck expiry and revocation on the server.
- **Storage and concurrency:** SQLite runs in WAL mode with a busy timeout; the threaded server accepts concurrent requests. Part writes and finalization use a process-local lock to serialize same-process updates to a transfer. Files are stored by generated IDs, never by user-provided paths. The default storage is local disk, so this single-node design is best for small deployments. Multi-instance production deployment needs shared object storage (for example S3 multipart upload), shared session/database infrastructure, and cross-instance coordination.
- **Expiry:** Expiry is enforced at lookup and download time. The current implementation does not automatically remove expired files or accounts. Operators should configure a retention cleanup job before using it as a public service.

## Edge cases and limits

- A dropped connection leaves completed parts available. Re-uploading an identical part is safe; a part with a different digest replaces its previous version. A partial part is rejected by its expected length.
- If the browser reloads, choose the original file with the same name and size to resume its pending transfer. The app cannot prove that a newly selected same-name, same-size file has identical contents until final SHA-256 verification; a mismatch blocks completion.
- A completed upload request can be repeated without creating another share code. Two different uploads can be processed simultaneously. Duplicate part requests are serialized and idempotent.
- A revoked or expired code returns the same not-found response as an unknown code. Revocation blocks new download requests; a download already in progress may finish.
- If a process crashes between the atomic file move and SQLite commit, an unreferenced file may remain. Periodic orphan cleanup is an operational follow-up. The local filesystem and database must be on persistent storage.
- The standard-library HTTP server is suitable for development and constrained self-hosting, not a hardened internet-facing production service. Add TLS, request throttling, monitoring, abuse controls, rate limits, session expiry, and a production WSGI/ASGI server before exposing it publicly. A recipient code is a bearer secret: anyone who obtains it can download the file until expiry or revocation.
- Downloads use normal browser HTTP delivery. If a recipient's network drops mid-download, their browser may be able to resume with an HTTP range request, but this server does not yet implement byte-range downloads.

## API outline

`POST /api/register`, `POST /api/login`, `POST /api/logout`; authenticated `POST /api/uploads`, `PUT /api/uploads/{id}/parts/{index}`, `POST /api/uploads/{id}/complete`, `GET /api/uploads`, `DELETE /api/uploads/{id}`, `GET /api/shares`, and `DELETE /api/shares/{id}`. Public recipient routes are `GET /api/share/{code}` and `GET /api/download/{code}`. Authenticated routes use `Authorization: Bearer <token>`.

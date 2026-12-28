const CHUNK = 5 * 1024 * 1024;
const MAX_FILE = 500 * 1024 * 1024;
const CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789";

const headers = (env, extra = {}) => ({
  "Access-Control-Allow-Origin": env.CORS_ORIGIN || "*",
  "Access-Control-Allow-Methods": "GET, POST, PUT, DELETE, OPTIONS",
  "Access-Control-Allow-Headers": "Authorization, Content-Type, X-Part-SHA256",
  "Access-Control-Expose-Headers": "Content-Disposition, Content-Length, Content-Range, Accept-Ranges",
  "Access-Control-Max-Age": "600",
  "X-Content-Type-Options": "nosniff",
  "Cache-Control": "no-store",
  ...extra,
});

function json(env, status, data, extra = {}) {
  return new Response(JSON.stringify(data), { status, headers: headers(env, { "Content-Type": "application/json; charset=utf-8", ...extra }) });
}

function fail(env, status, message) { return json(env, status, { error: message }); }
function now() { return Math.floor(Date.now() / 1000); }
function id() { return crypto.randomUUID().replaceAll("-", ""); }
function randomToken(bytes = 32) {
  const data = crypto.getRandomValues(new Uint8Array(bytes));
  return btoa(String.fromCharCode(...data)).replaceAll("+", "-").replaceAll("/", "_").replaceAll("=", "");
}
function randomHex(bytes = 16) { return hex(crypto.getRandomValues(new Uint8Array(bytes))); }
function hex(bytes) { return [...new Uint8Array(bytes)].map(x => x.toString(16).padStart(2, "0")).join(""); }
async function digest(data) { return hex(await crypto.subtle.digest("SHA-256", data)); }
async function passwordHash(password, saltHex) {
  const salt = Uint8Array.from(saltHex.match(/../g) || [], x => parseInt(x, 16));
  const key = await crypto.subtle.importKey("raw", new TextEncoder().encode(password), "PBKDF2", false, ["deriveBits"]);
  return hex(await crypto.subtle.deriveBits({ name: "PBKDF2", hash: "SHA-256", salt, iterations: 120000 }, key, 256));
}
function equal(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) return false;
  let diff = 0;
  for (let i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}
function safeName(value) { return String(value || "").replace(/[\\/\r\n\0]/g, "_").trim().slice(0, 255); }
function code() {
  const random = crypto.getRandomValues(new Uint8Array(8));
  return [...random].map(x => CODE_ALPHABET[x % CODE_ALPHABET.length]).join("");
}
async function bodyJson(request) {
  try { return await request.json(); } catch { throw new Error("Invalid JSON request."); }
}
function codeNotFound(env) { return fail(env, 404, "This code is invalid or has expired."); }

async function currentUser(request, env) {
  const auth = request.headers.get("Authorization") || "";
  const token = auth.startsWith("Bearer ") ? auth.slice(7) : "";
  if (!token) return null;
  return env.DB.prepare("SELECT users.id,users.email FROM sessions JOIN users ON users.id=sessions.user_id WHERE sessions.token=?")
    .bind(token).first();
}

function mimeFrom(name) {
  const types = { pdf: "application/pdf", txt: "text/plain", csv: "text/csv", json: "application/json", png: "image/png", jpg: "image/jpeg", jpeg: "image/jpeg", gif: "image/gif", webp: "image/webp", zip: "application/zip", mp3: "audio/mpeg", mp4: "video/mp4" };
  const ext = name.toLowerCase().split(".").pop();
  return types[ext] || "application/octet-stream";
}

async function registerOrLogin(request, env, register) {
  const data = await bodyJson(request);
  const email = String(data.email || "").trim().toLowerCase();
  const password = String(data.password || "");
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) return fail(env, 400, "Enter a valid email address.");
  if (register && password.length < 8) return fail(env, 400, "Use a password with at least 8 characters.");
  let user = await env.DB.prepare("SELECT id,email,salt,password_hash FROM users WHERE email=?").bind(email).first();
  if (register) {
    if (user) return fail(env, 409, "An account with this email already exists.");
    const salt = randomHex(16);
    const userId = id();
    const derived = await passwordHash(password, salt);
    await env.DB.prepare("INSERT INTO users(id,email,salt,password_hash,created) VALUES(?,?,?,?,?)").bind(userId, email, salt, derived, now()).run();
    user = { id: userId, email };
  } else {
    if (!user || !equal(user.password_hash, await passwordHash(password, user.salt))) return fail(env, 401, "Email or password is incorrect.");
  }
  const token = randomToken();
  await env.DB.prepare("INSERT INTO sessions(token,user_id,created) VALUES(?,?,?)").bind(token, user.id, now()).run();
  return json(env, 200, { token, user: { id: user.id, email: user.email } });
}

async function handle(request, env) {
  const url = new URL(request.url);
  const path = url.pathname;
  const method = request.method;
  if (method === "OPTIONS") return new Response(null, { status: 204, headers: headers(env, { "Content-Length": "0" }) });
  if (method === "GET" && path === "/api/me") return json(env, 200, { user: await currentUser(request, env) });
  if (method === "POST" && path === "/api/register") return registerOrLogin(request, env, true);
  if (method === "POST" && path === "/api/login") return registerOrLogin(request, env, false);
  if (method === "POST" && path === "/api/logout") {
    const token = (request.headers.get("Authorization") || "").replace(/^Bearer /, "");
    if (token) await env.DB.prepare("DELETE FROM sessions WHERE token=?").bind(token).run();
    return json(env, 200, { ok: true });
  }

  const user = await currentUser(request, env);
  if (["/api/uploads", "/api/shares"].includes(path) || path.startsWith("/api/uploads/") || path.startsWith("/api/shares/")) {
    if (!user) return fail(env, 401, "Sign in to continue.");
  }

  if (method === "GET" && path === "/api/uploads") {
    const rows = await env.DB.prepare("SELECT id,name,size,expected_chunks,created FROM uploads WHERE user_id=? ORDER BY created DESC").bind(user.id).all();
    const uploads = [];
    for (const row of rows.results) {
      const chunks = await env.DB.prepare("SELECT idx FROM chunks WHERE upload_id=? ORDER BY idx").bind(row.id).all();
      uploads.push({ ...row, completed: chunks.results.map(x => x.idx) });
    }
    return json(env, 200, { uploads });
  }
  if (method === "GET" && path === "/api/shares") {
    const rows = await env.DB.prepare("SELECT id,name,size,mime,sha256,code,created,expires,revoked,downloads FROM shares WHERE user_id=? ORDER BY created DESC").bind(user.id).all();
    return json(env, 200, { shares: rows.results });
  }
  if (method === "POST" && path === "/api/uploads") {
    const data = await bodyJson(request);
    const name = safeName(data.name);
    const size = Number(data.size);
    if (!name || !Number.isSafeInteger(size) || size < 1 || size > MAX_FILE) return fail(env, 400, "Choose a file between 1 byte and 500 MB.");
    const uploadId = id();
    const expectedChunks = Math.ceil(size / CHUNK);
    const multipart = await env.FILES.createMultipartUpload(uploadId, { httpMetadata: { contentType: mimeFrom(name) } });
    await env.DB.prepare("INSERT INTO uploads(id,user_id,name,size,mime,chunk_size,expected_chunks,r2_upload_id,created) VALUES(?,?,?,?,?,?,?,?,?)")
      .bind(uploadId, user.id, name, size, mimeFrom(name), CHUNK, expectedChunks, multipart.uploadId, now()).run();
    return json(env, 201, { id: uploadId, chunkSize: CHUNK, expectedChunks });
  }

  const partMatch = path.match(/^\/api\/uploads\/([a-f0-9]{32})\/parts\/(\d+)$/);
  if (method === "PUT" && partMatch) {
    const [, uploadId, indexText] = partMatch;
    const idx = Number(indexText);
    const upload = await env.DB.prepare("SELECT * FROM uploads WHERE id=? AND user_id=?").bind(uploadId, user.id).first();
    if (!upload) return fail(env, 404, "Upload not found.");
    if (!Number.isSafeInteger(idx) || idx < 0 || idx >= upload.expected_chunks) return fail(env, 400, "Invalid part number.");
    const expected = Math.min(upload.chunk_size, upload.size - idx * upload.chunk_size);
    const data = await request.arrayBuffer();
    if (data.byteLength !== expected) return fail(env, 400, "Part size does not match expected size.");
    const checksum = await digest(data);
    const previous = await env.DB.prepare("SELECT size,sha256 FROM chunks WHERE upload_id=? AND idx=?").bind(uploadId, idx).first();
    if (previous && previous.size === data.byteLength && previous.sha256 === checksum) return json(env, 200, { idx, sha256: checksum, alreadyStored: true });
    const multipart = env.FILES.resumeMultipartUpload(uploadId, upload.r2_upload_id);
    const part = await multipart.uploadPart(idx + 1, data);
    await env.DB.prepare("INSERT INTO chunks(upload_id,idx,size,sha256,etag) VALUES(?,?,?,?,?) ON CONFLICT(upload_id,idx) DO UPDATE SET size=excluded.size,sha256=excluded.sha256,etag=excluded.etag")
      .bind(uploadId, idx, data.byteLength, checksum, part.etag).run();
    return json(env, 200, { idx, sha256: checksum });
  }

  const completeMatch = path.match(/^\/api\/uploads\/([a-f0-9]{32})\/complete$/);
  if (method === "POST" && completeMatch) {
    const uploadId = completeMatch[1];
    const data = await bodyJson(request);
    const completed = await env.DB.prepare("SELECT id,code,expires,sha256 FROM shares WHERE id=? AND user_id=?").bind(uploadId, user.id).first();
    if (completed) return json(env, 200, { id: uploadId, code: completed.code, expires: completed.expires, sha256: completed.sha256 });
    const upload = await env.DB.prepare("SELECT * FROM uploads WHERE id=? AND user_id=?").bind(uploadId, user.id).first();
    if (!upload) return fail(env, 404, "Upload not found.");
    const result = await env.DB.prepare("SELECT idx,size,sha256,etag FROM chunks WHERE upload_id=? ORDER BY idx").bind(uploadId).all();
    const parts = result.results;
    if (parts.length !== upload.expected_chunks || parts.some((part, i) => part.idx !== i)) return fail(env, 409, "Some parts are missing. Resume the upload and try again.");
    if (parts.reduce((sum, p) => sum + p.size, 0) !== upload.size) return fail(env, 409, "File size verification failed.");
    let shareCode;
    for (let attempt = 0; attempt < 5; attempt++) {
      shareCode = code();
      if (!(await env.DB.prepare("SELECT id FROM shares WHERE code=?").bind(shareCode).first())) break;
    }
    const sha = String(data.sha256 || "");
    if (!/^[a-f0-9]{64}$/i.test(sha)) return fail(env, 400, "File integrity information is missing.");
    const manifest = await digest(new TextEncoder().encode(parts.map(p => p.sha256).join("")));
    if (!equal(sha.toLowerCase(), manifest)) return fail(env, 409, "File integrity check failed. Please select the original file and retry.");
    const multipart = env.FILES.resumeMultipartUpload(uploadId, upload.r2_upload_id);
    try { await multipart.complete(parts.map(p => ({ partNumber: p.idx + 1, etag: p.etag }))); }
    catch { return fail(env, 409, "A stored part could not be finalized. Please retry the upload."); }
    const created = now();
    const ttl = Math.max(3600, Math.min(30 * 86400, Number(data.ttl) || 7 * 86400));
    await env.DB.prepare("INSERT INTO shares(id,user_id,name,size,mime,sha256,code,created,expires,revoked,downloads,bytes_deleted) VALUES(?,?,?,?,?,?,?,?,?,0,0,0)")
      .bind(uploadId, user.id, upload.name, upload.size, upload.mime, sha.toLowerCase(), shareCode, created, created + ttl).run();
    await env.DB.prepare("DELETE FROM uploads WHERE id=?").bind(uploadId).run();
    return json(env, 201, { id: uploadId, code: shareCode, sha256: sha.toLowerCase(), expires: created + ttl });
  }

  if (method === "GET" && path.startsWith("/api/share/")) {
    const shareCode = path.split("/").pop().toUpperCase();
    const share = await env.DB.prepare("SELECT name,size,mime,expires,revoked FROM shares WHERE code=?").bind(shareCode).first();
    if (!share || share.revoked || share.expires <= now() || share.bytes_deleted) return codeNotFound(env);
    return json(env, 200, { name: share.name, size: share.size, mime: share.mime, expires: share.expires });
  }
  if (method === "GET" && path.startsWith("/api/download/")) {
    const shareCode = path.split("/").pop().toUpperCase();
    const share = await env.DB.prepare("SELECT * FROM shares WHERE code=?").bind(shareCode).first();
    if (!share || share.revoked || share.expires <= now() || share.bytes_deleted) return codeNotFound(env);
    const rangeHeader = request.headers.get("Range");
    let object;
    let status = 200;
    const extra = { "Content-Type": share.mime || "application/octet-stream", "Accept-Ranges": "bytes", "Content-Disposition": `attachment; filename*=UTF-8''${encodeURIComponent(share.name)}` };
    if (rangeHeader) {
      const match = rangeHeader.match(/^bytes=(\d*)-(\d*)$/);
      if (!match) return new Response(null, { status: 416, headers: headers(env, { "Content-Range": `bytes */${share.size}` }) });
      let start = match[1] ? Number(match[1]) : 0;
      let end = match[2] ? Number(match[2]) : share.size - 1;
      if (!match[1] && match[2]) { start = Math.max(0, share.size - Number(match[2])); end = share.size - 1; }
      if (start >= share.size || end < start) return new Response(null, { status: 416, headers: headers(env, { "Content-Range": `bytes */${share.size}` }) });
      end = Math.min(end, share.size - 1);
      object = await env.FILES.get(share.id, { range: { offset: start, length: end - start + 1 } });
      status = 206;
      extra["Content-Range"] = `bytes ${start}-${end}/${share.size}`;
      extra["Content-Length"] = String(end - start + 1);
    } else {
      object = await env.FILES.get(share.id);
      extra["Content-Length"] = String(share.size);
    }
    if (!object) return fail(env, 410, "The file is no longer available.");
    await env.DB.prepare("UPDATE shares SET downloads=downloads+1 WHERE id=?").bind(share.id).run();
    return new Response(object.body, { status, headers: headers(env, extra) });
  }

  if (method === "DELETE" && path.startsWith("/api/shares/")) {
    const shareId = path.split("/").pop();
    const share = await env.DB.prepare("SELECT id FROM shares WHERE id=? AND user_id=?").bind(shareId, user.id).first();
    if (!share) return json(env, 404, { ok: false });
    await env.DB.prepare("UPDATE shares SET revoked=1,bytes_deleted=1 WHERE id=?").bind(shareId).run();
    await env.FILES.delete(shareId);
    return json(env, 200, { ok: true });
  }
  if (method === "DELETE" && path.startsWith("/api/uploads/")) {
    const uploadId = path.split("/").pop();
    const upload = await env.DB.prepare("SELECT * FROM uploads WHERE id=? AND user_id=?").bind(uploadId, user.id).first();
    if (!upload) return json(env, 404, { ok: false });
    try { await env.FILES.resumeMultipartUpload(uploadId, upload.r2_upload_id).abort(); } catch { /* R2 may have auto-aborted an old upload. */ }
    await env.DB.prepare("DELETE FROM uploads WHERE id=?").bind(uploadId).run();
    return json(env, 200, { ok: true });
  }
  return fail(env, 404, "Not found.");
}

export default {
  async fetch(request, env) {
    try { return await handle(request, env); }
    catch (error) {
      console.error("Dropzone request failed", error);
      return fail(env, 500, "The file service could not complete this request. Please retry.");
    }
  },
  async scheduled(_event, env, ctx) {
    ctx.waitUntil((async () => {
      const expired = await env.DB.prepare("SELECT id FROM shares WHERE expires<=? AND bytes_deleted=0 LIMIT 500").bind(now()).all();
      for (const row of expired.results) {
        await env.FILES.delete(row.id);
        await env.DB.prepare("UPDATE shares SET bytes_deleted=1 WHERE id=?").bind(row.id).run();
      }
      const abandoned = await env.DB.prepare("SELECT id,r2_upload_id FROM uploads WHERE created<? LIMIT 100").bind(now() - 48 * 3600).all();
      for (const row of abandoned.results) {
        try { await env.FILES.resumeMultipartUpload(row.id, row.r2_upload_id).abort(); } catch { /* Already expired by R2. */ }
        await env.DB.prepare("DELETE FROM uploads WHERE id=?").bind(row.id).run();
      }
    })());
  },
};

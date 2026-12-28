#!/usr/bin/env python3
"""Temporary file sharing service. Python standard library only."""
import hashlib
import hmac
import json
import mimetypes
import os
import re
import secrets
import sqlite3
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent
DATA = Path(os.environ.get("DROPZONE_DATA", ROOT / "work" / "data"))
PARTS = DATA / "parts"
FILES = DATA / "files"
DB = DATA / "dropzone.sqlite3"
PORT = int(os.environ.get("PORT", "8000"))
CHUNK = 5 * 1024 * 1024
MAX_FILE = 500 * 1024 * 1024
LOCK = threading.RLock()

for folder in (DATA, PARTS, FILES):
    folder.mkdir(parents=True, exist_ok=True)

def connect():
    db = sqlite3.connect(DB, timeout=30)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout=30000")
    return db

with connect() as db:
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,salt BLOB NOT NULL,password BLOB NOT NULL,created INTEGER NOT NULL);
    CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,user_id TEXT NOT NULL,created INTEGER NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,size INTEGER NOT NULL,mime TEXT NOT NULL,chunk_size INTEGER NOT NULL,expected_chunks INTEGER NOT NULL,sha256 TEXT,created INTEGER NOT NULL,FOREIGN KEY(user_id) REFERENCES users(id));
    CREATE TABLE IF NOT EXISTS chunks(upload_id TEXT NOT NULL,idx INTEGER NOT NULL,size INTEGER NOT NULL,sha256 TEXT NOT NULL,PRIMARY KEY(upload_id,idx),FOREIGN KEY(upload_id) REFERENCES uploads(id));
    CREATE TABLE IF NOT EXISTS shares(id TEXT PRIMARY KEY,user_id TEXT NOT NULL,name TEXT NOT NULL,size INTEGER NOT NULL,mime TEXT NOT NULL,sha256 TEXT NOT NULL,code TEXT UNIQUE NOT NULL,created INTEGER NOT NULL,expires INTEGER NOT NULL,revoked INTEGER NOT NULL DEFAULT 0,downloads INTEGER NOT NULL DEFAULT 0,FOREIGN KEY(user_id) REFERENCES users(id));
    CREATE INDEX IF NOT EXISTS shares_user_created ON shares(user_id,created DESC);
    """)

def clean_storage():
    """Expire file bytes and abandoned parts without discarding transfer history."""
    while True:
        try:
            now = int(time.time())
            with LOCK, connect() as db:
                expired = [r[0] for r in db.execute("SELECT id FROM shares WHERE revoked=1 OR expires<=?", (now,))]
                stale = [r[0] for r in db.execute("SELECT id FROM uploads WHERE created<?", (now - 48 * 3600,))]
                for uid in stale:
                    db.execute("DELETE FROM chunks WHERE upload_id=?", (uid,))
                    db.execute("DELETE FROM uploads WHERE id=?", (uid,))
            import shutil
            for uid in expired:
                (FILES / uid).unlink(missing_ok=True)
            for uid in stale:
                shutil.rmtree(PARTS / uid, ignore_errors=True)
        except Exception as exc:
            if os.environ.get("DROPZONE_LOG") == "1": print(f"Storage cleanup failed: {exc}")
        time.sleep(3600)

threading.Thread(target=clean_storage, daemon=True).start()

def password_hash(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)

def json_bytes(obj):
    return json.dumps(obj, separators=(",", ":")).encode()

class Handler(BaseHTTPRequestHandler):
    server_version = "Dropzone/1.0"
    def log_message(self, fmt, *args):
        if os.environ.get("DROPZONE_LOG") == "1": super().log_message(fmt, *args)

    def send_json(self, status, data):
        body = json_bytes(data)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Access-Control-Allow-Origin", os.environ.get("CORS_ORIGIN", "*"))
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Expose-Headers", "Content-Disposition, Content-Length")
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", os.environ.get("CORS_ORIGIN", "*"))
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Access-Control-Max-Age", "600")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def body(self, limit=1024 * 1024):
        try: length = int(self.headers.get("Content-Length", "0"))
        except ValueError: raise ValueError("Invalid content length")
        if length < 0 or length > limit: raise ValueError("Request is too large")
        data = self.rfile.read(length)
        if len(data) != length: raise ValueError("Incomplete request")
        return data

    def user(self):
        token = self.headers.get("Authorization", "").removeprefix("Bearer ")
        if not token: return None
        with connect() as db:
            row = db.execute("SELECT u.id,u.email FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (token,)).fetchone()
        return dict(row) if row else None

    def require_user(self):
        user = self.user()
        if not user: self.send_json(401, {"error": "Sign in to continue."}); return None
        return user

    def do_GET(self):
        p = urlparse(self.path)
        if p.path == "/api/me":
            user = self.user()
            return self.send_json(200, {"user": user})
        if p.path == "/api/uploads":
            user = self.require_user()
            if not user: return
            with connect() as db:
                rows = db.execute("SELECT id,name,size,expected_chunks,created FROM uploads WHERE user_id=? ORDER BY created DESC", (user["id"],)).fetchall()
                out = []
                for r in rows:
                    done = [x[0] for x in db.execute("SELECT idx FROM chunks WHERE upload_id=? ORDER BY idx", (r["id"],))]
                    out.append({**dict(r), "completed": done})
            return self.send_json(200, {"uploads": out})
        if p.path == "/api/shares":
            user = self.require_user()
            if not user: return
            with connect() as db:
                rows = db.execute("SELECT id,name,size,mime,sha256,code,created,expires,revoked,downloads FROM shares WHERE user_id=? ORDER BY created DESC", (user["id"],)).fetchall()
            return self.send_json(200, {"shares": [dict(r) for r in rows]})
        if p.path.startswith("/api/share/"):
            code = p.path.rsplit("/", 1)[-1].upper()
            with connect() as db: row = db.execute("SELECT name,size,mime,expires,revoked FROM shares WHERE code=?", (code,)).fetchone()
            if not row or row["revoked"] or row["expires"] <= int(time.time()): return self.send_json(404, {"error": "This code is invalid or has expired."})
            return self.send_json(200, {"name": row["name"], "size": row["size"], "mime": row["mime"], "expires": row["expires"]})
        if p.path.startswith("/api/download/"):
            code = p.path.rsplit("/", 1)[-1].upper()
            with connect() as db:
                row = db.execute("SELECT * FROM shares WHERE code=?", (code,)).fetchone()
                if row and not row["revoked"] and row["expires"] > int(time.time()):
                    db.execute("UPDATE shares SET downloads=downloads+1 WHERE id=?", (row["id"],))
                else: row = None
            if not row: return self.send_json(404, {"error": "This code is invalid or has expired."})
            path = FILES / row["id"]
            if not path.is_file(): return self.send_json(410, {"error": "The file is no longer available."})
            self.send_response(200)
            self.send_header("Content-Type", row["mime"] or "application/octet-stream")
            self.send_header("Content-Length", str(row["size"]))
            safe_name = re.sub(r'[\r\n"\\]', "_", row["name"])
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{__import__('urllib.parse').parse.quote(safe_name)}")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            try:
                with path.open("rb") as f:
                    while True:
                        block = f.read(1024 * 1024)
                        if not block: break
                        self.wfile.write(block)
            except (BrokenPipeError, ConnectionResetError): pass
            return
        if p.path == "/" or p.path == "/index.html":
            content = (ROOT / "index.html").read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8"); self.send_header("Content-Length", str(len(content))); self.send_header("Cache-Control", "no-cache"); self.end_headers(); self.wfile.write(content); return
        if p.path == "/style.css" or p.path == "/app.js":
            file = ROOT / p.path.lstrip("/")
            content = file.read_bytes()
            self.send_response(200); self.send_header("Content-Type", "text/css; charset=utf-8" if p.path.endswith(".css") else "text/javascript; charset=utf-8"); self.send_header("Content-Length", str(len(content))); self.send_header("Cache-Control", "no-cache"); self.end_headers(); self.wfile.write(content); return
        self.send_json(404, {"error": "Not found."})

    def do_POST(self):
        p = urlparse(self.path).path
        try:
            if p in ("/api/register", "/api/login"):
                data = json.loads(self.body().decode())
                email = str(data.get("email", "")).strip().lower()
                password = str(data.get("password", ""))
                if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email) or len(email) > 254: return self.send_json(400, {"error": "Enter a valid email address."})
                if p.endswith("register") and len(password) < 8: return self.send_json(400, {"error": "Use a password with at least 8 characters."})
                with connect() as db:
                    row = db.execute("SELECT * FROM users WHERE email=?", (email,)).fetchone()
                    if p.endswith("register"):
                        if row: return self.send_json(409, {"error": "An account with this email already exists."})
                        salt = secrets.token_bytes(16); uid = uuid.uuid4().hex
                        db.execute("INSERT INTO users VALUES(?,?,?,?,?)", (uid,email,salt,password_hash(password,salt),int(time.time())))
                    else:
                        if not row or not hmac.compare_digest(row["password"], password_hash(password,row["salt"])): return self.send_json(401, {"error": "Email or password is incorrect."})
                        uid = row["id"]
                    token = secrets.token_urlsafe(32)
                    db.execute("INSERT INTO sessions VALUES(?,?,?)", (token,uid,int(time.time())))
                return self.send_json(200, {"token": token, "user": {"id": uid, "email": email}})
            if p == "/api/logout":
                token = self.headers.get("Authorization", "").removeprefix("Bearer ")
                with connect() as db: db.execute("DELETE FROM sessions WHERE token=?", (token,))
                return self.send_json(200, {"ok": True})
            user = self.require_user()
            if not user: return
            if p == "/api/uploads":
                data = json.loads(self.body())
                name = str(data.get("name", "")).replace("\\", "_").replace("/", "_").strip()
                size = int(data.get("size", 0))
                if not name or len(name) > 255 or size < 1 or size > MAX_FILE: return self.send_json(400, {"error": "Choose a file between 1 byte and 500 MB."})
                uid = uuid.uuid4().hex; expected = (size + CHUNK - 1) // CHUNK
                mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
                with connect() as db: db.execute("INSERT INTO uploads VALUES(?,?,?,?,?,?,?,?,?)", (uid,user["id"],name,size,mime,CHUNK,expected,None,int(time.time())))
                (PARTS / uid).mkdir(parents=True, exist_ok=True)
                return self.send_json(201, {"id": uid, "chunkSize": CHUNK, "expectedChunks": expected})
            if p.startswith("/api/uploads/") and p.endswith("/complete"):
                uid = p.split("/")[3]; data = json.loads(self.body())
                with LOCK, connect() as db:
                    existing = db.execute("SELECT id,code,expires FROM shares WHERE id=? AND user_id=?", (uid,user["id"])).fetchone()
                    if existing: return self.send_json(200, {"id": uid, "code": existing["code"], "expires": existing["expires"]})
                    upload = db.execute("SELECT * FROM uploads WHERE id=? AND user_id=?", (uid,user["id"])).fetchone()
                    if not upload: return self.send_json(404, {"error": "Upload not found."})
                    parts = db.execute("SELECT idx,size,sha256 FROM chunks WHERE upload_id=? ORDER BY idx", (uid,)).fetchall()
                    if len(parts) != upload["expected_chunks"] or [x["idx"] for x in parts] != list(range(upload["expected_chunks"])): return self.send_json(409, {"error": "Some parts are missing. Resume the upload and try again."})
                    whole = hashlib.sha256(); temp = FILES / (uid + ".tmp")
                    with temp.open("wb") as out:
                        for part in parts:
                            path = PARTS / uid / str(part["idx"])
                            if not path.is_file(): temp.unlink(missing_ok=True); return self.send_json(409, {"error": "A stored part is missing. Resume the upload."})
                            blockhash = hashlib.sha256(); total = 0
                            with path.open("rb") as src:
                                while True:
                                    block = src.read(1024*1024)
                                    if not block: break
                                    total += len(block); blockhash.update(block); whole.update(block); out.write(block)
                            if total != part["size"] or blockhash.hexdigest() != part["sha256"]: temp.unlink(missing_ok=True); return self.send_json(409, {"error": "A part failed its integrity check. Please retry the upload."})
                    if temp.stat().st_size != upload["size"]: temp.unlink(missing_ok=True); return self.send_json(409, {"error": "File size verification failed."})
                    digest = whole.hexdigest()
                    manifest = hashlib.sha256("".join(part["sha256"] for part in parts).encode()).hexdigest()
                    if data.get("sha256") and data["sha256"] not in (digest, manifest): temp.unlink(missing_ok=True); return self.send_json(409, {"error": "File integrity check failed. Please upload again."})
                    os.replace(temp, FILES / uid)
                    code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
                    while db.execute("SELECT 1 FROM shares WHERE code=?", (code,)).fetchone(): code = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
                    expiry = int(time.time()) + max(3600,min(30*86400,int(data.get("ttl",7*86400))))
                    db.execute("INSERT INTO shares(id,user_id,name,size,mime,sha256,code,created,expires,revoked,downloads) VALUES(?,?,?,?,?,?,?,?,?,0,0)", (uid,user["id"],upload["name"],upload["size"],upload["mime"],digest,code,int(time.time()),expiry))
                    db.execute("DELETE FROM uploads WHERE id=?", (uid,)); db.execute("DELETE FROM chunks WHERE upload_id=?", (uid,))
                import shutil; shutil.rmtree(PARTS / uid, ignore_errors=True)
                return self.send_json(201, {"id": uid,"code": code,"sha256": digest,"expires": expiry})
            self.send_json(404, {"error": "Not found."})
        except (ValueError, TypeError, json.JSONDecodeError, UnicodeDecodeError) as e:
            self.send_json(400, {"error": str(e) or "Invalid request."})

    def do_PUT(self):
        m = re.fullmatch(r"/api/uploads/([a-f0-9]+)/parts/(\d+)", urlparse(self.path).path)
        if not m: return self.send_json(404, {"error": "Not found."})
        user = self.require_user()
        if not user: return
        uid, idx = m.group(1), int(m.group(2))
        try:
            with connect() as db: upload = db.execute("SELECT * FROM uploads WHERE id=? AND user_id=?", (uid,user["id"])).fetchone()
            if not upload: return self.send_json(404, {"error": "Upload not found."})
            if idx >= upload["expected_chunks"]: return self.send_json(400, {"error": "Invalid part number."})
            expected = min(upload["chunk_size"], upload["size"] - idx * upload["chunk_size"])
            data = self.body(upload["chunk_size"])
            if len(data) != expected: return self.send_json(400, {"error": "Part size does not match expected size."})
            digest = hashlib.sha256(data).hexdigest(); path = PARTS / uid / str(idx)
            path.parent.mkdir(parents=True, exist_ok=True)
            with LOCK, connect() as db:
                row = db.execute("SELECT size,sha256 FROM chunks WHERE upload_id=? AND idx=?", (uid,idx)).fetchone()
                if row and row["size"] == len(data) and row["sha256"] == digest and path.is_file(): return self.send_json(200, {"idx": idx,"sha256": digest,"alreadyStored": True})
                temp = path.with_suffix(".tmp")
                with temp.open("wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
                os.replace(temp,path)
                db.execute("INSERT INTO chunks VALUES(?,?,?,?) ON CONFLICT(upload_id,idx) DO UPDATE SET size=excluded.size,sha256=excluded.sha256", (uid,idx,len(data),digest))
            return self.send_json(200, {"idx": idx,"sha256": digest})
        except ValueError as e: return self.send_json(400, {"error": str(e)})

    def do_DELETE(self):
        p = urlparse(self.path).path
        user = self.require_user()
        if not user: return
        if p.startswith("/api/shares/"):
            sid = p.rsplit("/",1)[-1]
            with connect() as db:
                cur = db.execute("UPDATE shares SET revoked=1 WHERE id=? AND user_id=?", (sid,user["id"]))
                owned = cur.rowcount > 0
            if owned: (FILES / sid).unlink(missing_ok=True)
            return self.send_json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount)})
        if p.startswith("/api/uploads/"):
            uid = p.rsplit("/",1)[-1]
            with connect() as db:
                cur = db.execute("DELETE FROM uploads WHERE id=? AND user_id=?", (uid,user["id"]))
                db.execute("DELETE FROM chunks WHERE upload_id=?", (uid,))
            import shutil; shutil.rmtree(PARTS / uid, ignore_errors=True)
            return self.send_json(200 if cur.rowcount else 404, {"ok": bool(cur.rowcount)})
        self.send_json(404, {"error": "Not found."})

if __name__ == "__main__":
    print(f"Dropzone ready at http://localhost:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

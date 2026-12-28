"""Streamlit front end for Dropzone's persistent multipart API."""
import html
import json
import os
import time

import requests
import streamlit as st
import streamlit.components.v1 as components

st.set_page_config(page_title="Dropzone", page_icon="↗", layout="centered")
st.markdown("""
<style>
@import url('https://fonts.googleapis.com/css2?family=DM+Mono:wght@400;500&family=DM+Sans:wght@400;500;600;700&family=Manrope:wght@500;600;700;800&display=swap');
.stApp{background:#f4f5f0;color:#1d302a}.block-container{max-width:760px;padding-top:3rem}
h1,h2,h3{font-family:Manrope,'DM Sans',sans-serif!important;color:#1d302a!important;letter-spacing:-.04em}
.hero{text-align:center;padding:16px 0 12px}.eyebrow{font:500 10px 'DM Mono';letter-spacing:.16em;color:#718075}.hero h1{font-size:clamp(3.2rem,8vw,5.8rem);line-height:.96;margin:20px 0 14px}.hero h1 em{font-family:Georgia,serif;font-weight:400;color:#718975}.hero p{color:#78837a;font-size:1rem}
.card{background:#fff;border:1px solid #e3e8df;border-radius:10px;padding:24px 26px;margin:18px 0;box-shadow:0 10px 34px #2744380a}.muted{font-size:.86rem;color:#7c877d}.stButton button[kind=primary]{background:#c6f36b;border:0;color:#203128;font-weight:700}.stButton button{border-radius:5px}.stTabs [data-baseweb=tab-list]{gap:18px}
</style>
<div class="hero"><div class="eyebrow">SEND SOMETHING GOOD</div><h1>Files, with a<br><em>way through.</em></h1><p>One simple code. Pick up your file anywhere, on any device.</p></div>
""", unsafe_allow_html=True)

def get_base():
    try:
        value = st.secrets.get("API_BASE_URL", "")
    except Exception:
        value = ""
    return (value or os.environ.get("API_BASE_URL", "")).rstrip("/")

BASE = get_base()
if not BASE:
    st.error("File service is not configured. Add API_BASE_URL to the Streamlit app secrets after deploying the backend.")
    st.stop()

def request(path, token="", method="GET", **kwargs):
    headers = kwargs.pop("headers", {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    try:
        response = requests.request(method, BASE + path, headers=headers, timeout=(10, 120), **kwargs)
    except requests.RequestException as exc:
        raise RuntimeError(f"File service is unavailable: {exc}") from exc
    try:
        payload = response.json()
    except ValueError:
        payload = {}
    if not response.ok:
        raise RuntimeError(payload.get("error", f"File service returned {response.status_code}."))
    return payload

if "user" not in st.session_state:
    st.session_state.user = None
user = st.session_state.user
if user:
    cols = st.columns([4, 1])
    cols[0].caption(f"Signed in as {user['email']}")
    if cols[1].button("Sign out"):
        st.session_state.user = None
        st.rerun()

send, receive = st.tabs(["↑  Send a file", "⌁  Get a file"])
with send:
    st.markdown("<div class='card'><div class='eyebrow'>THE OUTBOUND</div><h2>Send a little something.</h2></div>", unsafe_allow_html=True)
    if not st.session_state.user:
        st.info("Create an account or sign in to send and manage files.")
        mode = st.radio("", ["Sign in", "Create account"], horizontal=True, label_visibility="collapsed")
        with st.form("auth"):
            email = st.text_input("Email", placeholder="you@example.com")
            password = st.text_input("Password", type="password", help="New accounts need at least 8 characters.")
            submitted = st.form_submit_button(mode, type="primary", use_container_width=True)
        if submitted:
            try:
                path = "/api/register" if mode == "Create account" else "/api/login"
                result = request(path, method="POST", json={"email": email, "password": password})
                st.session_state.user = {"email": result["user"]["email"], "token": result["token"]}
                st.rerun()
            except RuntimeError as exc:
                st.error(str(exc))
    else:
        st.markdown("Choose a file. It uploads directly to the persistent file service in resumable 5 MiB parts.")
        ttl = st.selectbox("Link lifetime", [("24 hours", 86400), ("7 days", 604800), ("30 days", 2592000)], format_func=lambda x: x[0])[1]
        token_json, base_json, ttl_json = json.dumps(st.session_state.user["token"]), json.dumps(BASE), json.dumps(ttl)
        upload_html = f'''<!doctype html><html><head><meta charset="utf-8"><style>
        body{{margin:0;background:#fff;color:#1d302a;font:14px -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
        .box{{border:1px dashed #cbd4c7;border-radius:8px;background:#fafbf8;padding:20px;text-align:center}}
        input,button{{font:inherit}}input[type=file]{{display:block;width:100%;margin:10px 0 14px}}button{{background:#c6f36b;color:#203128;font-weight:700;border:0;border-radius:5px;padding:12px;width:100%;cursor:pointer}}button:disabled{{opacity:.6;cursor:wait}}
        .bar{{height:7px;background:#e9eee5;border-radius:9px;margin-top:15px;overflow:hidden}}.fill{{height:100%;background:#82ae5d;width:0;transition:width .15s}}.note{{color:#758078;font-size:12px;margin-top:9px}}.err{{color:#a13e32}}.ok{{color:#426c3b}}.code{{font:600 27px ui-monospace,monospace;letter-spacing:5px;color:#31573a;margin:17px 0 4px}}
        </style></head><body><div class="box"><b>Drop your file here or browse</b><input id="f" type="file"><button id="go">Share this file →</button><div class="bar"><div class="fill" id="fill"></div></div><div class="note" id="note">Files up to 500 MB · sent in resumable parts</div><div id="result"></div></div><script>
        const API={base_json},TOKEN={token_json},TTL={ttl_json},CHUNK=5*1024*1024,$=id=>document.getElementById(id);
        async function call(path,opts={{}},tries=path==="/api/uploads"&&opts.method==="POST"?1:4){{let last;for(let n=0;n<tries;n++){{try{{let r=await fetch(API+path,{{...opts,headers:{{Authorization:"Bearer "+TOKEN,...(opts.headers||{{}})}}}});let d=await r.json();if(!r.ok)throw Error(d.error||"Request failed");return d}}catch(e){{last=e;if(n<tries-1)await new Promise(r=>setTimeout(r,500*2**n))}}}}throw last}}
        function show(p,t,c=""){{$('fill').style.width=p+"%";$('note').textContent=t;$('note').className="note "+c}}
        async function sha(f){{let parts=[];for(let o=0;o<f.size;o+=CHUNK){{const bytes=await f.slice(o,Math.min(f.size,o+CHUNK)).arrayBuffer();const h=await crypto.subtle.digest("SHA-256",bytes);parts.push([...new Uint8Array(h)].map(x=>x.toString(16).padStart(2,"0")).join(""))}}const manifest=await crypto.subtle.digest("SHA-256",new TextEncoder().encode(parts.join("")));return [...new Uint8Array(manifest)].map(x=>x.toString(16).padStart(2,"0")).join("")}}
        $('go').onclick=async()=>{{const f=$('f').files[0];if(!f){{show(0,"Choose a file first.","err");return}}if(f.size>500*1024*1024){{show(0,"This file is over 500 MB.","err");return}}$('go').disabled=true;let id;try{{
          show(0,"Checking for saved parts…");const pending=await call("/api/uploads");const old=(pending.uploads||[]).find(x=>x.name===f.name&&x.size===f.size);let up;
          if(old){{id=old.id;up={{id,chunkSize:CHUNK,expectedChunks:old.expected_chunks,completed:old.completed}}}}else{{up=await call("/api/uploads",{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{name:f.name,size:f.size}})}});id=up.id;up.completed=[]}}
          const have=new Set(up.completed||[]),indices=Array.from({{length:up.expectedChunks}},(_,i)=>i).filter(i=>!have.has(i));let done=have.size,cursor=0,failed=null;show(Math.round(done/up.expectedChunks*100),have.size?"Resuming saved parts…":"Uploading…");
          async function worker(){{while(cursor<indices.length&&!failed){{let i=indices[cursor++],blob=f.slice(i*up.chunkSize,Math.min(f.size,(i+1)*up.chunkSize));try{{let out=await call(`/api/uploads/${{id}}/parts/${{i}}`,{{method:"PUT",headers:{{"Content-Type":"application/octet-stream"}},body:blob}});if(!out.alreadyStored)done++;show(Math.round(done/up.expectedChunks*100),`${{done}} of ${{up.expectedChunks}} parts · ${{Math.min(f.size,done*up.chunkSize).toLocaleString()}} of ${{f.size.toLocaleString()}} bytes`)}}catch(e){{failed=e;return}}}}}}
          await Promise.all([worker(),worker(),worker()]);if(failed)throw failed;show(100,"Checking file integrity…");let digest=await sha(f);let share=await call(`/api/uploads/${{id}}/complete`,{{method:"POST",headers:{{"Content-Type":"application/json"}},body:JSON.stringify({{sha256:digest,ttl:TTL}})}});show(100,"Ready to share","ok");$('result').innerHTML=`<div class="code">${{share.code}}</div><div class="note">Copy this code to your recipient.</div>`;
        }}catch(e){{show(0,e.message+" Select the same file to resume.","err")}}finally{{$('go').disabled=false}}}};
        </script></body></html>'''
        components.html(upload_html, height=270, scrolling=False)
        st.subheader("Your shares")
        try:
            shares = request("/api/shares", st.session_state.user["token"])["shares"]
            if not shares:
                st.caption("Your recent transfers will appear here.")
            for share in shares:
                expired = share["expires"] <= time.time()
                revoked = bool(share["revoked"])
                state = "REVOKED" if revoked else "EXPIRED" if expired else "ACTIVE"
                a, b, c = st.columns([3, 1, 1])
                a.markdown(f"**{html.escape(share['name'])}**  \n{share['size']:,} bytes · {share['downloads']} downloads · {state}")
                b.code(share["code"])
                if state == "ACTIVE" and c.button("Revoke", key=f"revoke-{share['id']}"):
                    request(f"/api/shares/{share['id']}", st.session_state.user["token"], method="DELETE")
                    st.rerun()
        except RuntimeError as exc:
            st.error(str(exc))

with receive:
    st.markdown("<div class='card'><div class='eyebrow'>THE INBOUND</div><h2>A code is all it takes.</h2><p class='muted'>No account needed to pick things up.</p></div>", unsafe_allow_html=True)
    with st.form("retrieve"):
        code = st.text_input("Sharing code", max_chars=8, placeholder="ENTER 8-CHARACTER CODE").strip().upper()
        find = st.form_submit_button("Find file →", type="primary", use_container_width=True)
    if find:
        try:
            st.session_state.found_code = code
            st.session_state.found_file = request(f"/api/share/{code}")
        except RuntimeError as exc:
            st.session_state.found_code = None
            st.error(str(exc))
    if st.session_state.get("found_code"):
        info = st.session_state.found_file
        st.markdown(f"**{html.escape(info['name'])}** · {info['size']:,} bytes")
        st.link_button("Download file ↓", f"{BASE}/api/download/{st.session_state.found_code}", use_container_width=True)

st.caption("Dropzone · temporary sharing codes · up to 500 MB")

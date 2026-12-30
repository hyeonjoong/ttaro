"""A small local page for people who rate."""

from __future__ import annotations

import json
import secrets
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from .desk import Desk, DeskError

PAGE = """<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ttaro</title>
<style>:root{color-scheme:light dark}body{font:17px/1.6 system-ui,sans-serif;max-width:720px;margin:0 auto;padding:24px 20px 60px}
header{display:flex;justify-content:space-between;opacity:.7;font-size:14px}h1{font-size:18px;margin:18px 0;white-space:pre-wrap;overflow-wrap:anywhere}dt{font-size:13px;opacity:.65;margin-top:14px}dd{margin:0;white-space:pre-wrap;overflow-wrap:anywhere}
.r{border-left:3px solid #8886;padding-left:12px;margin:12px 0}textarea{width:100%;box-sizing:border-box;font:inherit;padding:8px;margin:20px 0 12px;border-radius:6px;border:1px solid #8888}
button{font:inherit;padding:10px 16px;margin:0 8px 8px 0;border-radius:6px;border:1px solid #8888;cursor:pointer}button:focus-visible,textarea:focus-visible{outline:2px solid #2a78d6}#e{color:#d03b3b}kbd{opacity:.6;font-size:13px;margin-right:6px}</style>
<header><span id="who"></span><span id="n"></span></header><main id="m" aria-live="polite"></main><p id="e" role="alert"></p>
<script>
const base=location.pathname.replace(/\\/$/,'');let cur=null,busy=false;const $=i=>document.getElementById(i);
const el=(t,x)=>{const e=document.createElement(t);if(x!==undefined)e.textContent=x;return e};
const ask=async(p,b)=>{const r=await fetch(base+p,b?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)}:{});const d=await r.json();if(!r.ok)throw Error(d.error);return d};
async function load(){const d=await ask('/next');cur=d.item;$('who').textContent=(d.judge?'Settling as ':'Rating as ')+d.name;const m=$('m');m.replaceChildren();
if(!cur){$('n').textContent='';m.append(el('h1',d.judge?'No disagreements are waiting.':'Nothing left for you. Thank you.'));return}
$('n').textContent=d.judge?cur.left+' waiting':cur.done_by_you+' done';m.append(el('h1',cur.question||'Item '+cur.item));const dl=el('dl');
for(const[k,v]of Object.entries(cur.content))dl.append(el('dt',k),el('dd',typeof v==='string'?v:JSON.stringify(v)));m.append(dl);
for(const r of cur.ratings||[]){const p=el('div',r.rater+': '+r.label+(r.note?'. '+r.note:''));p.className='r';m.append(p)}
const t=el('textarea');t.id='t';t.rows=2;t.placeholder=d.judge?'Reason for the decision':'Note (optional)';t.setAttribute('aria-label',t.placeholder);m.append(t);
cur.labels.forEach((l,i)=>{const b=el('button');if(i<9)b.append(el('kbd',i+1));b.append(l);b.onclick=()=>send(l);m.append(b)});scrollTo(0,0)}
async function send(l){if(busy)return;busy=true;$('e').textContent='';try{await ask('/rate',{item:cur.item,label:l,note:$('t').value});await load()}catch(e){$('e').textContent=e.message}busy=false}
addEventListener('keydown',e=>{if(!cur||e.target.tagName==='TEXTAREA'||e.ctrlKey||e.metaKey||e.altKey||e.repeat)return;const l=cur.labels[+e.key-1];if(l)send(l)});
load().catch(e=>$('e').textContent=e.message)</script></html>"""


def serve(desk: Desk, name: str, judge: bool = False, port: int = 0) -> tuple[ThreadingHTTPServer, str]:
    """Return a server that listens on this computer only, and the private address of the page."""
    key = secrets.token_urlsafe(16)

    class Page(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, body: str, code: int = 200, kind: str = "application/json"):
            b = body.encode()
            self.send_response(code)
            for k, v in (("Content-Type", kind + "; charset=utf-8"), ("Content-Length", str(len(b))), ("Cache-Control", "no-store"), ("Referrer-Policy", "no-referrer"), ("X-Frame-Options", "DENY"), ("X-Content-Type-Options", "nosniff")):
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(b)

        def _path(self) -> str | None:
            host = self.headers.get("Host", "")
            if host == f"127.0.0.1:{self.server.server_port}" and self.path.startswith(f"/{key}"):
                return self.path[len(key) + 1 :].rstrip("/")
            self._send('{"error": "Not found."}', 404)
            return None

        def do_GET(self):
            p = self._path()
            if p == "":
                self._send(PAGE, kind="text/html")
            elif p == "/next":
                try:
                    self._send(json.dumps({"name": name, "judge": judge, "item": desk.next_dispute(name) if judge else desk.next(name)}))
                except DeskError as e:
                    self._send(json.dumps({"error": str(e)}), 409)
            elif p is not None:
                self._send('{"error": "Not found."}', 404)

        def do_POST(self):
            if self._path() != "/rate":
                return
            try:
                if self.headers.get("Content-Type") != "application/json":
                    raise ValueError
                d = json.loads(self.rfile.read(min(int(self.headers.get("Content-Length", 0)), 100_000)))
                item, label, note = str(d["item"]), str(d["label"]), str(d.get("note", ""))
            except (ValueError, KeyError, TypeError):
                return self._send('{"error": "That request could not be read."}', 400)
            try:
                (desk.settle if judge else desk.rate)(name, item, label, note)
            except DeskError as e:
                return self._send(json.dumps({"error": str(e)}), 409)
            self._send("{}")

    s = ThreadingHTTPServer(("127.0.0.1", port), Page)
    return s, f"http://127.0.0.1:{s.server_port}/{key}/"

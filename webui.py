# -*- coding: utf-8 -*-
"""gasdesk 可选 Web 层：演示聊天页 + HTTP API + 微信公众号接入示例。仅用标准库。

    python gasdesk.py serve            # 默认 127.0.0.1:8787
    GASDESK_PORT=8080 python gasdesk.py serve

路由：
    GET  /            演示聊天页
    POST /chat        {"session":"s1","text":"怎么缴费"} -> 引擎结果 JSON
    GET  /audit?n=20  最近 n 条留痕（演示用，生产请加鉴权）
    GET  /wechat      公众号服务器配置校验（echostr）
    POST /wechat      公众号消息回调（文本消息 -> 客服回复 XML）
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

DEMO_HTML = """<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>gasdesk 演示</title>
<style>
body{font-family:system-ui,'Microsoft YaHei',sans-serif;max-width:720px;margin:24px auto;padding:0 12px;background:#f6f4ef;color:#222}
h1{font-size:20px} .tip{color:#777;font-size:13px}
#log{border:1px solid #ddd;background:#fff;border-radius:8px;height:52vh;overflow-y:auto;padding:12px}
.msg{margin:8px 0;padding:8px 12px;border-radius:10px;max-width:85%;white-space:pre-wrap;font-size:14px}
.u{background:#dcebfb;margin-left:auto} .b{background:#f0eee7}
.tag{font-size:11px;color:#999} #bar{display:flex;gap:8px;margin-top:10px}
input{flex:1;padding:10px;border:1px solid #ccc;border-radius:6px;font-size:14px}
button{padding:10px 18px;border:0;border-radius:6px;background:#a03028;color:#fff;cursor:pointer}
</style></head><body>
<h1>gasdesk · 合规 AI 客服演示</h1>
<p class="tip">纯检索/LLM 由配置决定。试试：怎么缴费 ｜ 怀疑燃气泄漏 ｜ 我要退款 ｜ 人工</p>
<div id="log"></div>
<div id="bar"><input id="q" placeholder="输入问题，回车发送" autofocus><button onclick="send()">发送</button></div>
<script>
const log=document.getElementById('log'),q=document.getElementById('q');
const sid='web-'+Math.random().toString(36).slice(2,8);
function add(cls,text,tag){const d=document.createElement('div');d.className='msg '+cls;d.textContent=text;
if(tag){const t=document.createElement('div');t.className='tag';t.textContent=tag;d.appendChild(t);}
log.appendChild(d);log.scrollTop=log.scrollHeight;}
async function send(){const text=q.value.trim();if(!text)return;q.value='';add('u',text);
const r=await fetch('/chat',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({session:sid,text})});
const j=await r.json();add('b',j.reply,j.mode+(j.handoff?' · 已转人工('+j.reason+')':''));}
q.addEventListener('keydown',e=>{if(e.key==='Enter')send();});
add('b','您好，我是燃气服务助手，请问有什么可以帮您？');
</script></body></html>"""


def check_signature(token: str, params: dict) -> bool:
    parts = sorted([token, params.get("timestamp", [""])[0], params.get("nonce", [""])[0]])
    digest = hashlib.sha1("".join(parts).encode("utf-8")).hexdigest()
    return digest == params.get("signature", [""])[0]


def make_handler(engine):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, body: bytes, content_type="text/plain; charset=utf-8", status=200):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, status=200):
            self._send(json.dumps(obj, ensure_ascii=False).encode("utf-8"),
                       "application/json; charset=utf-8", status)

        def log_message(self, *args):  # 静音默认访问日志
            pass

        def do_GET(self):
            u = urlparse(self.path)
            if u.path == "/":
                self._send(DEMO_HTML.encode("utf-8"), "text/html; charset=utf-8")
            elif u.path == "/audit":
                n = int(parse_qs(u.query).get("n", ["20"])[0])
                lines = []
                if os.path.isfile(engine.audit_path):
                    with open(engine.audit_path, encoding="utf-8") as f:
                        lines = f.readlines()[-n:]
                self._send("".join(lines).encode("utf-8") or b"(empty)")
            elif u.path == "/wechat":
                params = parse_qs(u.query)
                token = engine.cfg.get("wechat", {}).get("token", "")
                if token and check_signature(token, params):
                    self._send(params.get("echostr", [""])[0].encode("utf-8"))
                else:
                    self._send(b"forbidden", status=403)
            else:
                self._send(b"not found", status=404)

        def do_POST(self):
            u = urlparse(self.path)
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length)
            if u.path == "/chat":
                try:
                    data = json.loads(raw.decode("utf-8"))
                    result = engine.handle(str(data.get("session", "anon"))[:40], str(data.get("text", ""))[:500])
                    self._json(result)
                except (json.JSONDecodeError, UnicodeDecodeError):
                    self._json({"error": "bad request"}, 400)
            elif u.path == "/wechat":
                try:
                    root = ET.fromstring(raw.decode("utf-8"))
                    get = lambda tag: (root.findtext(tag) or "")
                    reply = engine.handle(get("FromUserName"), get("Content"))
                    xml = ("<xml><ToUserName><![CDATA[%s]]></ToUserName>"
                           "<FromUserName><![CDATA[%s]]></FromUserName>"
                           "<CreateTime>%d</CreateTime><MsgType><![CDATA[text]]></MsgType>"
                           "<Content><![CDATA[%s]]></Content></xml>"
                           % (get("FromUserName"), get("ToUserName"), int(time.time()), reply["reply"]))
                    self._send(xml.encode("utf-8"), "application/xml; charset=utf-8")
                except ET.ParseError:
                    self._send(b"success")
            else:
                self._send(b"not found", status=404)

    return Handler


def serve(engine, host=None, port=None):
    host = host or os.environ.get("GASDESK_HOST", "127.0.0.1")
    port = port or int(os.environ.get("GASDESK_PORT", "8787"))
    server = ThreadingHTTPServer((host, port), make_handler(engine))
    print(f"gasdesk 演示页: http://{host}:{port}/  （Ctrl+C 停止）")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.shutdown()

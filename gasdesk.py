# -*- coding: utf-8 -*-
"""gasdesk —— 零依赖的合规 AI 客服引擎（单文件）。

只用 Python 3.10+ 标准库：
- 知识库：CSV（分类/标准问题/标准答案/出处/应急标记/转人工标记/更新日期/确认状态）
- 检索：字符 bigram 覆盖度打分，不依赖向量库
- 合成：可选 OpenAI 兼容 API（DeepSeek/通义/智谱/Kimi 等）或本地 Ollama；
  不配置 LLM 时自动降级为纯检索模式（离线可用）
- 合规：应急固定话术、风险问题拒答转人工、情绪/连续未命中转人工、全程留痕

用法：
    python gasdesk.py selftest            # 离线自检（不联网）
    python gasdesk.py ask "怎么缴费"       # 单条提问
    python gasdesk.py chat                # 交互式对话
    python gasdesk.py serve               # 启动 Web 演示与 HTTP API（见 webui.py）

配置：同目录 config.json（参考 config.example.json），可用环境变量覆盖：
    GASDESK_CONFIG  配置文件路径
    GASDESK_LLM_BASE_URL / GASDESK_LLM_API_KEY / GASDESK_LLM_MODEL
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
import time
import urllib.request
import urllib.error
from datetime import datetime, timezone, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
CST = timezone(timedelta(hours=8))

DEFAULT_CONFIG = {
    "knowledge_path": "data/knowledge.csv",
    "audit_path": "state/audit.jsonl",
    "llm": {"enabled": False, "base_url": "", "api_key": "", "model": "", "timeout": 30},
    "retrieval": {"top_k": 3, "min_score": 0.18},
    "handoff": {
        "max_misses": 2,
        "keywords_user": ["人工", "转人工", "真人", "客服人"],
        "keywords_risk": ["赔偿", "退款", "退费", "赔钱", "承诺"],
        "keywords_emotion": ["投诉", "生气", "垃圾", "骗子", "态度差"],
    },
    "wechat": {"token": ""},
}

PUNCT_RE = re.compile(r"[\s,，。.!！?？、;；:：'\"\"''()（）\[\]【】~～-]+")


def now_iso() -> str:
    return datetime.now(CST).isoformat(timespec="seconds")


def norm(text: str) -> str:
    return PUNCT_RE.sub("", (text or "").lower())


def bigrams(text: str) -> set:
    t = norm(text)
    if len(t) <= 2:
        return {t} if t else set()
    return {t[i:i + 2] for i in range(len(t) - 1)}


def load_config(path: str | None = None) -> dict:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    path = path or os.environ.get("GASDESK_CONFIG") or os.path.join(BASE_DIR, "config.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            user_cfg = json.load(f)
        for k, v in user_cfg.items():
            if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                cfg[k].update(v)
            else:
                cfg[k] = v
    llm = cfg["llm"]
    for env_key, cfg_key in (("GASDESK_LLM_BASE_URL", "base_url"),
                             ("GASDESK_LLM_API_KEY", "api_key"),
                             ("GASDESK_LLM_MODEL", "model")):
        if os.environ.get(env_key):
            llm[cfg_key] = os.environ[env_key]
            llm["enabled"] = True
    if llm.get("base_url") and llm.get("model"):
        llm["enabled"] = True
    return cfg


class KnowledgeBase:
    """CSV 知识库。required 列：分类,标准问题,标准答案；其余列可选。"""

    def __init__(self, path: str):
        self.path = path
        self.items = []
        self.mtime = 0.0
        self.reload()

    def reload(self):
        mtime = os.path.getmtime(self.path)
        if mtime == self.mtime and self.items:
            return
        items = []
        with open(self.path, encoding="utf-8-sig", newline="") as f:
            for i, row in enumerate(csv.DictReader(f)):
                q = (row.get("标准问题") or "").strip()
                a = (row.get("标准答案") or "").strip()
                if not q or not a:
                    continue
                items.append({
                    "id": i + 1,
                    "category": (row.get("分类") or "").strip(),
                    "question": q,
                    "answer": a,
                    "source": (row.get("答案依据/出处") or "").strip(),
                    "emergency": (row.get("是否应急固定话术") or "").strip() == "是",
                    "handoff": (row.get("转人工规则") or "").strip().startswith("是"),
                    "updated": (row.get("最后更新日期") or "").strip(),
                    "confirmed": (row.get("客户确认") or "").strip(),
                    "_grams": bigrams(q + " " + (row.get("分类") or "")),
                })
        self.items = items
        self.mtime = mtime

    def search(self, query: str, top_k: int = 3, min_score: float = 0.18):
        self.reload()
        qg = bigrams(query)
        qn = norm(query)
        scored = []
        for it in self.items:
            if not qg:
                break
            cover = len(qg & it["_grams"]) / max(len(qg), 1)
            score = cover
            if qn and qn in norm(it["question"]):
                score = max(score, 0.95)
            elif norm(it["question"]) and norm(it["question"]) in qn:
                score = max(score, 0.8)
            if score >= min_score:
                scored.append((round(score, 4), it))
        scored.sort(key=lambda x: -x[0])
        return scored[:top_k]


class LLMClient:
    """OpenAI 兼容 /chat/completions。Ollama: base_url=http://localhost:11434/v1, model=qwen2.5 等。"""

    def __init__(self, cfg: dict):
        self.cfg = cfg

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("enabled") and self.cfg.get("base_url") and self.cfg.get("model"))

    def chat(self, system: str, user: str) -> str:
        url = self.cfg["base_url"].rstrip("/") + "/chat/completions"
        body = json.dumps({
            "model": self.cfg["model"],
            "messages": [{"role": "system", "content": system},
                         {"role": "user", "content": user}],
            "temperature": 0.2,
        }).encode("utf-8")
        req = urllib.request.Request(url, data=body, method="POST")
        req.add_header("Content-Type", "application/json")
        if self.cfg.get("api_key"):
            req.add_header("Authorization", "Bearer " + self.cfg["api_key"])
        with urllib.request.urlopen(req, timeout=self.cfg.get("timeout", 30)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data["choices"][0]["message"]["content"].strip()


SYSTEM_PROMPT = (
    "你是燃气公司的 AI 客服。严格规则：\n"
    "1. 只能依据给定资料回答，资料没有的内容直接说'这个问题我需要转专员为您确认'，禁止编造。\n"
    "2. 不得做出任何价格、退款、赔偿承诺；涉及此类问题引导转人工。\n"
    "3. 回答简洁口语化，不超过 120 字，不暴露你是基于资料检索的。\n"
    "4. 涉及泄漏等安全问题，一律使用资料原文，不改写。"
)


class Engine:
    def __init__(self, config: dict | None = None):
        self.cfg = config or load_config()
        self.kb = KnowledgeBase(self._abs(self.cfg["knowledge_path"]))
        self.llm = LLMClient(self.cfg["llm"])
        self.audit_path = self._abs(self.cfg["audit_path"])
        self.sessions: dict[str, dict] = {}

    def _abs(self, p: str) -> str:
        return p if os.path.isabs(p) else os.path.join(BASE_DIR, p)

    def _session(self, sid: str) -> dict:
        return self.sessions.setdefault(sid, {"misses": 0, "history": []})

    def summary(self, sid: str) -> str:
        return "\n".join(self._session(sid)["history"][-6:])

    def _audit(self, record: dict):
        os.makedirs(os.path.dirname(self.audit_path), exist_ok=True)
        with open(self.audit_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")

    def handle(self, session_id: str, text: str) -> dict:
        text = (text or "").strip()
        sess = self._session(session_id)
        hd = self.cfg["handoff"]
        result = {"reply": "", "mode": "", "handoff": False, "reason": "", "refs": []}

        def handoff(reply: str, reason: str):
            result.update(reply=reply, mode="handoff", handoff=True, reason=reason)

        if not text:
            handoff("您好，请问有什么可以帮您？", "empty")
        elif any(k in text for k in hd["keywords_user"]):
            handoff("好的，正在为您转接人工客服，请稍候。\n【会话摘要】\n" + (self.summary(session_id) or "（本轮开始）"), "user_request")
        elif any(k in text for k in hd["keywords_risk"]):
            handoff("涉及退款、赔偿或承诺类的问题，我需要转专员为您处理，已为您转接人工客服。", "risk")
        elif any(k in text for k in hd["keywords_emotion"]):
            handoff("非常抱歉给您带来不好的体验，已为您优先转接人工客服处理。", "emotion")
        else:
            hits = self.kb.search(text, self.cfg["retrieval"]["top_k"], self.cfg["retrieval"]["min_score"])
            if not hits:
                sess["misses"] += 1
                if sess["misses"] >= hd["max_misses"]:
                    handoff("这个问题我连续没能帮到您，已为您转接人工客服。\n【会话摘要】\n" + self.summary(session_id), "miss_limit")
                else:
                    result.update(reply="抱歉，这个问题我暂时回答不了。您可以换个说法再问我，或输入'人工'转接人工客服。", mode="miss", reason="no_hit")
            else:
                score, best = hits[0]
                result["refs"] = [{"id": h[1]["id"], "question": h[1]["question"], "score": h[0]} for h in hits]
                sess["misses"] = 0
                if best["emergency"]:
                    result.update(reply=best["answer"], mode="emergency", handoff=True, reason="emergency")
                elif best["handoff"]:
                    handoff(best["answer"], "kb_handoff")
                elif self.llm.enabled:
                    context = "\n\n".join(f"【资料{i+1}】{h[1]['answer']}（出处：{h[1]['source'] or '未标注'}）" for i, h in enumerate(hits))
                    try:
                        reply = self.llm.chat(SYSTEM_PROMPT, f"资料：\n{context}\n\n用户问题：{text}")
                        result.update(reply=reply, mode="llm")
                    except (urllib.error.URLError, TimeoutError, KeyError, json.JSONDecodeError) as e:
                        result.update(reply=best["answer"], mode="retrieval", reason="llm_fallback:" + type(e).__name__)
                else:
                    result.update(reply=best["answer"], mode="retrieval")

        sess["history"].append(f"用户：{text}")
        sess["history"].append(f"客服：{result['reply']}")
        self._audit({"ts": now_iso(), "session": session_id, "input": text,
                     "mode": result["mode"], "handoff": result["handoff"],
                     "reason": result["reason"], "refs": result["refs"], "reply": result["reply"]})
        return result


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "chat"
    engine = Engine()
    if cmd == "ask":
        q = " ".join(argv[2:]) or "怎么缴费"
        r = engine.handle("cli", q)
        print(json.dumps(r, ensure_ascii=False, indent=2))
    elif cmd == "chat":
        print("gasdesk 交互模式（输入 exit 退出，'人工'测试转人工）")
        while True:
            try:
                q = input("\n你> ").strip()
            except (EOFError, KeyboardInterrupt):
                break
            if q.lower() in ("exit", "quit"):
                break
            r = engine.handle("cli", q)
            print(f"客服[{r['mode']}]> {r['reply']}")
            if r["handoff"]:
                print(f"  ↳ 已转人工（{r['reason']}）")
    elif cmd == "serve":
        import webui
        webui.serve(engine)
    elif cmd == "selftest":
        import selftest
        return selftest.run()
    else:
        print(__doc__)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

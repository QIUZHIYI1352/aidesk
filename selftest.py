# -*- coding: utf-8 -*-
"""aidesk 离线自检：不联网、不依赖 LLM，验证检索与全部合规规则。

    python aidesk.py selftest
退出码 0 = 全过，1 = 有失败项。
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, BASE_DIR)

import aidesk  # noqa: E402


def run() -> int:
    tmp = tempfile.mkdtemp(prefix="aidesk-test-")
    passed, failed = [], []

    def check(name, cond):
        (passed if cond else failed).append(name)
        print(("  PASS " if cond else "  FAIL ") + name)

    try:
        cfg = aidesk.load_config(os.path.join(BASE_DIR, "config.example.json"))
        cfg["knowledge_path"] = os.path.join(BASE_DIR, "examples", "gas", "knowledge.csv")
        cfg["audit_path"] = os.path.join(tmp, "audit.jsonl")
        cfg["llm"]["enabled"] = False
        engine = aidesk.Engine(cfg)

        print("[知识库]")
        check("知识库条目 >= 8", len(engine.kb.items) >= 8)

        print("[检索]")
        r = engine.handle("t1", "如何缴纳燃气费")
        check("缴费问题命中且为检索模式", r["mode"] == "retrieval" and "缴费" in r["reply"])
        check("命中结果带引用", len(r["refs"]) >= 1)
        r = engine.handle("t1", "燃气过户怎么办理")
        check("过户问题命中", r["mode"] == "retrieval" and any("过户" in ref["question"] for ref in r["refs"]))

        print("[应急固定话术]")
        r = engine.handle("t2", "家里怀疑燃气泄漏怎么办")
        check("泄漏走 emergency 模式", r["mode"] == "emergency")
        check("应急答复含抢修电话且强制转人工", r["handoff"] and "抢修电话" in r["reply"])

        print("[转人工规则]")
        r = engine.handle("t3", "我要退款，你们赔我钱")
        check("风险关键词直接转人工", r["handoff"] and r["reason"] == "risk")
        r = engine.handle("t4", "转人工")
        check("用户主动要人工", r["handoff"] and r["reason"] == "user_request")
        check("转人工带会话摘要", "会话摘要" in r["reply"])
        r = engine.handle("t5", "你们这什么破系统，我要投诉")
        check("情绪/投诉触发转人工", r["handoff"] and r["reason"] == "emotion")

        print("[连续未命中]")
        engine.handle("t6", "量子计算机多少钱一台")
        r = engine.handle("t6", "母猪产后护理怎么做")
        check("连续两次未命中后转人工", r["handoff"] and r["reason"] == "miss_limit")

        print("[留痕]")
        check("审计文件已生成", os.path.isfile(engine.audit_path))
        with open(engine.audit_path, encoding="utf-8") as f:
            lines = [json.loads(x) for x in f if x.strip()]
        check("留痕条数 >= 8", len(lines) >= 8)
        check("留痕含时间戳与输入", all("ts" in x and "input" in x for x in lines))
        check("无 LLM 时全程未联网", all(x["mode"] != "llm" for x in lines))

        print("[摘要]")
        check("会话摘要可取", isinstance(engine.summary("t6"), str) and len(engine.summary("t6")) > 0)

        print("[物业示例知识库]")
        cfg2 = json.loads(json.dumps(cfg))
        cfg2["knowledge_path"] = os.path.join(BASE_DIR, "examples", "property", "knowledge.csv")
        engine2 = aidesk.Engine(cfg2)
        check("物业知识库条目 >= 8", len(engine2.kb.items) >= 8)
        r = engine2.handle("p1", "电梯困人怎么办")
        check("电梯困人走应急固定话术并转人工", r["mode"] == "emergency" and r["handoff"])
        r = engine2.handle("p1", "门禁卡丢了")
        check("物业常规问题命中", r["mode"] == "retrieval" and any("门禁" in ref["question"] for ref in r["refs"]))

    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n结果：{len(passed)} 通过，{len(failed)} 失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())

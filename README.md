# gasdesk · 零依赖的合规 AI 客服引擎

面向燃气 / 公用事业等本地服务场景的**开源 AI 客服引擎**：知识库检索 + 大模型合成 + GB/T 47746—2026 人机协同合规规则，**只用 Python 标准库，一个文件，拷走即用**。

适合谁：给本地商家做小程序/公众号的独立开发者、外包团队，以及想学习"企业级 RAG 客服怎么做合规"的同学。你负责部署，你的客户（燃气公司、物业、诊所……）负责出资料。

## 快速开始

```bash
git clone https://github.com/QIUZHIYI1352/gas-agent-service.git
cd gas-agent-service
python gasdesk.py selftest      # 离线自检：16 项，不联网、不装依赖
python gasdesk.py chat          # 交互式体验（纯检索模式，零成本）
python gasdesk.py serve         # 打开 http://127.0.0.1:8787 演示聊天页
```

试试这几句，看合规规则生效：`怎么缴费`（检索命中）、`怀疑燃气泄漏`（应急固定话术+强制转人工）、`我要退款`（风险问题拒答转人工）、连续问两个无关问题（未命中上限转人工）、`人工`（带会话摘要转接）。

要求：Python 3.10+。无需 pip install，无需 GPU，无需任何 key。

## 接入大模型（可选）

不配置时就是纯检索模式（直接返回知识库标准答案，离线可用）。配置后由 LLM 基于命中资料合成更自然的回答，资料没有的内容强制说"不知道"：

```bash
# 任选一家 OpenAI 兼容服务（DeepSeek/通义/智谱/Kimi 等）
export GASDESK_LLM_BASE_URL="https://api.deepseek.com/v1"
export GASDESK_LLM_API_KEY="你的key"
export GASDESK_LLM_MODEL="deepseek-chat"

# 或本地 Ollama（免 key，完全私有化）
export GASDESK_LLM_BASE_URL="http://localhost:11434/v1"
export GASDESK_LLM_MODEL="qwen2.5"
```

LLM 调用失败自动降级为检索答案，不会挂。配置也可写入 `config.json`（参考 `config.example.json`，该文件已被 gitignore）。

## 接入微信公众号

1. `python gasdesk.py serve` 跑在一台有公网的服务器上（`GASDESK_HOST=0.0.0.0 GASDESK_PORT=80`）；
2. 在 `config.json` 的 `wechat.token` 填入与公众号后台一致的 Token；
3. 公众号后台 → 开发 → 基本配置 → 服务器地址填 `http://你的域名/wechat`；
4. `GET /wechat` 完成签名校验，`POST /wechat` 自动应答文本消息，转人工时回复中附带会话摘要。

## 合规设计（逐条对标 GB/T 47746—2026）

| 国标要求 | 引擎实现 |
|---|---|
| 人工入口醒目、随时可转 | 任意时刻输入"人工/转人工"立即转接 |
| 复杂纠纷、资金争议及时转人工 | 赔偿/退款/承诺类关键词直接拒答并转人工 |
| 涉人身财产安全场景 | 应急条目只返回**固定话术原文**（不经 LLM 改写），并强制转人工跟进 |
| 人机切换传递完整交互记录 | 转人工自动生成最近 6 轮会话摘要 |
| 企业对 AI 回复负责 | 全量会话 JSONL 留痕（`state/audit.jsonl`），可导出审计 |
| 答不上不能硬答 | 未命中如实告知，连续 2 次未命中自动转人工 |

## 目录

| 路径 | 说明 |
|---|---|
| `gasdesk.py` | 引擎单文件：检索、合规规则、LLM 客户端、留痕、CLI |
| `webui.py` | 可选 Web 层：演示聊天页、`/chat` API、公众号回调 |
| `selftest.py` | 16 项离线自检（`python gasdesk.py selftest`） |
| `data/knowledge.csv` | 示例知识库（燃气场景 11 条，替换成你的即可） |
| `config.example.json` | 全部配置项与默认值 |
| `templates/` | 服务物料：合规自查清单、报价单、月报模板、知识库模板 |
| `docs/` | 背景调研（01 落地案例 / 02 用户与竞品 / 03 作战方案 / 04 架构与接入指南） |

## 已知边界

- 检索是 bigram 覆盖度打分，**不是语义向量**：同义改写较多的问法需要多写几条相似问题进知识库，或开启 LLM 模式提高容错。
- 会话状态在内存里，重启即清空（留痕是持久化的）。多实例部署需自行外置 session。
- `/wechat` 仅实现了文本消息；图片/语音消息与被动回复超时（5 秒）重试是下一步工作。
- `/audit` 演示接口无鉴权，公网部署请自行加访问控制或移除。
- 应急固定话术上线前必须由客户书面确认，示例数据（电话 0000-0000000 等）必须替换。

## 参与贡献

见 [CONTRIBUTING.md](CONTRIBUTING.md)。入门任务见 Issues 的 `good first issue`；也急需：同义问法扩写、企微/小程序接入、session 外置、检索算法改进。

## 免责声明

- 独立开源项目，与字节跳动、腾讯、阿里巴巴、DeepSeek 等提及的厂商**无任何隶属、授权或认可关系**，提及仅作兼容性说明。
- 合规功能为工程实践参考，整理自公开报道，**不构成法律意见**。
- 使用本项目对外提供服务时，请遵守《消费者权益保护法》《电子商务法》、GB/T 47746—2026 及所用模型平台的服务条款；AI 回复内容的法律责任由部署方承担。

## License

MIT（见 [LICENSE](LICENSE)）

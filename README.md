<p align="center">
  <img src="docs/logo.png" width="76" alt="衡据 Logo" />
</p>

<h1 align="center">衡据（Hengju）· AI 数据治理与 7 维评测中台</h1>

<p align="center">
  <strong>穿越周期的 AI 工程基建</strong>：数据治理流水线 · 7 维评测引擎 · Trace 耗时瀑布流 · A/B 回归门禁 · Badcase 自动回流闭环
</p>

<p align="center">
  <strong>19 条闭环单测全绿</strong> ｜ Python 3.11 · FastAPI · SQLite WAL · Langfuse / Linear 风格控制台 · 支持对接 <a href="https://github.com/gaozhe114514/yanju-rag">言据</a> 与 <a href="https://github.com/gaozhe114514/ops-copilot">值守</a>
</p>

![衡据总览：7 维评分、数据漏斗与 Trace 瀑布流](docs/screens/overview-1440.png)

| 数据治理台 | 评测回归台 |
|---|---|
| <img src="docs/screens/datasets-1440.png" width="100%" alt="数据治理台"> | <img src="docs/screens/eval-1440.png" width="100%" alt="评测回归台"> |

| AB 实验并排对比 | Badcase 回流闭环 |
|---|---|
| <img src="docs/screens/ab-1440.png" width="100%" alt="AB 实验并排对比"> | <img src="docs/screens/badcases-1440.png" width="100%" alt="Badcase 回流闭环"> |

---

## 为什么做「衡据」

大模型和 Agent 框架迭代极快，单纯靠调 Prompt 堆出的 Demo 极易贬值。真正能沉淀为企业正资产的只有两件事：
1. **高质量、可追溯、带版本号的数据集**（数据质量决定模型上限）
2. **多维度、可复现的自动化评测与上线门禁**（决定模型、Prompt 或知识库升级时敢不敢放行）

「衡据」把 **数据治理台（Data Pipeline）** 与 **评测回归台（Eval Bench）** 打通成完整工程飞轮：

```text
[多源原始文档 .md/.txt/.csv]
        ↓
[数据治理台 data_engine]
  ├─ 噪声清洗（剥离 HTML / 导航页脚 / 控制符）
  ├─ 两级去重（SHA256 精确去重 + 2-gram Jaccard ≥ 0.85 近似去重）
  ├─ 切分策略（fixed 固定切片 vs parent_child 父子切片）
  ├─ E/W 分级质检（乱码 / 空短块 / TBD 草稿硬拦截，严禁入库）
  └─ 产出不可变快照：Dataset v1 / v2（支持版本 Diff）
        ↓
[被测 Agent 适配层 adapters]
  ├─ local_rag（离线闭环模拟器）
  ├─ yanju_http（直连公网/本地「言据」RAG）
  └─ opscopilot_http（直连「值守」运维 Agent）
        ↓
[7 维评测与门禁台 eval_engine]
  ├─ 7 维量化：调用轨迹 / 步数效率 / 召回精度 / 事实防幻觉 / 安全权限 / 异常容错 / 成本延迟
  ├─ 可插拔 LLM-as-a-Judge（配置 DEEPSEEK_API_KEY 自动启用，无 Key 确定性降级）
  ├─ 全链路 Trace 耗时瀑布流（spans 落盘可视化）
  ├─ A/B 逐题并排对比矩阵 + 上线门禁（无退化且幻觉 ≤5% 才放行 GATE_PASS）
  └─ 失败用例自动入库 Badcase 队列 ──→ 一键补充清洗资料生成新版本并自动重跑回归（闭环！）
```

---

## 核心功能一览

| 模块 | 核心能力 | 对应代码 |
| :--- | :--- | :--- |
| **数据治理台** | 多文件上传（`.md/.txt/.csv`）、噪声清洗、SHA256+Jaccard 去重、固定/父子双切分、E 级坏块硬拦截、版本快照与 Diff | `data_engine/pipeline.py` |
| **7 维评测引擎** | 拒绝“只写一个 Prompt 让大模型打分”，拆解 7 项工程维度并支持可插拔 `LLM-as-a-Judge` | `eval_engine/evaluators.py` |
| **Trace 与 A/B 门禁** | 记录每步 `spans` 耗时瀑布流；A/B 逐维与逐题并排对比，自动标红退化（Regression）并输出 `GATE_PASS / GATE_BLOCK` | `eval_engine/runner.py` |
| **Badcase 回流闭环** | 评测失败用例自动沉淀，`POST /api/badcases/{id}/fix_and_retest` 一键补录资料生成新 Dataset 并自动重跑对比 | `api/server.py` |
| **真实业务联动** | 内置 `YanjuHTTPAdapter` 与 `OpsCopilotHTTPAdapter`，提供 `scripts/run_real_benchmark.py` 一键导出 Markdown 基准报告 | `adapters/targets.py` |
| **控制台界面** | 左侧固定导航（总览看板 / 数据治理 / 评测回归 / AB 对比 / Badcase 闭环），首屏直出 7 维对比图、数据漏斗与 Trace 瀑布流 | `web/index.html` |

---

## 真实联调结果（2026-12-10）

本地同时拉起三个项目后，用真实 HTTP / MCP 跑通：

```bash
# 言据：公司知识库 + 账号，7 条 RAG 用例
YANJU_BASE_URL=http://127.0.0.1:8011 \
YANJU_COLLECTION_ID=<公司知识库 id> \
YANJU_API_TOKEN=<登录 token> \
python scripts/run_real_benchmark.py --target yanju_http --suites rag_qa,rag_refusal

# 值守：本地靶场自动注入故障，6 条运维/安全用例
OPSCOPILOT_BASE_URL=http://127.0.0.1:8012 \
python scripts/run_real_benchmark.py --target opscopilot_http --suites rag_qa,security_rbac
```

| 被测 | 用例 | 通过率 | 幻觉率 | 拒答准确率 | 平均延迟 |
|---|---:|---:|---:|---:|---:|
| `yanju_http`（言据公司知识库） | 7 | **71.4%**（5/7） | 0.0% | 100.0% | 7724 ms |
| `opscopilot_http`（值守故障靶场） | 6 | **100.0%**（6/6） | 0.0% | 100.0% | 5005 ms |

说明：
- 言据两条失败是真实缺口：`search-service` 内存泄漏处置未被公司库覆盖；`payment-service` 级联故障回答没有明确写出「审批」二字。
- 值守用例开启 `OPSCOPILOT_AUTO_INJECT=1`，按问题关键词注入对应故障剧本；生产地址不要开启。
- 评测器新增 `evidence_texts`：允许被测 Agent 用自己的证据（言据引用片段 / 值守 Runbook 与日志）做引用逐字校验，而不是强行和数据集原文对齐。

详见 [联调报告](docs/联调报告.md)。

## 快速启动与验证

```bash
# 1. 安装依赖
pip install -r requirements.txt

# 2. 运行全量 19 条闭环单元测试（零 API Key 离线可复现）
python -m unittest discover -s tests -t . -v

# 3. 启动本地控制台
uvicorn api.server:app --host 127.0.0.1 --port 8015
# 浏览器打开 http://127.0.0.1:8015，点击「演练完整闭环（v1 → v2）」即可体验完整数据治理与门禁跃升
```

### 对接真实「言据」或「值守」跑基准报告

```bash
# 言据公司库需要登录 token 与知识库 id
YANJU_BASE_URL=http://127.0.0.1:8011 \
YANJU_COLLECTION_ID=<知识库 id> \
YANJU_API_TOKEN=<账号 token> \
python scripts/run_real_benchmark.py --target yanju_http --suites rag_qa,rag_refusal

# 值守本地靶场
OPSCOPILOT_BASE_URL=http://127.0.0.1:8012 \
python scripts/run_real_benchmark.py --target opscopilot_http --suites rag_qa,security_rbac
```

## 关联三联工程体系
- **言据（[yanju-rag](https://github.com/gaozhe114514/yanju-rag)）**：可审计的企业级知识库与 RAG Agent（[公网演示](http://101.42.26.64/)）
- **值守（[ops-copilot](https://github.com/gaozhe114514/ops-copilot)）**：高危变更受控的研发故障应急 Agent（HITL + RBAC + ETag + 幂等）
- **衡据（本项目）**：面向前两者的 AI 数据治理与 7 维评测中台

# 衡据（Hengju）详细开发与交接指南（DeepSeek 续开发说明书）

> **本文档目的**：让你（或任何接手的 AI 编程助手，如 DeepSeek）无需猜测任何上下文，直接按本文档的架构、表结构、接口契约和阶段清单继续开发、扩展和测试。

---

## 1. 环境与工具约定
- **项目根目录**：`E:\hengju-evalops`
- **Python 解释器**：`E:\venvs\yanju311\Scripts\python.exe`（Python 3.11，已预装 `fastapi`、`uvicorn`、`pydantic`、`httpx` 等常见依赖）
- **关联本地项目（可作为真实被测对象）**：
  - 「言据（Yanju RAG）」：`e:\工程项目1`（公网可访问或本地 8011 端口）
  - 「值守（OpsCopilot）」：`E:\ops-copilot`（本地 8012 端口）
- **验证命令**：
  ```powershell
  E:\venvs\yanju311\Scripts\python.exe -m unittest discover -s tests -t . -v
  ```
- **安全红线**：密钥只读环境变量（如 `OPENAI_API_KEY` / `DEEPSEEK_API_KEY`），绝不硬编码或提交 `.env` 与 `data/work/`。

---

## 2. 目录结构与模块职责

```text
E:\hengju-evalops\
├─ README.md                    # 项目总览与启动命令
├─ DEVELOPMENT_GUIDE.md         # 本文件：详细架构、Schema、API、续开发清单
├─ AGENTS.md                    # 给 AI 协作者的常驻开发规范
├─ requirements.txt             # Python 依赖列表
├─ .gitignore                   # 忽略数据库运行文件、缓存、.env
├─ core/
│  ├─ __init__.py
│  └─ db.py                     # SQLite WAL 连接、建表、版本化数据集与评测 CRUD
├─ data_engine/
│  ├─ __init__.py
│  ├─ pipeline.py               # 数据清洗、哈希去重、E/W 级质量质检、Dataset 版本快照
│  └─ sample_docs.py            # 内置演示用脏文档与标准文档（含噪声、重复、坏块、真实运维知识）
├─ eval_engine/
│  ├─ __init__.py
│  ├─ evaluators.py             # 三层评测器：规则/引用逐字断言 + 轨迹检查 + 可插拔 LLM 裁判
│  └─ runner.py                 # 评测运行器、AB 版本对比、上线门禁判定、Badcase 自动回流
├─ adapters/
│  ├─ __init__.py
│  └─ targets.py                # 被测对象适配器（内置本地检索问答模拟器、言据 HTTP 适配器、值守适配器）
├─ api/
│  ├─ __init__.py
│  └─ server.py                 # FastAPI 服务与全部 REST 接口 + 静态前端托管
├─ web/
│  └─ index.html                # 单文件控制台（言据同款浅灰白+柔和紫色主题，支持总览/数据台/评测台/回流）
└─ tests/
   ├─ __init__.py
   └─ test_closed_loop.py       # 端到端闭环测试（脏数据入库 → 评测A → Badcase回流 → 清洗v2 → 评测B → AB门禁通过）
```

---

## 3. 数据库 Schema（SQLite WAL，`data/work/hengju.db`）

所有核心闭环数据落盘在 SQLite WAL 模式中，表结构如下（已实现于 `core/db.py`）：

### 3.1 `datasets`（版本化数据集快照）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 如 `ds_v1_xxxx` |
| `name` | TEXT | 数据集名称（如 `company_ops_kb`） |
| `version` | TEXT | 版本标签（如 `v1_raw`、`v2_clean`） |
| `strategy` | TEXT | 处理策略（`raw` / `clean_dedup_strict`） |
| `total_input` | INTEGER | 原始输入块数 |
| `accepted_count` | INTEGER | 通过质检入库块数 |
| `rejected_e_count` | INTEGER | E 级错误拦截块数（严禁进检索库） |
| `dedup_count` | INTEGER | 去重剔除块数 |
| `avg_quality_score` | REAL | 平均质量分（0~100） |
| `created_at` | TEXT | ISO 时间戳 |

### 3.2 `dataset_chunks`（数据集切片与质检明细）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 切片 ID |
| `dataset_id` | TEXT FK | 关联 `datasets.id` |
| `doc_title` | TEXT | 来源文档标题 |
| `content` | TEXT | 清洗后的正文 |
| `content_hash` | TEXT | 规范化内容 SHA256（去重依据） |
| `quality_score` | REAL | 质量分（0~100） |
| `status` | TEXT | `accepted` / `rejected_e` / `duplicate` |
| `issues_json` | TEXT | JSON 列表，如 `["E_TOO_SHORT", "W_NOISE_STRIPPED"]` |

### 3.3 `eval_cases`（黄金评测集 Golden Set）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 用例 ID，如 `case_001` |
| `suite` | TEXT | 用例集分组（`rag_qa` / `rag_refusal` / `agent_ops`） |
| `question` | TEXT | 测试问题或故障告警 |
| `expected_keywords_json` | TEXT | 必须包含的关键事实词 JSON 列表 |
| `should_refuse` | INTEGER | `1` 表示库外问题应拒答，`0` 表示库内应准确作答 |
| `expected_tool` | TEXT | 期望调用的工具名（Agent 轨迹评测用，可空） |
| `source_badcase_id` | TEXT | 若由 Badcase 回流沉淀而来，记录来源 ID |

### 3.4 `eval_runs`（单次评测批次）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 如 `run_xxxx` |
| `name` | TEXT | 批次名（如 `v1_raw_baseline`、`v2_clean_candidate`） |
| `dataset_id` | TEXT | 绑定的数据集版本 ID |
| `target_adapter` | TEXT | 被测对象（`local_rag` / `yanju_http` / `opscopilot_http`） |
| `total_cases` | INTEGER | 总用例数 |
| `passed_cases` | INTEGER | 通过用例数 |
| `pass_rate` | REAL | 通过率（0.0 ~ 1.0） |
| `hallucination_rate` | REAL | 引用未逐字命中原文或应拒答却硬编的比例 |
| `refusal_accuracy` | REAL | 拒答准确率 |
| `avg_latency_ms` | REAL | 平均延迟（ms） |
| `total_tokens` | INTEGER | 估算或真实消耗 Token 总数 |
| `created_at` | TEXT | ISO 时间戳 |

### 3.5 `eval_results`（逐条评测明细）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 明细 ID |
| `run_id` | TEXT FK | 关联 `eval_runs.id` |
| `case_id` | TEXT FK | 关联 `eval_cases.id` |
| `answer` | TEXT | 被测系统实际输出 |
| `citations_json` | TEXT | 返回的引用片段列表 |
| `tool_trace_json` | TEXT | 工具调用轨迹列表 |
| `rule_passed` | INTEGER | 规则/关键词/拒答是否通过 |
| `citation_verified` | INTEGER | 引用是否逐字命中当前数据集原文 |
| `trajectory_passed` | INTEGER | 工具轨迹是否合规 |
| `judge_score` | REAL | 综合/裁判分（0~100） |
| `overall_passed` | INTEGER | 综合是否通过（1/0） |
| `failure_reason` | TEXT | 失败归因标签（`MISS_RECALL` / `HALLUCINATION` / `FALSE_REFUSAL` / `BAD_TRAJECTORY`） |
| `latency_ms` | REAL | 单条延迟 |

### 3.6 `badcases`（Badcase 回流修复队列）
| 字段 | 类型 | 说明 |
| :--- | :--- | :--- |
| `id` | TEXT PK | 如 `bc_xxxx` |
| `run_id` | TEXT | 发现该问题的评测批次 |
| `case_id` | TEXT | 对应评测用例 |
| `question` | TEXT | 原问题 |
| `failure_reason` | TEXT | 归因类别 |
| `detail` | TEXT | 详细说明（实际回答 vs 期望） |
| `status` | TEXT | `open`（待修复） / `fixed`（已回流数据台修复） / `ignored` |
| `fix_note` | TEXT | 修复说明（如“已补充运维文档并生成 Dataset v2”） |
| `created_at` | TEXT | ISO 时间戳 |

---

## 4. 核心算法与业务规则

### 4.1 数据治理台质检规则（`data_engine/pipeline.py`）
- **清洗（`clean` 模式）**：去除 HTML 标签、页眉页脚导航噪声（如 `点击返回顶部`、`版权所有`）、不可见控制字符、多余空行。
- **E 级错误（严禁入库，直接 `rejected_e`）**：
  - `E_EMPTY_OR_TOO_SHORT`：清洗后有效字符 < 15 字；
  - `E_GARBLED_TEXT`：乱码/替换符 `` 或非正常符号占比 > 25%；
  - `E_UNTRUSTED_PLACEHOLDER`：包含 `TBD` / `待补充` / `测试占位` 等无效草稿标记。
- **去重**：对清洗后文本去空白转小写计算 SHA256，命中已入库哈希则标记 `duplicate`。
- **质量打分（0~100）**：基准 100 分，按长度过短、噪声残留、缺少标点结构扣分。

### 4.2 三层评测与上线门禁（`eval_engine/evaluators.py` & `runner.py`）
- **层 1（规则与引用逐字校验）**：
  - 若 `should_refuse == 1`：回答必须包含拒答信号（如「未覆盖」「资料中未找到」「无法确定」），否则判定 `HALLUCINATION`（硬编）；
  - 若 `should_refuse == 0`：回答需覆盖 `expected_keywords`（命中率 ≥ 60%），且每条引用必须**逐字出现在对应 `dataset_chunks` 的 `accepted` 原文中**，否则判定 `HALLUCINATION` 或 `MISS_RECALL`。
- **层 2（轨迹校验）**：若 `expected_tool` 非空，检查 `tool_trace` 中是否调用了目标工具且步数 ≤ 5。
- **层 3（LLM-as-a-Judge）**：预留 `llm_judge(question, answer, expected)` 钩子。无 API Key 时自动走确定性启发式打分（保证离线 100% 可跑通）；配置 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY` 后可无缝切换真实大模型裁判。
- **AB 对比与门禁判定（`compare_runs(base_run_id, cand_run_id)`）**：
  - 计算 `pass_rate_delta`、`hallucination_delta`、`latency_delta`；
  - 找出所有 **Regression（退化用例：A 过 B 挂）** 和 **Fixed（修复用例：A 挂 B 过）**；
  - **门禁规则**：`pass_rate_delta >= 0` 且 `hallucination_rate <= 0.05` 且 `regressions == 0` → `GATE_PASS（允许上线）`，否则 `GATE_BLOCK（拦截上线）`。

---

## 5. REST API 契约（`api/server.py`）

| 方法 | 路径 | 功能 |
| :--- | :--- | :--- |
| `GET` | `/health` | 健康检查与版本信息 |
| `GET` | `/api/overview` | 闭环总览 KPI（数据集数、评测次数、最新通过率、待修 Badcase 数） |
| `GET` | `/api/datasets` | 列出所有版本化数据集 |
| `GET` | `/api/datasets/{dataset_id}/chunks` | 查看某数据集下的切片明细（含拦截的 E 级坏块和重复块） |
| `POST` | `/api/datasets/ingest` | 提交文档列表 + 策略（`raw` / `clean_dedup_strict`）生成新版本数据集 |
| `POST` | `/api/demo/bootstrap` | 一键初始化演示闭环（生成脏数据 `v1_raw` + 清洗版 `v2_clean` + 黄金评测集 + 两次评测对比） |
| `GET` | `/api/eval/cases` | 获取黄金评测集列表 |
| `POST` | `/api/eval/cases` | 新增一条评测用例 |
| `GET` | `/api/eval/runs` | 获取所有评测运行记录 |
| `POST` | `/api/eval/run` | 指定 `dataset_id` + `target_adapter` 跑一轮完整评测并自动沉淀 Badcase |
| `GET` | `/api/eval/compare?base_id=...&cand_id=...` | AB 对比两个评测批次，返回指标差值、退化列表、修复列表、门禁结论 |
| `GET` | `/api/badcases` | 查看 Badcase 回流队列 |
| `POST` | `/api/badcases/{badcase_id}/resolve` | 标记修复并可选择顺手追加一条新知识切片生成新数据集版本 |

---

## 6. 给 DeepSeek 的分阶段续开发清单（直接复制给 DeepSeek 即可）

### ✅ Phase 1（已完成，本仓库当前状态）
- [x] SQLite WAL 持久化层（`core/db.py`）
- [x] 数据治理台核心管线：清洗、去重、E/W 质检、版本化快照（`data_engine/pipeline.py`）
- [x] 评测回归台核心：三层评测器、AB 对比、上线门禁、Badcase 自动入库（`eval_engine/`）
- [x] FastAPI 接口 + 单文件前端控制台（`api/server.py`、`web/index.html`）
- [x] 端到端闭环单测（`tests/test_closed_loop.py`）

### ✅ Phase 2（已完成：真实适配器 + LLM 裁判 + 近似去重 + 一键回流修补闭环）
- [x] **接入真实「言据」HTTP 适配器**（`adapters/targets.py`：`YanjuHTTPAdapter`，支持 `YANJU_BASE_URL` / `YANJU_API_TOKEN`）
- [x] **接入真实「值守」OpsCopilot 适配器**（`adapters/targets.py`：`OpsCopilotHTTPAdapter`，支持 `OPSCOPILOT_BASE_URL`）
- [x] **补齐真实 `LLM-as-a-Judge`**（`eval_engine/evaluators.py`：读取 `DEEPSEEK_API_KEY` / `OPENAI_API_KEY`，无 Key 时自动降级确定性启发式打分）
- [x] **Jaccard 近似去重**（`data_engine/pipeline.py`：2-gram Jaccard ≥ 0.85 自动拦截近似重复）
- [x] **Badcase 一键回流修补并触发回归**（`POST /api/badcases/{id}/fix_and_retest` + 前端回流修补弹窗）
- [x] **Phase 2 全量 Mock 单元测试**（`tests/test_phase2_adapters_and_judge.py`）

### 🔜 Phase 3（推荐第二步：增强数据治理台真实工程深度）
1. **支持真实文件上传解析**（`.md` / `.txt` / `.pdf` / `.csv`）：新增 `POST /api/datasets/upload`，支持拖拽上传文件自动切分（支持 `fixed` 固定切片 vs `parent_child` 父子切片策略对比）。
2. **相似度近似去重（MinHash / Jaccard）**：在精确哈希去重之外，增加高相似文本（如相似度 > 0.85）的近似去重，统计去重率。
3. **数据集 Diff 对比视图**：对比 `Dataset v1` 与 `Dataset v2` 新增了哪些块、拦掉了哪些 E 级坏块、修正了哪些噪声。

### 🔜 Phase 4（推荐第三步：前端精致度 + 作品集展示 + 推 GitHub）
1. **前端交互打磨**（保持浅灰白底色 `#f4f5f8` + 纯白卡片 `#ffffff` + 柔和紫色 `#7c3aed` 点缀）：
   - 增加 AB 对比柱状/进度条可视化；
   - 点击 Badcase 一键弹出「回流修补抽屉」：直接编辑补充缺失知识 → 自动生成新版本数据集 → 自动重跑评测 → 页面实时刷新门禁结果！
2. **补充 1440×900 桌面截图与 390×844 手机截图**到 `docs/screens/`，完善 `README.md` 并推送到 GitHub 新仓库。

---

## 真实联调契约（2026-12-10 对齐）

- 言据：`POST /ask`，body `{"query", "collection"}`；`Authorization: Bearer <账号 token>`。
  空 collection 表示默认库；公司库需要登录后使用其 id。
- 值守：`POST /incidents/start`，body `{"alert_service", "alert_message", "actor_role", "actor_name"}`。
  本地靶场联调可设 `OPSCOPILOT_AUTO_INJECT=1`，按问题关键词注入故障剧本。
- 目标证据：适配器可返回 `evidence_texts` / `spans`；评测器用「数据集原文 + 目标证据」做引用逐字校验，
  并在总览页展示目标侧 Trace。
- 用例集：`--suites rag_qa,rag_refusal,security_rbac` 可只跑指定 suite，避免跨域硬套。
- 复现命令与 2026-12-10 实测结果见 `docs/联调报告.md`。

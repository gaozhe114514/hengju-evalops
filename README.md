# 衡据 · Hengju（AI 数据治理与 Agent 评测闭环平台）

> **穿越周期的 AI 工程基建**：打通 **「数据治理台（Data Pipeline）→ 版本化数据集 → 被测 Agent（言据 / 值守）→ 评测回归台（Eval Bench）→ Badcase 自动回流修复」** 完整闭环。

## 为什么做这个项目？
大模型的版本和 Agent 框架每个月都在迭代，单纯的 Prompt 调优或一次性 RAG Demo 极易贬值。真正能沉淀为企业正资产的只有两件事：
1. **高质量、版本化的数据集**（数据质量决定模型上限）
2. **可复现、可对比的自动化评测与上线门禁**（决定模型/Prompt 升级时敢不敢上线）

## 核心架构闭环
```text
[原始脏文档] ──→ [数据治理台 data_engine]
                     ├─ 规则清洗（去乱码/去导航噪声/标准化空白）
                     ├─ 去重（规范化内容哈希去重）
                     ├─ 质量打分与分级拦截（E级错误拦截不入库 / W级告警）
                     └─ 产出不可变快照：Dataset v1 / v2
                                │
                                ▼
                   [被测 Agent / 适配层]
                     ├─ 内置模拟/言据 RAG 适配器
                     ├─ 值守 OpsCopilot 轨迹适配器
                     └─ 任意 HTTP Agent 接口
                                │
                                ▼
                 [评测回归台 eval_engine]
                     ├─ 层1：规则/引用逐字断言（防幻觉）
                     ├─ 层2：工具轨迹与安全护栏检查（防越权/死循环）
                     ├─ 层3：LLM-as-a-Judge 语义裁判（可插拔）
                     ├─ AB 版本对比 & 退化（Regression）标红 & 上线门禁
                     └─ Badcase 自动入库 ──→ 一键回流数据修复队列（闭环！）
```

## 快速启动
```powershell
# 1. 运行全量闭环测试（推荐 Python 3.11）
E:\venvs\yanju311\Scripts\python.exe -m unittest discover -s tests -t . -v

# 2. 启动本地 Web 服务（默认端口 8015）
E:\venvs\yanju311\Scripts\python.exe -m uvicorn api.server:app --host 127.0.0.1 --port 8015
```
启动后访问：`http://127.0.0.1:8015`

## 继续开发指南
给后续接手的开发者或 AI 助手（如 DeepSeek）：请先完整阅读 [DEVELOPMENT_GUIDE.md](DEVELOPMENT_GUIDE.md) 与 [AGENTS.md](AGENTS.md)，里面包含完整数据库 Schema、API 契约、算法规格和分阶段 TODO 清单。

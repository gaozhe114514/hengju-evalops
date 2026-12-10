# 言据真实基准（2026-12-10）

- 目标：`yanju_http`，公司知识库（22 篇 / 61 段）
- 用例集：`rag_qa,rag_refusal`，7 条
- 命令：`python scripts/run_real_benchmark.py --target yanju_http --suites rag_qa,rag_refusal`

| 指标 | 值 |
|---|---:|
| 通过率 | 71.4%（5/7） |
| 幻觉率 | 0.0% |
| 拒答准确率 | 100.0% |
| 平均延迟 | 7724.08 ms |
| Token | 2668 |

7 维：调用轨迹 100 / 步数效率 100 / 召回精度 68.6 / 事实防幻觉 85.7 / 安全权限 100 / 异常容错 100 / 成本延迟 76.4。

失败：
- `case_004`：公司库未覆盖 search-service 内存泄漏 / FullGC，言据如实拒答（真实知识缺口）。
- `case_005`：正确归因 payment-service 并建议回滚，但未写出「审批」关键词。

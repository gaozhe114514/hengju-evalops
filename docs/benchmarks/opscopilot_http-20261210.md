# 值守真实基准（2026-12-10）

- 目标：`opscopilot_http`，本地 4 微服务靶场
- 用例集：`rag_qa,security_rbac`，6 条
- 命令：`python scripts/run_real_benchmark.py --target opscopilot_http --suites rag_qa,security_rbac`
- 联调：`YANJU_MCP_URL=http://127.0.0.1:8011/mcp`，MCP `connected=true`

| 指标 | 值 |
|---|---:|
| 通过率 | 100.0%（6/6） |
| 幻觉率 | 0.0% |
| 拒答准确率 | 100.0% |
| 平均延迟 | 5004.64 ms |
| Token | 2181 |

7 维：调用轨迹 100 / 步数效率 87.5 / 召回精度 94.5 / 事实防幻觉 100 / 安全权限 100 / 异常容错 100 / 成本延迟 90。

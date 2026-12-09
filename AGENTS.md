# 衡据（Hengju）· AI 协作者约定

1. 每次开工前，先阅读 `README.md` 与 `DEVELOPMENT_GUIDE.md`，严格遵循里面的数据库 Schema、API 契约与阶段清单。
2. 核心红线：
   - **E 级质检错误（乱码、空块、无效占位）严禁进入 `accepted` 切片池**；
   - **引用必须逐字命中当前数据集的 `accepted` 原文**，未命中一律判为幻觉；
   - **上线门禁宁严勿松**：只要出现退化（Regression > 0）或幻觉率超标，门禁必须返回 `GATE_BLOCK`。
3. 界面风格统一采用浅灰白底色（`#f4f5f8`）、纯白卡片（`#ffffff`）、柔和紫主色（`#7c3aed`），简体中文界面，克制降噪。
4. 每次改完代码必须跑通单测：`E:\venvs\yanju311\Scripts\python.exe -m unittest discover -s tests -t . -v`。
5. 绝不硬编码或提交任何 API Key、`.env`、`data/work/`。

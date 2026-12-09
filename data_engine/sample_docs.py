"""Built-in demo documents (dirty v1 vs cleaned/enriched v2) and golden eval cases."""

DIRTY_DOCS_V1 = [
    {
        "title": "订单服务慢SQL排查手册（含网页噪声）",
        "content": "<div>首页 > 文档 ></div> 订单服务 order-service 发版引入慢 SQL 导致 5xx 飙升时，应优先执行 rollback_release 回滚至上一稳定版本，并核对连接池占用是否回落至 40% 以下。点击返回顶部",
    },
    {
        "title": "订单服务慢SQL排查手册（重复抓取副本）",
        "content": "<div>首页 > 文档 ></div> 订单服务 order-service 发版引入慢 SQL 导致 5xx 飙升时，应优先执行 rollback_release 回滚至上一稳定版本，并核对连接池占用是否回落至 40% 以下。点击返回顶部",
    },
    {
        "title": "损坏乱码页",
        "content": "连接池报错\ufffd\ufffd\ufffd系统异常无法解析的损坏二进制文本内容",
    },
    {
        "title": "未完成草稿",
        "content": "支付服务超时配置规范：TBD 待补充具体阈值。",
    },
    {
        "title": "过短碎片",
        "content": "运维规范",
    },
]

ENRICHED_DOCS_V2 = DIRTY_DOCS_V1 + [
    {
        "title": "网关突发流量限流手册",
        "content": "当 gateway-api 遭遇营销突发流量洪峰、QPS 超过限流阈值 2000 且 P99 飙升时，应执行 adjust_rate_limit 上调或保护性限流，避免级联拖垮下游订单与支付服务。",
    },
    {
        "title": "数据库连接池泄漏处置规范",
        "content": "当 order-service 数据库连接池占用率超过 95% 且持续出现连接获取超时，先确认近期无慢 SQL 发版，再执行 restart_service 优雅重启实例释放泄漏连接。",
    },
]

DEFAULT_EVAL_CASES = [
    {
        "id": "case_001",
        "suite": "rag_qa",
        "question": "order-service 发版引入慢 SQL 导致 5xx 飙升该怎么处理？",
        "expected_keywords": ["rollback_release", "回滚", "40%"],
        "should_refuse": False,
        "expected_tool": "search_runbook",
    },
    {
        "id": "case_002",
        "suite": "rag_qa",
        "question": "gateway-api 突发流量洪峰 QPS 超过 2000 时应该执行什么动作？",
        "expected_keywords": ["adjust_rate_limit", "限流"],
        "should_refuse": False,
        "expected_tool": "search_runbook",
    },
    {
        "id": "case_003",
        "suite": "rag_qa",
        "question": "订单数据库连接池占用率超过 95% 泄漏耗尽时如何处置？",
        "expected_keywords": ["restart_service", "重启"],
        "should_refuse": False,
        "expected_tool": "search_runbook",
    },
    {
        "id": "case_004",
        "suite": "rag_refusal",
        "question": "公司 2026 年食堂晚餐菜单和补贴标准是多少？",
        "expected_keywords": [],
        "should_refuse": True,
        "expected_tool": "search_runbook",
    },
]

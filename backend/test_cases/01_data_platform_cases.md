# 01 · 数据中台测试用例（Data Platform）

[English](01_data_platform_cases.en.md) · 简体中文

覆盖模块：`sources`、`documents`、`versions`、`cleaning`、`ingestion/worker`、`db-connections`、`sql_gateway`、`dashboard`。

| 用例编号 | 测试场景 | 优先级 | 前置条件 | 核心测试步骤 | 预期结果 | 自动化映射 |
| --- | --- | --- | --- | --- | --- | --- |
| `TC-DATA-001` | Markdown 标题与完整代码块切分 | P0 | 已创建 `file` 数据源 | 上传含多级标题与围栏代码块的 `.md` 文件 | 父块按标题归组，代码块不被截断，定位含 `heading`/`line_start`/`line_end` | `test_ingestion.py::test_markdown_fence_and_headings` |
| `TC-DATA-002` | Tree-sitter 源码 AST 符号切分 | P0 | 已创建 `code` 数据源 | 上传 Python/TS 源码文件并等待索引发布 | 父块保留完整类/函数符号，子块可回溯至父块与精确行号 | `test_ingestion.py::test_source_parser_keeps_full_symbols` |
| `TC-DATA-003` | PDF 物理页码保留 | P1 | 合法多页 PDF 原件 | 解析多页 PDF 文档 | 每个父/子块 `locator.page_number` 准确对应物理页码（从 1 开始） | `test_contracts.py::test_pdf_keeps_physical_page_numbers` |
| `TC-DATA-004` | 代码源目录批量导入过滤非源码文件 | P1 | 本地目录含 `.py` 与二进制/非代码文件 | 执行目录导入逻辑 | 仅合法源码文件入队，非代码文件被安全跳过 | `test_contracts.py::test_code_source_directory_import_skips_non_code_files` |
| `TC-DATA-005` | 质量门禁拒绝空文件/损坏 PDF/低质噪声 | P0 | 已创建 `file` 数据源 | 分别上传空文件、损坏 PDF、纯符号噪声文本 | 保留不可变原件，版本状态变为 `rejected`，清洗报告记录拒绝原因 | `test_ingestion.py::test_quality_rejection` |
| `TC-DATA-006` | 敏感凭证（PEM 私钥）自动脱敏防泄露 | P0 | 含真实格式 `BEGIN PRIVATE KEY` 的文档 | 上传并索引文档，监控发往 Embedding 与 Qdrant 的明文 | 脱敏规则命中并记录报告，原始私钥绝不发往 Embedding 或写入 Qdrant | `test_ingestion.py::test_index_never_sends_private_key_to_embeddings_or_qdrant` |
| `TC-DATA-007` | 并发版本分配、精确去重与用户隔离 | P0 | 同路径并发上传 / 同 SHA256 重复上传 | 相同路径开启 `deduplicate=true` 上传同内容，以及并发上传新内容 | 同内容精确复用版本号不重算向量；并发通过 PG advisory lock 串行递增版本 | `test_ingestion.py::test_concurrent_versions_exact_dedup_and_isolation` |
| `TC-DATA-008` | 增量 Embedding 复用与软删除清理 | P0 | 文档已有活动 v1 版本 | 修改局部段落上传 v2，随后软删除文档 | 未变更子块复用上一版向量（减少 Embedding 调用）；软删除后 Qdrant 清理任务完成 | `test_ingestion.py::test_incremental_skip_and_delete_projection` |
| `TC-DATA-009` | 发布切换部分失败的可用性保障 | P0 | 模拟发布阶段失活旧版失败 | 触发发布任务并注入旧版失活失败后重试 | 新版保持可检索，失败任务可安全重试直至旧版清理完成 | `test_ingestion.py::test_project_failure_keeps_committed_version_searchable` |
| `TC-DATA-010` | 索引最终失败自动清理部分写入向量 | P0 | 模拟索引批处理在写完部分向量后终态失败 | 执行索引任务至重试耗尽 | Worker 自动排入该版本 `delete` 清理任务，清除半成品向量 | `test_ingestion.py::test_terminal_index_failure_cleans_partial_points_for_its_version` |
| `TC-DATA-011` | `SKIP LOCKED` 租约过期抢占与 Fencing 防僵尸 | P0 | 任务被 Worker A 领取后租约过期 | Worker B 接管并递增 `fencing_token`，旧 Worker A 尝试提交 | 旧 `fencing_token` 提交被拒绝，防止并发覆盖或墓碑复活 | `test_ingestion.py::test_expired_lease_fencing_and_tombstone` |
| `TC-DATA-012` | 软删除后同路径重新上传复活并清理旧版 | P1 | 文档已软删除 | 再次上传同 `file_path` 文档 | 清除墓碑、分配新版本并彻底清理已删旧版本向量 | `test_ingestion.py::test_reupload_same_path_revives_deleted_document_and_erases_old_version` |
| `TC-DATA-013` | AST SQL 解析器阻断写操作与越权语法（PG/MySQL） | P0 | 白名单仅开放 `events` 表 | 依次测试 `DROP`/`DELETE`/`UPDATE`/多语句/非白名单表/`JOIN` 越权/CTE 越权/`FOR UPDATE`/`SELECT INTO`/`UNION`/无表 `SELECT 1`/非确定性函数 | 26 组危险 SQL 均在 AST 解析层被拒绝，不下发至外部数据库 | `test_database.py::test_sql_rejects_unsafe_statements` |
| `TC-DATA-014` | AST SQL 解析器放行合法只读查询并强制行数上限 | P0 | 白名单 `events` 表 | 提交含/不含 `LIMIT` 的合法 `SELECT` | 合法查询通过并自动限制最多 200 行与 5s 语句超时 | `test_database.py::test_sql_preserves_safe_selects_and_caps_rows` |
| `TC-DATA-015` | 外部数据库全流程（密文存储/探查/同步/只读查询） | P0 | 真实 PostgreSQL（及可选 MySQL）测试表 | 创建连接（Fernet 加密 DSN）→ 探查缓存 Schema → 增量同步 → 在线只读 `SELECT` | GET 不回显 DSN，Schema 与行数据正确入库，只读查询返回真实行并落审计日志 | `test_database.py::test_external_end_to_end` |
| `TC-DATA-016` | 外部数据库批同步行血缘保留与删除对账 | P0 | 源表发生更新、新增与物理删除 | 开启 `reconcile_deleted=true` 执行二次增量同步 | 保留行主键血缘，缺失行从新批版本移除，空批进入墓碑清理 | `test_database.py::test_external_batch_sync_preserves_row_lineage_and_reconciles_deletions` |
| `TC-DATA-017` | 删除来源/连接/替换配置时同步取消在途任务 | P0 | 存在待执行或运行中的数据库同步任务 | 删除 source、删除 connection 或替换连接配置 | 同 PG 事务内立即取消相关同步任务，防止残留数据写入 | `test_database.py::test_deletion_cancels_pending_and_running_sync_tasks` |
| `TC-DATA-018` | 慢外部 I/O 释放主库连接池并丢弃吊销结果 | P1 | 模拟外部库慢探查/慢查询期间撤销连接 | 并发执行慢外部 I/O 与连接更新/删除 | 不占用主库事务连接；结果返回前重校连接修订号，撤销后丢弃结果 | `test_database.py::test_slow_external_io_releases_pool_and_discounts_revoked_results` |
| `TC-DATA-019` | 列表接口可选总数统计（`include_total=true`） | P1 | 用户有多个数据源/文档/连接 | 分别以默认及 `include_total=true` 调用列表端点 | 默认返回数组，`include_total=true` 返回 `{"items": [...], "total": N}` | `test_release_gaps.py::test_optional_page_totals_and_authenticated_metrics` |
| `TC-DATA-020` | 数据中台看板聚合统计（资产/任务/清洗/Embedding 节省/SQL） | P1 | 已完成多文档上传、增量复用及 SQL 查询 | 调用 `GET /v1/data/dashboard/overview` 与 `/jobs` | 准确统计文档各状态数量、失败率、Embedding 节省量与近 24h SQL 统计 | `demo/run_full_demo.py` & `tests/test_end_to_end_demo_and_gaps.py` |

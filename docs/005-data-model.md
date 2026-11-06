# 005｜关系数据、向量索引与一致性设计

> 版本 0.1 · 2026-11-06 · 适用：单组织试点、多组 ACL、PostgreSQL/pgvector

## 1. 核心建模与 ER

```mermaid
erDiagram
  CORPUS ||--o{ DOCUMENT : contains
  DOCUMENT ||--o{ DOCUMENT_REVISION : revisions
  DOCUMENT ||--o{ DOCUMENT_GRANT : permits
  DOCUMENT_REVISION ||--o{ SOURCE_BLOCK : parses
  SOURCE_BLOCK ||--o{ CHUNK : slices
  CORPUS ||--o{ INDEX_GENERATION : builds
  INDEX_GENERATION ||--o{ GENERATION_REVISION : selects
  DOCUMENT_REVISION ||--o{ GENERATION_REVISION : included
  CORPUS ||--o| CORPUS_RELEASE : publishes
  INDEX_GENERATION ||--o| CORPUS_RELEASE : points
  DOCUMENT_REVISION ||--o{ JOB : processes
  QUERY_RUN ||--o{ QUERY_EVIDENCE : records
  QUERY_RUN ||--o{ QUERY_FEEDBACK : receives
  SUPPORT_SESSION ||--o{ QUERY_RUN : owns
  SUPPORT_SESSION ||--o{ SESSION_OBSERVATION : accepts
```

## 2. 表与主要约束

所有表有 `created_at timestamptz`；状态列用 CHECK/枚举，禁止任意字符串。下表是业务模型，需在实现阶段转成 Alembic migration；不声称已经建好。

| 表 | 关键字段 | 约束/索引 |
|---|---|---|
| corpus | id, name, acl_epoch | 资料集合；权限变更递增 epoch |
| document | id, corpus_id, logical_key, product_id, deleted_at | 有效记录 `(corpus_id,logical_key)` 唯一 |
| document_grant | document_id, group_id, permission | 联合 PK；按 group 查询索引；permission 首版仅 read/manage |
| document_revision | id, document_id, product_version, file_sha256, parser_fingerprint, storage_uri, state | `(document_id,product_version,file_sha256,parser_fingerprint)` 唯一；同产品版本可有多个勘误修订 |
| source_block | id, revision_id, ordinal, physical_page, section_path, raw_artifact_uri, normalized_text, spans, bbox, quality_flags | `(revision_id,ordinal)` 唯一；页/章节查找索引 |
| chunk | id, revision_id, primary_block_id, chunk_policy_hash, search_text, display_text, content_hash | 不可变；映射跨块时用 chunk_source 关联表 |
| chunk_source | chunk_id, source_block_id, char_start, char_end, relation | FK + 区间检查；支持正文/表头/邻块来源 |
| index_generation | id, corpus_id, state, pipeline_fingerprint, embedding_fingerprint, vector_table, sparse_uri, manifest_hash | 全代际不可变；模型维度变更用新向量表 |
| generation_revision | generation_id, document_id, revision_id, product_version | 每代际 `(document_id,product_version)` 唯一；允许同时含 1.x/2.x，查询必须选择版本 |
| corpus_release | corpus_id PK, generation_id, release_version | 指向唯一在线代际；组合 FK 保证 generation 属于相同 corpus |
| job | id, type, revision_id, generation_id, state, attempt, lease_until, lease_token, next_attempt_at, error_code, progress | 部分索引 `(next_attempt_at,created_at)` WHERE state='queued'；阶段任务用 job_id/type 幂等 |
| support_session | id, owner_id, corpus_id, graph_thread_id, graph_version, state_version, status, lease_token, lease_until | thread_id 唯一；owner 授权；续接 OCC + 租约 |
| session_observation | session_id, feedback_id, step_id, payload_hash, status, run_id, result_run_id, applied_checkpoint_id | `(session_id,feedback_id)` 唯一；status为received/applied/completed，内容不可改，状态可对账更新 |
| query_run | id, request_key, subject_id, session_id, original_question, generation_id, config_hash, acl_epoch, status, timings, token_usage, degradations | `(subject_id,request_key)` 唯一；问题/结果有保留期 |
| query_evidence | run_id, ordinal, chunk_id, generation_id, source_rank, rerank_rank, score_type | 检索/最终证据分别记录 stage；拒绝越范围关联 |
| query_feedback | id, run_id, subject_id, category, comment | 对 run 重新授权 |
| runbook_definition | id, version, product_range, definition_json, reviewed_by, state | `(id,version)` 唯一；发布后不可改 |
| audit_event | id, actor_id, action, object_type, object_id, safe_payload | append-only；包含权限、发布、预案审批与外发决策 |

所有跨表归属用 FK/组合唯一约束保证；API 不信任客户端提供的 document/corpus/revision 组合。`corpus_release` 引用 `(corpus_id,generation_id)`，`generation_revision` 的 revision 与 document 一致需组合 FK，不只依靠应用 if。

bootstrap的默认DML授权仅为普通业务表起点。创建`app.audit_event`的同一迁移必须执行`REVOKE UPDATE, DELETE, TRUNCATE ON app.audit_event FROM rag_app, rag_worker`，仅留SELECT/INSERT；运行账号不是表owner、不能改DDL。以两个运行角色验证修改/删除确实失败，才能称append-only。若未来逐表授权，删除宽泛默认授权并保留等价合同。

## 3. PGVectorStore 的所有权

向量使用官方 `PGVectorStore`，作为**可重建派生数据**；关系表中的 chunk/source/manifest 才是来源真相。适配器建表结构由锁定的包版本决定，不能假设它与业务 `chunk` 表相同，也不同时手写另一份同名向量表。

M0 在临时 schema 观察真实 DDL、metadata 过滤生成的 SQL、向量 ID upsert 行为、异步接口和删除语义，之后迁移脚本固化为 `rag_vectors` schema；线上 API 禁止自动建表，worker 构建用预先准备的表。原始 Node metadata 最少包含 generation_id、chunk_id、revision_id、document_id、corpus_id、product_id、product_version；不把 ACL 副本当权威。

每个向量空间一张适配器表（例如 `bge_small_zh_v15_512`，实际物理名取决于适配器），512 维 cosine 距离。HNSW 用 `vector_cosine_ops`，精确参数在负载上比较；小样本先以精确查询作召回基准。官方适配能力见 [PGVectorStore](https://developers.llamaindex.ai/python/framework/integrations/vector_stores/postgres/)。

## 4. 权限过滤与 ANN

在线检索先从权威关系表算出用户可访问的文档 ID，再和固定 generation/product/version 构成服务端过滤范围，dense 和 sparse 都必须限制候选。首版范围较小可用授权 document_id 的 allowlist；范围变大时转数据库 join/RLS 或服务端筛选，不能无界扩大 IN 列表。

适配器若不能正确表达过滤，不启用该路径：先对授权小集合精确向量检索，或实现一层受测的自定义 `BaseRetriever` SQL 适配；不能先取全局 top-k 再仅靠事后丢弃作为唯一隔离。取回候选后仍重新验证关系归属/权限才发给外部重排模型。

ANN 与 WHERE 组合可能拿不够候选。pgvector 的 iterative scans 可扩大搜索，但要在锁定版本验证、设置扫描预算，并对高选择性过滤比较精确检索。看实际 `EXPLAIN (ANALYZE, BUFFERS)`、召回与时延；不以“有 HNSW”保证任何过滤下都快。见 [pgvector Filtering/Iterative scans](https://github.com/pgvector/pgvector#filtering)。

首版用强制作用域查询和分离 DB 角色，RLS 是可选纵深而非已经存在的保障。若启用，必须逐表策略、连接池事务上下文、防 owner/BYPASSRLS 绕过及失败用例；不能只给业务表开 RLS 却忽略适配器表和 checkpoint。依据 [PostgreSQL 行安全](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)。

## 5. 原子发布与一致读取

一个 corpus 的 generation 是完整文档清单，不是随意追加几行向量。新代际复用未改动修订的解析/embedding 缓存，向量行仍按新 generation 标识写入；构建期间允许双代数据增加磁盘。

发布前依次确认关系 chunk、向量数量、metadata 对齐、引用验证、稀疏索引（若本配置启用）和 manifest hash 均 ready。事务内锁 corpus_release、核对 expected release_version、更新 generation_id 并递增版本、写审计，提交后生效。文件/模型调用均在事务外。向量写入与业务发布不需要跨框架大事务，因为未发布代际不可见。

请求开始一次性读取 generation_id，整个请求只查该代际。单请求跨多个集合暂不支持，避免混合快照。发布不会改变运行中请求的内容快照，但**当前 ACL**在外发和返回前再检查；撤权时删除或遮蔽相关证据，不能以快照为由延续权限。

稀疏索引使用不可变文件+内容 hash；各 API 进程按 generation 懒加载。首版单进程，文件在本机，发布前检查文件存在且校验通过。加载失败降级 dense 并记录；如果 dense-only 未通过发布质量策略则禁止用该混合配置发布。

## 6. 任务租约与幂等

worker 短事务用 `FOR UPDATE SKIP LOCKED` 领一条到期 queued 任务，写 running、attempt+1、随机 lease_token、lease_until 后提交；执行解析/embedding 时不持有 DB 行锁。心跳和最后写入都带 lease_token，更新行数为 0 就停止提交，防旧 worker 在租约被抢走后覆盖新结果。

初始任务租约 120s、心跳 30s，解析服务以异步 job_id 轮询，每次轮询也受 deadline 约束；数值是可调起点。租约过期的 running 由回收器转 queued，attempt 达到 3 次则 failed，人工可新建 retry job。不可重试的文件损坏/权限/配置错误直接失败。临时 429/5xx 退避并服从 Retry-After，累计截止时间仍有限。

同一修订/阶段重复执行写同一个输出身份；外部解析 job 提交与落库存在未知结果窗口，必须对账，不能宣称 exactly-once。PostgreSQL SKIP LOCKED 用于队列竞争而不是一般一致性读，见 [SELECT 文档](https://www.postgresql.org/docs/18/sql-select.html)。

## 7. 删除、保留、回滚

撤回/删除先在权威表禁用文档并递增 ACL epoch，阻止新检索、历史引用和文件获取；再构建不含该文档的新代际并异步清理派生向量/稀疏文件。旧代际暂存不代表仍可读。

试点建议旧代际 7 天、原件及解析 30 天、查询明文 7 天、脱敏审计 90 天，均为待批准策略。被会话固定引用、评估集或审计要求保留的对象先处理引用再清理。回滚仅切回仍健康且允许访问的代际，不恢复已撤销权限；模型维度/表不同也由代际元数据决定。

## 8. checkpoint 与业务事务

LangGraph 的 PostgreSQL saver 使用独立 `checkpoints` schema，初始化由迁移角色完成。checkpoint 不是业务 session 表的替代品，不能假设 graph state 与业务响应保存自动处于同一事务。运行记录按 received/running/completed/failed 存在，恢复时核对 checkpoint 的 run_id、state_version 和 observation 幂等表，修复“graph 已推进、HTTP 尚未返回”的窗口；同一 thread 同时只允许一个有租约且持PG session advisory lock的执行者。saver绑定持锁专用连接、掉线不在本轮自动重连，避免旧执行者跨连接继续写checkpoint；具体协议见007第5节。

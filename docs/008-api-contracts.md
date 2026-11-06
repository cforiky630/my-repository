# 008｜HTTP API 与应用契约

> 版本 0.1 · 2026-11-06 · 这是实施契约，不是已运行服务；实现时由 FastAPI 导出 OpenAPI 并做差异检查

## 1. 通用约定

业务API前缀 `/api/v1`；健康探针独立使用`/health/*`。JSON UTF-8；生产使用受信身份/JWT，纯本机演示可用明确 `AUTH_MODE=dev` 且仅绑定 127.0.0.1，dev 身份不对网络开放。身份、组、角色不接受请求体伪造。ID 为服务端生成 opaque ID，示例短 ID 仅为可读性。

客户端提交 `X-Request-ID` 可选，服务端生成 trace_id。写操作支持 `Idempotency-Key`，作用域为 subject+method+path，存规范化 body/file hash；同键同载荷返回既有资源，同键不同载荷 409。保留窗口起点 24h；文档内容去重和 feedback_id 幂等不随 HTTP 幂等缓存到期失效。

默认每主体 5 个并发问答，队列不无限等待；系统并发上限从 5 起压测。limit 参数 1–100，游标分页；请求体禁额外字段。字符串长度限额按字符+token 两层检查，错误信息不包含 SQL、DSN、文件路径、密钥或供应商完整响应。

## 2. 端点清单

| 方法/路径 | 角色/资源权限 | 成功语义 |
|---|---|---|
| GET /health/live | 本机/探针 | 200 进程活着 |
| GET /health/ready | 本机/探针 | 200 DB/迁移/embedding 就绪；503 关键依赖失败；不逐次付费探测模型 |
| POST /api/v1/documents | curator/admin + corpus manage | 202，上传新逻辑文档并建摄入任务 |
| POST /api/v1/documents/{id}/revisions | 文档 manage | 202，新修订，不修改在线版本 |
| GET /api/v1/documents/{id} | 文档 read/manage | 200，只列可见修订/状态 |
| GET /api/v1/jobs/{job_id} | 任务所属资料 manage | 200，任务阶段与安全错误码 |
| POST /api/v1/revisions/{id}/review | 文档 manage | 200，approve/reject；附问题页说明 |
| POST /api/v1/corpora/{id}/builds | corpus manage | 202，按明确修订清单构建新代际 |
| POST /api/v1/corpora/{id}/releases | admin + corpus manage | 200，expected_release_version 的 CAS 发布或回滚 |
| DELETE /api/v1/documents/{id} | admin + 文档 manage | 202，立即撤回访问，异步清理 |
| POST /api/v1/query | support + corpus read | 200，业务结果；创建 session/query_run |
| GET /api/v1/sessions/{id} | owner/授权支持管理员 | 200，当前可见状态，不直接返回内部 checkpoint |
| POST /api/v1/sessions/{id}/resume | 同上 | 200，反馈推进/澄清，或 pending |
| GET /api/v1/queries/{id} | run owner/授权管理员 | 200，既有结果；再次过滤现有权限 |
| GET /api/v1/citations/{citation_id} | 原文当前 read | 200，原文片段和页/章节 |
| GET /api/v1/documents/{id}/revisions/{rev}/file | 原文当前 read | 200，受控文件流；附件模式，禁路径参数 |
| POST /api/v1/queries/{id}/feedback | run 可读主体 | 201，反馈；不能直接改变黄金标签 |

未知/无权访问的对象统一 404，认证缺失/无效 401，角色不具备相应功能 403；依赖鉴权服务不可用时 503。引用撤权不可继续返回旧标题、quote 或下载地址。

## 3. 上传与发布

上传 multipart 字段：`file`、`metadata`（JSON 字符串，含 corpus_id、logical_key、title、product_id、product_version、classification）。ACL 由管理策略设置，普通上传不能赋予自己 admin。

classification只能收紧服务端集合的默认外发限制；降低敏感级别需要管理员独立审核，不能由上传body自标public直接外发。

```json
{
  "document_id": "doc-a",
  "revision_id": "rev-a",
  "job_id": "job-a",
  "state": "queued",
  "status_url": "/api/v1/jobs/job-a"
}
```

API 202 前确保原件持久化且 DB 任务提交。重复文件已审核时可返回已有修订的 200 与 `deduplicated=true`；新任务不能假返回 ready。任务状态 `queued/running/needs_review/ready/failed/cancelled`，progress 包含阶段、已处理页数、总页数，未知总量为 null，不编百分比。

构建 body 包含明确的 `revision_ids`、`retrieval_profile`、`expected_release_version`；发布 body 包含 `generation_id`、`expected_release_version`、`reason`。新代际未 ready 返回 409 `generation_not_ready`；并发发布 CAS 失败 409。审核和构建不自动发布。

## 4. 问答请求与响应

```json
{
  "corpus_id": "corpus-demo",
  "question": "AsterLink 2.0 的管理端口是多少？",
  "product_id": "asterlink",
  "product_version": "2.0",
  "mode": "auto"
}
```

question 1–2000 字符，另外检查 token/请求总大小；`mode` 只允许 auto/qa/troubleshoot；客户端不能选择其他人的 session/thread，不能传 allowlist、原始 SQL filter、prompt、模型密钥或强制 evidence_decision。

可选`initial_observations`是结构化数组，例如`[{"step_id":"read_time","confirmed":true,"observation":{"readable":true,"absolute_difference_seconds":90}}]`。只允许所选审核预案的已知step/schema，服务端保存“用户确认自报”的来源，不能绕过适用条件或停止分支；未知预案时先检索和匹配再验证。只在文本里写“90秒”不能让模型自行确认并跳步。

```json
{
  "query_id": "query-a",
  "session_id": "session-a",
  "state_version": 1,
  "status": "answered",
  "answer": "AsterLink 2.0 管理接口默认使用 TCP 8443。[C1]",
  "claims": [{"text": "默认管理端口为 TCP 8443", "citation_ids": ["C1"]}],
  "citations": [{
    "citation_id": "C1",
    "source_id": "v2-p1-management",
    "document_id": "doc-demo-v2",
    "revision_id": "rev-demo-v2",
    "title": "AsterLink 2.0 手册（合成）",
    "physical_page": null,
    "printed_page_label": null,
    "section_path": ["2.0", "管理接口"],
    "locator_type": "section",
    "quote": "默认管理端口为 TCP 8443。",
    "url": "/api/v1/citations/cit-server-issued-a"
  }],
  "evidence": {"decision": "sufficient", "reason_codes": ["supported"]},
  "snapshot": {"generation_id": "gen-a", "config_hash": "sha256:..."},
  "degradations": [],
  "pending_input": null,
  "trace_id": "trace-a"
}
```

这里合成语料是 Markdown，所以 physical_page 为 null。真实 PDF 返回整数物理页；示例 `[C1]` 是本响应局部标记，`cit-server-issued-a` 是可授权查询的持久引用 ID，两者分别保存，不能把 C1 当全局唯一键。

`refused` 时 answer 说明缺口，claims/citations 可空；`needs_input` 或 `troubleshooting` 带 pending_input，内含 schema、step_id、提示、证据和服务端观察类型；`escalated` 带 escalation_summary。响应不返回虚假的 probability confidence。

## 5. 恢复与观察

```json
{
  "feedback_id": "obs-uuid-a",
  "expected_state_version": 3,
  "step_id": "read_time",
  "observation": {"absolute_difference_seconds": 90, "readable": true}
}
```

服务端依据当前step schema校验字段，不能让用户自填next_step或预案定义。readable=true要求absolute_difference_seconds为非负整数，false要求为null。澄清问题续接使用当前pending schema，例如`{"product_version":"2.0"}`；规范化整个请求后存payload hash。先查feedback_id的已完成同载荷重放，再对新反馈检查step/version；新反馈未知step/旧version返回409，observation类型/范围错422，graph正在执行409 `session_busy`。成功重放返回原结果及`replayed=true`，但仍按当前权限遮蔽相关内容。

## 6. 错误规范

```json
{
  "error": {
    "code": "evidence_grader_unavailable",
    "message": "证据审核服务暂时不可用，请稍后重试。",
    "retryable": true,
    "trace_id": "trace-a"
  }
}
```

| HTTP | 错误码示例 | 行为 |
|---|---|---|
| 400/422 | invalid_filter / invalid_observation | 拒绝无效客户端输入；模型格式错误不归为客户端422 |
| 401/403/404 | unauthenticated / forbidden / not_found | 当前权限检查；不重试猜测 ID |
| 409 | idempotency_conflict / stale_session_state / session_busy | 读取当前状态后处理，不能自动把旧反馈应用到新步骤 |
| 413/415 | file_too_large / unsupported_media_type | 不入队，不付费解析 |
| 429 | concurrency_limit / budget_limit | Retry-After；预算耗尽不承诺等待后一定恢复 |
| 502 | invalid_model_output | 格式修复耗尽，不发送未经验证的答案 |
| 503 | database_unavailable / model_unavailable / evidence_grader_unavailable | 保留请求键和 trace，可控重试 |
| 504 | query_deadline_exceeded | 截止时间到；排查已提交观察可按幂等键查询结果 |

## 7. 应用内部接口

```python
# 类型契约草图；不声称是框架可直接运行的代码
class RetrievalPort(Protocol):
    async def retrieve(self, request: RetrievalRequest, scope: AuthorizedScope) -> EvidenceBundle: ...

class ParserPort(Protocol):
    async def parse(self, artifact: StoredArtifact, options: ParseOptions) -> ParsedDocument: ...

class WorkflowPort(Protocol):
    async def start(self, request: QueryRequest, context: RequestContext) -> QueryOutcome: ...
    async def resume(self, session_id: str, observation: Observation, context: RequestContext) -> QueryOutcome: ...
```

这些 port 对应独立变化的外部边界，其他业务方法优先普通函数/应用服务，不为每个函数再造一层接口。存储和客户端对象通过启动时依赖注入，关闭时释放池、线程和模型资源。

## 8. 接口合同测试

至少覆盖 JSON schema、无额外字段、上传限流、对象越权、两版本引用、scope 注入、幂等冲突、重复 resume、pending 状态恢复、供应商空 JSON、降级字段、错误码。OpenAPI 只描述结构，页码是否真实、引用是否有权限和重放是否跳步要用真实依赖集成测试证明。

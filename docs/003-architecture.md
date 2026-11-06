# 003｜总体架构与技术选型

> 版本 0.1 · 2026-11-06 · 相关：[数据设计](005-data-model.md)、[工作流](007-workflow-and-troubleshooting.md)、[ADR](013-decisions-and-sources.md)

## 1. 部署视图

```mermaid
flowchart LR
  U[支持人员/HTTP 客户端] --> A
  subgraph Local[开发本机 Windows]
    A[FastAPI API]
    G[LangGraph 工作流]
    R[LlamaIndex 检索服务]
    W[独立摄入 worker]
    E[本地 BGE embedding CPU]
    F[受控文件/解析产物目录]
    A --> G --> R
    R --> E
    W --> E
    W --> F
    A --> F
    T[SSH 隧道 127.0.0.1:15432]
    A --> T
    G --> T
    R --> T
    W --> T
  end
  subgraph VM[Ubuntu VM / Docker Compose]
    P[(PostgreSQL + pgvector)]
    B[数据库备份 + 加密文件备份]
    P --> B
  end
  T -->|SSH 加密转发| P
  W --> LP[LlamaParse 外部解析服务]
  G --> DS[DeepSeek Flash API]
  R -->|可选 LLM 重排| DS
```

基础设施首版只有 PostgreSQL，减少跨主机依赖。任务队列用同库任务表；原件在本机且 API/worker 共用同一绝对目录。VM 不需要访问本机 HTTP 或本机磁盘。将来应用迁到常在线服务器时，再把文件存储替换成对象存储。

## 2. 运行时链路

上传 → 本机原件原子落盘 → DB 写修订与任务 → worker 解析和质量检查 → 规范化页/块/表格 → LlamaIndex Node → embedding → 构建不可变集合代际 → 人工审阅 → DB 原子切换发布指针。

问答 → 身份/集合权限 → 绑定发布代际与产品版本 → LangGraph 路由 → LlamaIndex 取候选/可选重排 → 证据闸门 → 回答/追问/预案/升级 → 引用验证 → 返回并写审计。

## 3. 模块和契约边界

| 模块 | 负责 | 对外契约 | 不负责 |
|---|---|---|---|
| API | 认证、输入校验、HTTP 映射、限额 | Pydantic DTO / OpenAPI | 在 endpoint 内直接写 prompt 或查询向量 |
| 应用服务 | 文档发布、查询生命周期、幂等与权限 | `submit_document/query/resume` | 解析框架细节 |
| 摄入 | 解析适配、引用映射、Node、模型指纹 | `ParsedDocument/SourceBlock/Chunk` | 在线对话状态 |
| 检索 | embedding、过滤、dense/sparse、RRF、重排 | `retrieve(request, scope) -> EvidenceBundle` | 决定是否执行排查步骤 |
| 工作流 | 显式状态、分支、预算、interrupt | `QueryState -> QueryOutcome` | 管文件或重新构建索引 |
| 预案 | 审核版本、允许分支、停止条件 | `RunbookDefinition/Observation` | 动态生成任意设备命令 |
| 存储适配 | PGVectorStore、关系存储、文件与 checkpoint | 内部 port 实现 | 返回数据库对象给客户端 |

业务层不暴露 `NodeWithScore`、LangGraph 内部 checkpoint、SQLAlchemy model。检索结果按自有 `EvidenceBundle` 转换，保留节点身份与来源，未来可替换框架而不重写 HTTP 协议。

## 4. 为什么这样选

| 层 | 当前选择 | 比较方案 | 改选的具体条件 |
|---|---|---|---|
| 摄入/检索 | LlamaIndex | 直接用解析 SDK + SQL/自建检索 | 若功能仅为少量纯文本且适配成本高于收益，可以缩减；保留来源契约 |
| PDF | LlamaParse，经外发许可使用 | 本地 PyMuPDF + OCR/布局工具 | 无法外发、价格/稳定性不满足、真实表格质量不足时切本地链路并重评 |
| embedding | 本机 BGE small 中文基线 | BGE-M3/其他向量 API | 中英混合、长表格、领域术语召回实测不足时比较；维度/截断约束一起改 |
| 生成/审核/重排 | `deepseek-flash` | 用户授权的其他模型/本地模型 | 配额、服务可用性、数据许可和评估决定；不未经授权自动换外部商家 |
| 向量 | PostgreSQL/pgvector | Qdrant | 在真实过滤/并发负载下调参仍不达目标，且专库提升能覆盖同步和运维成本 |
| 关键词 | LlamaIndex BM25，可选 | OpenSearch/专门稀疏服务 | 内存索引加载、过滤或增量更新成为瓶颈才外置 |
| 编排 | LangGraph | LlamaIndex Workflows/普通 Python | 本场景有续接、checkpoint、条件边；若取消所有长流程，普通函数更简单 |
| 任务 | PG 任务表 + 本机独立 worker | Redis/Celery | 多机器 worker、调度能力或队列吞吐出现明确需求时再迁 |
| 评估 | 自有检索指标 + RAGAS | DeepEval/纯 pytest | 团队偏好或集成成本决定；pytest 自己也能执行质量断言 |

不要用“百万以内必然够”“到 50M 就迁移”作为架构规则。索引维度、过滤选择率、内存、并发和召回目标都会改变结果。

## 5. DeepSeek 接入决策

官方文档当前使用 `base_url=https://api.deepseek.com`、`model=deepseek-flash`，是可变化的服务别名；运行报告记录请求别名、返回 model、时间与供应商公告，不能假设它代表不可变权重。见 [DeepSeek 调用文档](https://api-docs.deepseek.com/)。

应用使用一个明确配置的 DeepSeek 客户端；LlamaIndex 的 LLM 适配器必须通过相同参数/用量/超时合同测试。M0 验证 JSON 输出、非思考模式、空返回、限流和返回格式。首版在线默认显式设置 `thinking.type=disabled`，避免供应商默认思考模式拉长时延；不把 temperature=0 当完全可重现保证。参数依据 [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/)。

生成、闸门和改写用 JSON 对象并二次 Pydantic 验证；重排的 `LLMRerank` 使用自己的编号/分值解析规则，不能以 JSON 模式全局覆盖其 prompt。JSON 模式要求、空白响应处理见 [JSON Output](https://api-docs.deepseek.com/guides/json_mode/)。

不将 DeepSeek 聊天模型当 embedding。向量由本机 embedding 适配器生成，模型名、revision、维度、归一化、query instruction 共同定义向量空间。

## 6. QueryEngineTool 的边界修正

`QueryEngineTool` 包装 QueryEngine，通常可能同时检索和合成答案。本项目需要“拿到证据 → 判断 → 再生成”，所以 Graph 默认直接调用检索服务，内部用 `retriever.aretrieve`，或需要工具协议时使用 `RetrieverTool` 后提取结构化结果。不能在 retrieve 阶段先让 QueryEngine 生成一次，又在 generate 重复生成并丢掉来源。

只有独立演示“一步检索问答工具”时才使用 QueryEngineTool，并明确消费 `source_nodes`/raw output，不把工具的字符串结果冒充全部证据。依据：[RetrieverTool](https://developers.llamaindex.ai/python/framework-api-reference/tools/retriever/)、[QueryEngineTool](https://developers.llamaindex.ai/python/framework-api-reference/tools/query_engine/)。

## 7. 故障域

API 和 worker 分进程；解析/embedding 不阻塞 API 事件循环。DB 隧道断开：就绪失败、查询 503、任务等待恢复；不能退化成裸 LLM。重排失败：可退回基础候选并打标，但继续经过证据闸门。生成服务失败：返回可重试错误，不伪造文档结论。解析失败：阻塞该修订发布，旧代际可继续服务。

独立连接池分配给 API、worker、checkpoint；不在一个 SQL 事务内等待模型或解析服务。公网服务调用通过 SDK 限时和统一尝试预算，避免 SDK 和业务双重重试放大成本。

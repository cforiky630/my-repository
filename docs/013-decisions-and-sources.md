# 013｜架构决策记录与外部依据

> 版本 0.1 · 核验日期 2026-11-06 · 以下是设计依据，SDK兼容性与性能仍须M0/压测验证

## 1. 对原始设想的校正

| 原始主张 | 当前处理 | 工程含义 |
|---|---|---|
| ParseBench 84.9% 证明适合本项目 | 未获得可复现、同语料同配置依据，不采用该数字 | 用本项目表格/扫描样本逐页验证 |
| chunk_size=1024普遍最好 | 不成立为通用结论；本项目BGE small上限512 | 384起点+最终输入长度检查，实验调优 |
| pgvector/Qdrant有固定Recall/P99/百万查询成本 | 不能脱离硬件、维度、过滤和并发使用 | 去除所给数字，不做产品性能承诺 |
| 到50M才切Qdrant | 不设固定行数门槛 | 目标负载不达标且专库收益覆盖成本才迁 |
| BM25使MRR 0.79→0.69，rerank→0.91 | 未提供可核验实验与语料，不当本项目事实 | 作为待验证假设，D0/D1/H0/H1消融 |
| rerank是可靠兜底 | 也会错排/漏选/超时 | 失败保留原排序，增益和开销实测 |
| LLMRerank等于全局listwise | 要看choice_batch_size与实际分批 | 单批预算内运行；多批不能如此宣称 |
| LangGraph checkpoint默认就有 | 自建嵌入需显式配置saver/thread_id | PostgreSQL saver + 重启/重放测试 |
| Workflows不能做条件/恢复 | 不准确；不同抽象都可实现 | 选择基于本团队需要的显式状态图，不贬低另一个框架 |
| QueryEngineTool是纯检索工具 | 它包QueryEngine，可能同时合成 | 默认用Retriever/结构化证据契约 |
| RAGAS全套reference-free | metric不同；context recall需参考信息 | 明确输入和标注，不隐藏金标需求 |
| FastAPI async保证摄入可靠 | async不提供持久任务/崩溃恢复 | 独立worker + PG任务/租约，非内存BackgroundTasks |

## 2. ADR 汇总

### ADR-001｜框架分工

**状态**：选定为设计基线，待实现合同验证。**背景**：摄入检索复杂，故障排查又有显式状态与人工反馈。**决定**：LlamaIndex负责Node/embedding/检索/重排适配，LangGraph负责节点/条件边/checkpoint，业务契约独立。**代价**：两套依赖和适配测试。**改选条件**：如果需求缩成一次检索问答，普通应用函数即可；事件流占主导且团队熟悉LlamaIndex Workflows时可以替换编排，来源契约保留。

### ADR-002｜pgvector起步，迁移由工作负载触发

**背景**：本机应用+VM infra、约50k节点试点，关系一致性和运维简单优先。**决定**：PG存业务/任务/checkpoint与派生向量，Qdrant不在首版部署。**代价**：ANN过滤/索引与关系负载竞争需要测量。**改选条件**：调参/扩容/分表后真实召回和时延仍失败，且Qdrant在同语料同过滤的对照收益显著。

迁移保留chunk/source主键，离线回填新库、双读影子比对、核对权限与删除传播、切换retrieval profile并留回滚窗口；不能把“换一个连接字符串”当完整迁移。shadow默认不对用户返回结果；外部存储部署也需新的访问策略。

### ADR-003｜DeepSeek Flash与本地embedding分离

**决定**：生成/审核/重排用用户指定DeepSeek Flash；中文向量用本地BGE small512维。**理由**：聊天模型与embedding能力不同，本机CPU起步，资料片段少外发。**代价**：512token窗口约束切分、双模型指纹管理。**改选条件**：真实术语/中英/长表格检索差时比较BGE-M3/其他向量模型，重建新向量空间而非混写。

### ADR-004｜不可变索引代际与原子发布

**决定**：每代际固定修订清单，向量ID包含generation，关系指针原子切换。**代价**：双代际存储和回收工作。**收益**：避免半完成更新、可重放和回滚。**改选条件**：全量代际写入成本成为瓶颈，再考虑增量segment/manifest，仍须维持快照一致性。

### ADR-005｜D0/D1基线，混合与改写作为实验

**决定**：先实现dense、可控重排和质量闸门，BM25/RRF与rewrite独立消融。**代价**：没有默认全部开启的“复杂演示”。**收益**：能解释每个组件贡献。**改选条件**：错码/精确词样本显示sparse净收益且权限mask可验证才开。

### ADR-006｜PG持久任务，独立本机worker

**决定**：不用FastAPI进程内BackgroundTasks承担摄入；任务落PG，worker有租约/心跳/幂等。**代价**：自己实现小型队列协议，需故障测试。**替代**：多worker机器/复杂调度出现后引入Celery+broker，不能假设应用async等于可靠队列。

### ADR-007｜VM只部署infra，本机API/worker

**决定**：遵守用户环境，PG端口限VM环回，本机SSH转发；文件/embedding在本机。**代价**：本机休眠服务停，文件和数据库需一致备份。**改选条件**：明确要求多用户长期在线时迁应用和文件存储，不能对当前拓扑承诺高可用。

### ADR-008｜证据判定而非自报概率

**决定**：确定性约束+结构化语义审核、四类充分性、显式缺口。**代价**：额外模型开销和误拒校准。**收益**：原因可审计，不把cosine/LLM分数冒充置信度。**改选条件**：积累足够标注后可训练/校准决策器，需可靠性评估，不自动把0.8当80%正确。

### ADR-009｜冻结金标与分层评估

**决定**：检索CI不调用LLM但使用真实冻结embedding；生成评估用RAGAS和人工复核，分别看拒答/覆盖率。**代价**：真实标注成本。**收益**：避免只优化演示题。**改选条件**：可迁DeepEval/自有runner，数据契约和指标定义不变。

## 3. 官方来源登记

以下链接在本次设计中查阅，软件与API会变化；实施时记录所用版本/模型返回值，不把网页更新时间当项目实测日期。

| ID | 依据 | 用途/边界 |
|---|---|---|
| S-01 | [LlamaIndex Ingestion Pipeline](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/) | 数据转换/缓存能力；不替代业务发布/ACL |
| S-02 | [SentenceSplitter](https://developers.llamaindex.ai/python/framework-api-reference/node_parsers/sentence_splitter/) | 切分参数和metadata-aware实现；不证明最佳chunk size |
| S-03 | [LlamaParse响应格式](https://developers.llamaindex.ai/llamaparse/parse/guides/response-format/) | 按页产物/页号，选项和版本需验证 |
| S-04 | [LlamaParse布局与框](https://developers.llamaindex.ai/llamaparse/parse/features/layout-and-bounding-boxes/) | 原始offset/坐标语义；本系统转换后另存内部offset |
| S-05 | [LlamaParse表格](https://developers.llamaindex.ai/llamaparse/parse/features/tables/) | 跨页表处理能力；不能丢真实行来源 |
| S-06 | [PGVectorStore](https://developers.llamaindex.ai/python/framework/integrations/vector_stores/postgres/) | 官方适配；schema/过滤合同需锁版本实测 |
| S-07 | [BM25Retriever](https://developers.llamaindex.ai/python/framework/integrations/retrievers/bm25_retriever/) | sparse适配；中文与授权mask需验证 |
| S-08 | [RRF示例](https://developers.llamaindex.ai/python/framework/integrations/retrievers/reciprocal_rerank_fusion/) | QueryFusionRetriever和num_queries控制 |
| S-09 | [LLMRerank](https://developers.llamaindex.ai/python/framework-api-reference/postprocessor/similarity/) | choice_batch_size与分批；不假设全局listwise |
| S-10 | [RetrieverTool](https://developers.llamaindex.ai/python/framework-api-reference/tools/retriever/) / [QueryEngineTool](https://developers.llamaindex.ai/python/framework-api-reference/tools/query_engine/) | 区分取证据和可能合成答案的工具 |
| S-11 | [LangGraph Persistence](https://docs.langchain.com/oss/python/langgraph/persistence) | 嵌入使用须配置checkpointer/thread |
| S-12 | [LangGraph Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts) | resume与节点重放语义 |
| S-13 | [pgvector仓库](https://github.com/pgvector/pgvector) | cosine/HNSW/过滤/迭代扫描；不是本项目benchmark |
| S-14 | [PostgreSQL Row Security](https://www.postgresql.org/docs/current/ddl-rowsecurity.html) / [SELECT](https://www.postgresql.org/docs/18/sql-select.html) | RLS默认/绕过边界与SKIP LOCKED；实现目标PG17需对应版本复核 |
| S-15 | [RAGAS Context Recall](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/context_recall/) / [Faithfulness](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/faithfulness/) | 指标输入要求与解释范围 |
| S-16 | [FastAPI BackgroundTasks](https://fastapi.tiangolo.com/tutorial/background-tasks/) | 进程内任务能力边界；可靠队列是本项目工程选择 |
| S-17 | [DeepSeek API](https://api-docs.deepseek.com/) / [JSON Output](https://api-docs.deepseek.com/guides/json_mode/) / [Thinking Mode](https://api-docs.deepseek.com/guides/thinking_mode/) | model/base_url、JSON空白、参数透传；不锁死服务别名背后权重 |
| S-18 | [BAAI/bge-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) | embedding模型卡、维度和输入限制 |
| S-19 | [Docker Ubuntu安装](https://docs.docker.com/engine/install/ubuntu/) / [Compose插件](https://docs.docker.com/compose/install/linux/) | VM基础设施教学；镜像digest仍需实施时记录 |
| S-20 | [PostgreSQL17 psql](https://www.postgresql.org/docs/17/app-psql.html) / [Astral uv安装](https://docs.astral.sh/uv/getting-started/installation/) | bootstrap使用getenv而非密码argv；Windows工具前置条件 |

## 4. 变更模板

新增决策以 `ADR-010` 递增，填写：触发问题/实测证据、现有约束、选择与替代、代价、回滚策略、验证方法、何时重新考虑、关联需求。没有基准报告就不写“比原来快X%”；没有真实上线就不写“生产已验证”。

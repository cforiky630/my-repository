# 007｜LangGraph 工作流与故障排查详细设计

> 版本 0.1 · 2026-11-06 · FR-06/09/10/14；相关：[API](008-api-contracts.md)

## 1. 显式流程图

```mermaid
flowchart TD
  S([START]) --> V[验证范围/版本/会话]
  V --> R[route 规则优先]
  R -->|缺产品/版本| ASK[ask_user]
  R -->|文档问答/故障症状| RET[retrieve]
  RET --> G[grade 证据闸门]
  G -->|材料足够且普通问答| GEN[generate]
  G -->|材料足够且预案匹配| SEL[选择审核预案/检查适用条件]
  G -->|缺现场条件| ASK
  G -->|可检索缺口且未改写| RW[rewrite 一次]
  RW --> RET
  G -->|冲突/耗尽/无证据| ESC[refuse 或 escalate]
  SEL --> STEP[准备单个检查步骤]
  STEP --> WAIT[await_observation / interrupt]
  WAIT -->|用户反馈/同 thread 恢复| OBS[校验并保存观察]
  OBS -->|继续| STEP
  OBS -->|结束/停止条件| ESC
  ASK --> WAIT2[await_clarification / interrupt]
  WAIT2 -->|用户补充/重新授权| V
  GEN --> CV[引用校验]
  CV -->|通过| E([END])
  CV -->|修复一次仍失败| ESC
  ESC --> E
```

图中的等待是持久化状态，不是让 HTTP 请求一直挂着。返回 `needs_input/troubleshooting` 后客户端后续调用 resume。长时间会话每个交互有独立 request deadline；整段排查可以跨天，仍受会话到期/预案版本/权限约束。

## 2. 状态定义

| 状态组 | 字段 | 规则 |
|---|---|---|
| 身份 | session_id, owner_id, corpus_id, acl_epoch | 可信身份由服务端注入；每次恢复重新授权 |
| 输入 | original_question, current_query, product_id, product_version, user_facts | 原问题不可覆盖；用户事实带来源和时间 |
| 快照 | generation_id, pipeline_hash, graph_version, runbook_version | 当前交互固定索引；恢复检查过期/撤回 |
| 检索 | candidate_ids, evidence_ids, retrieval_meta, degradations | checkpoint 存 ID/必要结构，不存整本手册 |
| 闸门 | evidence_decision, missing_facts, conflict_ids, reason_codes | 只能引用本轮证据；不存隐藏思维链 |
| 控制 | rewrite_count, llm_attempt_count, deadline_at, remaining_budget | rewrite≤1；在线调用尝试总数≤8；图 recursion_limit 起点 24 |
| 排查 | runbook_id, current_step_id, observations, pending_input, pending_observation, accepted_feedback_ids, applied_feedback_ids | 观察内容不可改，账本状态可对账更新；每步推进有幂等键 |
| 输出 | status, answer_draft, citations, escalation_summary | 对外前验证来源和权限；内部草稿不直接返回 |
| 并发 | state_version, run_id, lease_token | 同一个 session/thread 不允许并发执行 |

使用普通 JSON 可序列化的 DTO。不要把框架 Retriever、DB Session、文件句柄、客户端 token 或完整模型响应放入 state。原文证据需要恢复时从持久层读取并重新检查访问权。

## 3. 路由与改写

先以显式字段和规则判断：缺版本需消歧；明确错误码/症状走故障候选；越权和非法输入在 API 层终止。LLM 仅用于不明确意图的辅助分类，输出 allowlist 枚举，不能自己构造工具名/SQL/URL。

rewrite 仅解决同义词、术语表达和缺检索关键词；保留锁定实体 `product/version/error_codes/units/negations`。逐字段比较，若改变事实则丢弃，记 `rewrite_rejected_entity_drift`。改写仍无答案立即拒答/升级。不要在 `QueryFusionRetriever` 内同时开隐藏 query expansion，避免预算和实验混淆。

## 4. 持久化和 interrupt 语义

本项目是自建 FastAPI 嵌入 LangGraph，必须显式 `compile(checkpointer=PostgresSaver/AsyncPostgresSaver)`，通过服务端映射的 `thread_id` 运行。`InMemorySaver` 只用于单元测试；进程重启会丢状态，不能用于恢复验收。不同 saver 的 sync/async 初始化和 `setup()` 在锁定包版本后实测，schema 迁移单独执行。参考 [Persistence](https://docs.langchain.com/oss/python/langgraph/persistence)。

`interrupt(payload)` 挂起，`Command(resume=validated_payload)` 在同一 thread 恢复。中断所在节点会从头运行，因此 `await_observation` 节点在 interrupt 前只做纯读取和构造等待 DTO；观察保存、状态推进在后续幂等节点。不要在 interrupt 前自动创建工单、扣费或写一次性外部副作用。参考 [Interrupts](https://docs.langchain.com/oss/python/langgraph/interrupts)。

首次问答与补充回答都形成新的 query_run；追问状态在 session 中，不能直接把上轮“证据充分”标志带进新轮。若原 generation 被清理/撤回或权限变化，刷新到当前发布代际重新检索并记录原因；预案发生关键更正时暂停旧预案，交由支持人员重新确认起点。

## 5. 并发、重放与崩溃窗口

resume 要求 `feedback_id`、`expected_state_version`、`step_id`。先按主体授权 session，短事务领取会话租约并记录请求 hash，再执行 graph；正在执行返回 409 `session_busy`。不把 DB 事务跨越模型调用。

**单thread执行锁同时覆盖checkpoint写入。** 首版为每个活动graph交互取得一条专用PG连接，在autocommit模式申请session级`pg_try_advisory_lock(lock_key)`；lock_key从服务端session_id稳定导出。同一个PostgreSQL saver绑定这条连接，不从另一个自动重连池写checkpoint。锁一直保持到本次交互完成/interrupt/失败，finally释放并关连接；这不持有长SQL事务或业务行锁。占不到锁返回409，不能仅靠应用租约就启动第二个graph。

锁连接丢失时该绑定saver不能继续写；立即取消本轮、禁止在本轮替换连接/自动重连/再次resume，业务写仍检查lease_token。新执行者只有取得新锁且核对最后checkpoint/观察账本后才接管。专用连接的上限受全局5在途限制，纳入连接池预算。M0必须验证锁和saver使用同连接、掉线后旧执行者不能在新连接写入；如果锁定saver版本不支持此连接所有权，先实现同事务校验fencing token的checkpoint适配器再开放并发/自动恢复，不能以普通wrapper先检查后另连接写入代替原子保证。

先完成当前主体授权，再查feedback_id：已completed且同payload返回已保存结果，优先于旧state_version检查；同ID不同payload返回409。只有新反馈才校验当前state_version/step_id，不匹配返回409 `stale_session_state`。已received/applied的重试进入对账，不创建第二次观察。续接租约到期必须核对checkpoint run_id后再接管，失去lease_token的执行者不得推进业务记录。

观察账本先以received提交不可变payload/hash与run_id，再执行graph。WAIT收到resume后先返回包含`pending_observation`、feedback_id/run_id及`accepted_feedback_ids`的状态更新，形成checkpoint后才进入OBS应用节点；OBS完成状态转换再把`applied_feedback_ids`写入checkpoint，saver成功后账本才标applied并记录checkpoint_id。结果和session版本在短业务事务内保存后，账本标completed。

恢复必须在取得执行锁后分情况对账：(a)账本received，checkpoint确实仍停在同一interrupt_id、既无accepted/applied标识也无已持久resume/pending write → 才可注入一次Command(resume)；(b)已持久resume/待执行OBS或accepted标识存在但未applied → 继续已接受的待执行任务，不再次Command；(c)checkpoint含applied、账本仍received → 补applied，再继续/重建输出；(d)账本applied、结果未完成 → 从已有checkpoint继续；(e)completed → 重新授权后返回已有结果。

M0/M3须检查所锁框架版本的resume持久写入与WAIT→OBS边界，覆盖“WAIT已消费反馈、OBS尚未执行”的崩溃窗口。无法判定是否接受、interrupt身份变化，或账本称applied但checkpoint缺失/不一致时，停止并告警人工对账，不盲目重放。accepted仅表示接收，不能提前把账本标为applied。这样覆盖反馈接收、应用和响应落库之间的不同窗口；框架saver不会替应用完成这些保证。

## 6. 首个预案：E104 设备时间偏差

以下基于虚构演示资料，不可作为任何真实设备指令。真实预案由产品领域负责人审核，包含文档证据、适用版本、停止条件与验证日期。

| step_id | 前提/用户操作 | 接受的观察 | 分支与停止条件 |
|---|---|---|---|
| identify | 确认 AsterLink 2.0，错误码 E104 | 产品/版本/错误码 | 不匹配 → 退出并检索适用预案 |
| read_time | 读取设备显示时间，与可信时间比较；只读 | readable；absolute_difference_seconds（非负整数或null） | 无法读取 → 升级；绝对差≤60 → 升级继续查证；>60 → check_sync |
| check_sync | 查看 NTP 同步状态；只读 | synchronized / not_synchronized / unknown | 不同步或未知 → 升级给支持；同步但仍偏差 → 升级 |
| handoff | 汇总已知现象和检查结果 | 支持人员确认已接管 | 结束；不自动重启/改 NTP |

前提和阈值来自预案固定证据块；生成模型可解释，不可修改分支谓词。每一步只接受声明字段；用户贴自由文本时可辅助抽取但必须显示待确认结构，未经确认不能把“可能 70 秒”当确定观察。

readable=true时absolute_difference_seconds必须为非负整数；readable=false时该字段必须为null。设备快90秒和慢90秒均提交绝对差90并进入check_sync；负数输入422，0/60进入停止分支，61进入check_sync。边界和快/慢对称性纳入合同测试。

`RunbookDefinition` 至少包含 id/version、适用产品版本、起始条件、证据锚点、steps、typed observation schema、允许边、terminal states、stop conditions、reviewed_by/reviewed_at。人工编辑预案发布前跑“无悬空边/无不可达终态/无无限环”检查。

首问已做过的检查可通过API的`initial_observations`显式提交（与resume同schema、带confirmed=true），保存为“用户确认自报”后按预案顺序重放允许分支；不能由模型自由推断已完成步骤。自由文本“可能快90秒”只能形成待确认观察，先返回needs_input，确认后才跳过read_time。S11–S14金标使用结构化已确认观察，和纯自由文本验收分开。

## 7. 预算、超时与错误

单 HTTP 交互总 deadline 50s，建议初始预算：检索 2s、重排 8s、闸门 5s、生成 16s、引用处理 2s；路由/改写和网络竞争共用剩余量。并非每阶段都可独立重试至上限。改写前必须预留下一次闸门和最终输出预算，余量不足就给明确缺口，不继续启动收费调用。

SDK 自动重试默认关，由统一调用层控制最多 8 次总尝试（包括格式修复/传输重试/改写），同时受 deadline 和 token/金额额度约束。瞬时 429/5xx 只在预算允许时重试，服从 Retry-After；认证/参数错不重试。所有节点写安全 trace 与 stage 耗时，不记录推理链和密钥。

模型/DB 失败 → 技术错误；证据不足 → 业务拒答；需要用户观察 → pending；安全停止条件 → 人工升级。三者分别统计，避免把基础设施错误混入 RAG 效果指标。

## 8. 人工升级摘要

返回产品/版本、症状与错误码、可确定事实及引用、已完成步骤与观察、未执行步骤、资料缺口/冲突、停止原因、trace_id。摘要标识用户自报信息和文档事实，不把二者混成“已证实”。首版返回结构化摘要和文本，未接工单 API，不声称已通知任何人。

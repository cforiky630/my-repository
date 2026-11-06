# 012｜开发实施计划与交付标准

> 版本 0.1 · 2026-11-06 · 计划面向一名 Python 工程师 + 按需领域审核；不代表工期承诺

## 1. 实施原则

按可验证的纵向链路交付：先能安全上传/解析/引用，再能检索和拒答，再加排查恢复，最后用实验决定混合检索。权限、来源和异步任务是首版组成，不留到“项目做完再补”。每个阶段都有结果文件，不能仅以“装完框架”作为完成。

## 2. 阶段、任务与出口

| 阶段 | 建议工作量 | 实施任务 | 必须交付/出口 |
|---|---|---|---|
| M0 兼容性与基础设施 | 2–3 人日 | VM Compose、SSH、DB角色；锁 Python/框架版本；DeepSeek参数；embedding；parser；checkpoint spike | 环境矩阵、uv.lock、镜像digest、6项 spike记录；没有真实密钥的项标阻塞，不假通过 |
| M1 来源与摄入 | 4–6 人日 | migration、上传流、任务表/租约、原件目录、解析适配、质量报告、节点来源 | MD fixture + PDF样本可逐块回源；失败/重试/审核；无 silent truncation |
| M2 检索与回答 | 4–5 人日 | PGVectorStore/过滤、D0/D1、证据闸门、引用、结构化输出 | 版本/权限隔离；无答案拒答；D0/D1逐题报告；模型故障与文档不足区分 |
| M3 状态与排查 | 3–5 人日 | LangGraph、PG saver、pending/resume、session OCC、一个审核预案 | interrupt后重启恢复；重复/并发反馈不跳步；人工摘要 |
| M4 质量与可运维 | 3–5 人日 | 真实golden、检索CI、RAGAS、失败注入、压测、备份恢复 | 满足002目标或清楚列未达项；运维手册按真实命令更新 |
| M5 受控优化 | 2–4 人日 | BM25中文分词/授权mask、RRF、一次rewrite、消融 | H0/H1/H2报告；有净收益才启用，否则保留D0/D1 |

粗略合计 18–28 人日，不含资料获取、外发审批、模型额度/网络阻塞和组织上线流程；真实扫描页或复杂表格可能显著延长 M1。安排日历时先拿到语料和 VM 资源，不把这张表直接当交付日期。

## 3. M0 的六项必验兼容合同

1. **DeepSeek**：`deepseek-flash`、base_url、明确非思考模式、JSON对象、空白/截断处理、timeout、用量、model返回值；LlamaIndex LLMRerank适配能透传所需参数，且不强制不匹配的全局JSON格式。
2. **Embedding**：真实输出512维、归一化约定、固定HF commit、tokenizer一致、最终输入≤512、中文/英文码检索；模型下载和CPU耗时记录。
3. **PGVectorStore**：固定包的真实DDL/schema、异步检索、generation/document/version过滤、重复ID、删除、HNSW参数、运行时无DDL权限。
4. **BM25**：中文token和领域码、query前scope掩码、持久化/重载与hash；不满足则保持P1功能关闭。
5. **LlamaParse**：小型真实PDF包含表格/扫描/失败页，job提交与轮询、页号、原始产物、失败恢复和付费重复窗口；外发策略门禁。
6. **LangGraph saver**：PostgreSQL schema/setup迁移、thread隔离、interrupt/resume、重启恢复、同步/异步接口；绑定持session advisory lock的专用连接，掉线禁止旧写入；观察received/applied/completed两侧崩溃窗口对账。

每项记录版本、输入、命令、结果、局限和后续决策。SDK 不兼容时调整局部适配器，不能以删权限/删页码/关异常检查来“打通”。

## 4. 目标代码结构（待实现）

```text
src/techdoc/
  main.py                 # FastAPI lifecycle/依赖装配
  settings.py             # 配置校验/秘密处理
  api/                    # routers + HTTP DTO
  application/            # 查询/上传/发布/恢复用例
  ingestion/              # parser适配、规范化、切分、来源
  retrieval/              # dense/sparse/fusion/rerank/证据DTO
  workflow/               # state、nodes、edges、checkpoint装配
  runbooks/               # 审核定义、条件求值、观察schema
  storage/                # 关系仓储、PGVectorStore、文件
  providers/              # DeepSeek、LlamaParse、embedding
  evaluation/             # dataset、确定性metrics、RAGAS adapter
  cli.py                  # doctor/初始化/导入/评估入口
  worker.py               # PG任务队列消费者
alembic/                  # 业务 + 框架存储迁移
tests/{unit,integration,quality,security}/
evals/{datasets,manifests,reports}/
deploy/vm/                # 本次已交付参考配置
docs/                     # 本次已交付设计文档
```

目录按职责划分，不提前拆多个服务。API/worker共用同一代码包和模型指纹，但不同进程与DB角色；infra仍在VM。新增类应隐藏真实复杂性，避免每层只是无意义透传。

## 5. 小任务工作包

| ID | 任务 | 依赖 | 可验收结果 |
|---|---|---|---|
| T-01 | 工程骨架、配置、日志、uv锁 | M0工具可用 | doctor报出安全配置与缺失项，不泄密 |
| T-02 | DB migration与角色合同 | T-01 | 本机非超级用户可连库，API不能建DDL |
| T-03 | upload与artifact store | T-02 | 超限/无权限拒绝，落盘/DB失败可清理 |
| T-04 | worker租约与任务幂等 | T-02 | 重启重领、旧租约不能提交 |
| T-05 | parser与source mapping | T-03/04 | PDF物理页、MD章节、表格来源可定位 |
| T-06 | chunk/embedding指纹 | T-05 | 512维，所有最终输入长度合法，无截断 |
| T-07 | generation构建/审核/发布 | T-06 | 不完整代际不能发布，CAS并发正确 |
| T-08 | scope与dense检索 | T-07 | 两版本/两组不混，向量召回可重放 |
| T-09 | DeepSeek客户端/重排 | T-01/08 | 有界调用、异常降级、用量可见 |
| T-10 | grade/generate/citations | T-09 | 无证据不答，关键事实回源 |
| T-11 | graph + pending/resume | T-10 | 重启恢复/幂等/并发合同 |
| T-12 | E104预案+人工摘要 | T-11 | typed observation、审核版本、无任意命令 |
| T-13 | 检索CI与RAGAS报告 | T-08/10 | 分层指标、冻结数据、差异题 |
| T-14 | 故障注入/备份/压测 | T-07/11/13 | 完整证据包与未达标项 |
| T-15 | BM25/RRF/rewrite实验 | T-13 | 消融后决定是否启用 |

## 6. 完成定义

一个功能完成需要：需求链接、实现和配置、关键合同测试、错误/降级行为、权限检查、必要日志、文档更新、实际运行证据。仅接口返回200或模型能回答一个问题不算完成。

整体试点出口：002的关键验收通过；真实PDF/扫描/表格已审计；API权限无已知泄漏；冻结评估和容错测试可重跑；恢复演练通过；模型费用有记录；用户明确知道本机停机则服务不可用。完整长期服务上线需要常驻应用部署与组织审核，超出当前确认拓扑。

## 7. 主要风险与处理顺序

首要风险是语料/外发许可缺失，其次是解析数字/单位错误、版本混用、恢复副作用、模型时延/额度；框架替换不是默认第一解法。真实资料未到时用合成 fixture 开发契约，不能以合成成绩替代真实质量。每个风险写验证方法和结果，更新013决策，不只写“注意风险”。

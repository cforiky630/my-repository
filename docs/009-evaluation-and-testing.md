# 009｜评估体系、测试与发布闸门

> 版本 0.1 · 2026-11-06 · 所有表格中的指标结果目前均待测；目标见 [002](002-requirements.md)

## 1. 评估分层

| 层 | 输入 | 主要指标 | 能解释的问题 |
|---|---|---|---|
| 解析/来源 | PDF 页、人工关键字段 | 页覆盖、表格字段准确、引用映射、截断次数 | 答案是否在摄入时丢失/变形 |
| 候选召回 | query + 授权快照 | Hit@k、Recall@k、候选覆盖、ANN 对精确召回 | 是否拿到相关资料 |
| 排序/上下文 | 候选与最终证据 | MRR@k、nDCG@k、必要证据组覆盖 | 是否把答案放前面、保留表头和前提 |
| 生成 | 原问题、证据、参考事实 | faithfulness、relevancy、事实/版本/单位准确、引用支持 | 拿对证据之后是否答对 |
| 决策 | 闸门/路由/预案结果 | 拒答召回、误拒率、覆盖率、预案分支正确率 | 是否该回答/追问/停止 |
| 系统 | 故障与负载 | p50/p95/p99、费用、错误、恢复、隔离 | 是否能在真实环境可靠使用 |

最终证据既看可回答性也看必要事实覆盖。Hit@5 高不代表跨章节问题已拿全证据，faithfulness 高也不代表答案完整、版本正确或用户问题已解决。

## 2. 数据集与标注

本次提供 [20 题 smoke JSONL](examples/golden-smoke.jsonl) 与 [合成手册](examples/synthetic-manual.md)，专用于工程验收，不代表真实效果。正式资料到位后建立不少于 80 题：开发 50、独立测试 30，分层覆盖普通事实、错误码、参数表、扫描、跨章节、多版本、无答案、缺条件、排查与恶意文本。测试集不参与 prompt/阈值调优；演示 smoke 不纳入泛化结论。

每条记录：qid、question、product/version、subject_groups、expected_status、answerability、reference、reference_facts、relevant_source_ids、required_evidence_groups、forbidden_facts、expected_next_step、tags。需要扫描页的真实题必须来自实际扫描 PDF，不用 Markdown 中写“扫描页”冒充 OCR 测试。

排查题可有`initial_observations`，评估runner必须原样作为API结构化字段提交，不只传question。S11–S14使用已确认观察；对应的纯自由文本版本另测needs_input，不能通过金标暗中授权模型跳过确认。read_time观察统一绝对时间差，加入负值拒绝、快/慢90秒等价、0/60/61秒边界与不可读取null的合同测试。

标注使用稳定来源锚点（修订+页+块/章节），不使用随切分改变的 chunk ID。评估运行时从 chunk_source 映射；替代证据放入同一个 required_evidence_group，跨组则都要覆盖。不能简单认为“同一页所有 chunk 都相关”，否则会虚增指标。

两名领域人员对高风险参数/预案和全部无答案题交叉标注；资源不足时由一人标、一人抽查，明确记录比例。记录标注指南、争议与版本。LLM 可提候选题，不能独立确定金标；更换解析/原件后检查锚点是否失效。

## 3. 确定性检索指标

对可回答且有 relevant_source_ids 的 N 题：

- `Hit@k = mean(any relevant source in top k))`。
- `MRR@k = mean(1/rank_first)`，top k 未命中贡献 0。
- `Recall@k = mean(|unique relevant sources retrieved| / |gold relevant sources|)`；对 gold 是替代路径的情况另报 evidence-group recall，避免要求检回所有等价段落。
- `EvidenceGroupCoverage@k = mean(covered required groups / required groups)`。
- 有分级相关性时报告 nDCG；未做分级标注不编造 nDCG 质量解释。

同一证据重复 chunk 去重，防 overlap 刷分。分别报告候选 top20、重排 top6、最终上下文 top5/top10；`MRR@10` 使用该阶段真实排序，阶段本来只有 6 个时注明 `n≤6`。不能把召回 MRR 与最终证据 MRR 混比。

无答案/追问题不计入有答案检索指标分母。单独报告“误答无答案题数/无答案题数”“误拒有答案题数/有答案题数”“answered 覆盖率”。所有报告同时列分子分母，80 题也不能代表生产分布。

## 4. RAGAS 选择与输入要求

Faithfulness 使用 response 与 retrieved_contexts 判断答案是否被支持；AnswerRelevancy 使用问题/回答及其所需模型。ContextPrecision 有带 reference 和不带 reference 的变体；必须记录具体类名、版本、输入字段。ContextRecall 要有 `reference` 或 `reference_contexts/IDs`，不能称整套 RAGAS“无需任何参考答案”。依据：[Faithfulness](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/faithfulness/)、[Context Recall](https://docs.ragas.io/en/latest/concepts/metrics/available_metrics/context_recall/)、[指标迁移说明](https://docs.ragas.io/en/v0.4.3/howtos/migrations/migrate_from_v03_to_v04/)。

M0 锁定 RAGAS 版本和 API 家族，避免混用不同代示例。judge 暂用独立 client 的 DeepSeek Flash，judge prompt/模型/参数与业务模型分别记录。模型别名可变、judge 与 generator 同源有偏差，关键事实仍人工核验。判分失败记 missing/error，不计 0 或悄悄从分母删去；评估 token 和费用另计。

对空答案/拒答题不机械运行 answer relevancy/faithfulness 后当完整质量分。单独按 refusal/clarification rubric 判定；对 answered 子集跑 RAGAS。Faithfulness 不等于人工引用支持率，回页链接存在也不等于语义支持。

## 5. CI 中不依赖 LLM 的闸门

三种作业明确区分：

1. **每次 PR 的确定性测试**：ID、来源映射、过滤、RRF、重放与 API 合同，用固定 embedding fixtures 测逻辑。这不能证明线上模型检索质量。
2. **检索质量作业**：冻结语料/标注，真实本地 BGE 模型，临时 PG/pgvector，实际建索引与召回，不调用生成 LLM。模型权重下载并校验 revision，可在受控 runner 缓存。依据 Hit/MRR/evidence coverage 阻断明显回归。
3. **人工触发/定期全链路评估**：DeepSeek + RAGAS + 故障注入，保存逐题报告，费用受限，judge 波动需复核，不因随机小波动自动封锁所有 PR。

初始发布要求 002 的绝对目标，同时相对上一个基线 Hit@5 不下降超过 0.03、MRR@10 不下降超过 0.03；这是待校准容差，不是统计显著性的替代。小样本一题即可造成大波动，因此必须列出差异题与关键场景，权限/版本泄漏和虚构操作为零容忍阻断。

## 6. 消融实验与记录模板

固定 index_generation、embedding 指纹、dataset hash、硬件、并发、prompt、模型参数，比较 D0/D1/H0/H1/H2。BM25 词表、chunk size 与 rerank 不能同时变动；否则无法归因。

| 实验 | Hit@5 | MRR@10 | 证据组覆盖 | 拒答/误拒 | 人工引用支持 | p95 | token/费用 | 降级率 |
|---|---|---|---|---|---|---|---|---|
| D0 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| D1 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| H0 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |
| H1 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 | 待测 |

至少保留 JSONL 逐题：query、金标、候选 ID/rank、RRF/rerank、上下文、回答、引用、闸门决策、错误、时延和用量。报告错误类型与抽样复盘，不只留总均值。对小样本用 paired bootstrap/置信区间辅助解释，不能据一个总分提升 0.01 宣称可靠提升。

## 7. 集成、并发与故障测试

| 测试 | 注入 | 不变量 |
|---|---|---|
| 来源 | PDF 目录印刷页偏移、跨页表、OCR 混淆 | 物理页准确；失败页不得当真 |
| 授权 | 两组、同文档不同权限、运行中撤权 | dense/sparse/外发/历史/下载全路径隔离 |
| 发布 | build 中崩溃、指针 CAS 冲突、BM25 文件丢失 | 线上不出现半代际；失败不切换 |
| worker | lease 过期、旧 worker 回来、重复收费提交窗口 | 无旧租约覆盖；对账可见 |
| checkpoint | interrupt后重启、WAIT已接受而OBS未应用、结果落库前崩溃 | 区分accepted/applied，不丢步骤，不盲目resume两次 |
| 远程模型 | 超时、429、JSON 空白、截断、非法引用 | 有界重试/降级/错误，不能输出未验证答案 |
| 并发 | 两次 resume、反馈键冲突、5 在途查询+摄入 | OCC/幂等正确；API 不被摄入阻塞 |
| 网络 | SSH 断开、PG 重启、连接池耗尽 | readiness 503，恢复后受控重连，已领任务可恢复 |

## 8. 性能测量

分别测纯检索和全链路；固定 50k 节点包络与真实选择性过滤（例如小授权子集、单版本、稀有错误码），cold/warm、1/5 并发和持续负载至少各记录。p99 在样本不足时注明不可靠。语料构造和数据分布随报告提供。

向量查询与精确扫描的 Recall@k 比较属于 ANN 近似质量，不等于用户问题的金标检索召回。记录 VM CPU/RAM/IO、网络 RTT、索引大小、ef_search、迭代扫描设置、线程池、连接池和本机 embedding 时间，避免把网络延迟归因给数据库选型。

## 9. 发布证据包

提交配置锁文件、dataset manifest、原件/解析 hash、迁移版本、逐题结果、汇总/差异题、人工审核记录、故障演练与备份恢复记录。不存在结果就写未运行，不能把本设计的目标表改成“成绩”。

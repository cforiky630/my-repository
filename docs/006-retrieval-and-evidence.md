# 006｜检索、重排、证据闸门与回答

> 版本 0.1 · 2026-11-06 · FR-04/05/06/07/08/13/14；相关：[评估](009-evaluation-and-testing.md)

## 1. 对外契约

`RetrievalRequest` 包含原问题、检索文本、明确的产品/版本与服务端范围；`EvidenceBundle` 包含 generation_id、model/config 指纹、候选来源、最终证据、质量标记、degradations 和逐阶段耗时。框架相似度、RRF 和 LLM 重排分值都保留 `score_type`，不能用一个 score 字段假装可互相比较。

```text
身份/授权 → 版本消歧 → 规范化检索词 → dense(top20)
                                       + BM25(top20，可选)
                              → RRF(top20，可选) → 去重
                              → rerank(top6，可选) → 邻块/表头补充
                              → 证据充分性闸门 → 生成/追问/拒答/排查
```

产品/版本缺失且不同候选版本给出不同结论时必须追问。不能静默用“最新”，除非用户明确请求最新且产品有权威版本映射；回答仍标示版本。

## 2. 基线配置与阶段开关

| 配置 | 召回 | 重排 | 用途 |
|---|---|---|---|
| D0 | dense 20 | 无 | 最低复杂度质量与时延基线 |
| D1 | dense 20 | LLMRerank → 6 | MVP 候选，必须与 D0 对照 |
| H0 | dense 20 + sparse 20，RRF → 20 | 无 | 单独测融合效果 |
| H1 | 同 H0 | LLMRerank → 6 | 混合方案候选 |
| H2 | 同 H1 | 同 H1 + 一次 rewrite | 评估 query rewrite 的独立收益 |

上线选达到质量与成本目标的最简配置。LLM 重排也可能排序错、漏证据或超时，因此 D1/H1 的优势必须实测。所有组使用相同语料、embedding、冻结题、候选预算、最终证据预算和生成模型；另附放开预算的质量上限实验，不能偷偷增加模型调用后归因给 RRF。

## 3. 稠密检索

本机加载固定 revision 的 BGE small 中文 embedding，向量归一化策略固定；document 与 query 使用相同向量空间，但 query instruction 可不同，必须记录配置。query 保留产品、版本、错误码、否定词和单位；embedding 输入超限时以结构化症状和关键词生成短检索文本，确认原始关键实体仍在，不能直接截掉尾部错误码。

先构造当前授权 document_id、generation_id、product_version 过滤，再执行近邻查询；候选在进入任何外部模型前以权威表复核。完全无候选、全部低质量来源、向量不兼容分别作为不同原因记录。cosine 分数只用于排序/校准特征，不是答案可信概率。

## 4. 中文关键词检索与 RRF

技术手册的错误码、参数名、型号、路径和数字有强字面信号。BM25 用中文分词+领域词典，保留原始精确 token；不对英文错误码用破坏性的 stem；查询与文档同一 tokenizer/version。`TLS 1.2`、`E104`、`AL-200`、`timeout_ms` 有独立回归用例。扩展同义词保留原词；不把 2.0 扩成 1.0。

必须验证所锁定 BM25Retriever 对中文 tokenization 和**检索前候选掩码**的真实支持，不假定一个参数就可满足。若不支持 query 时授权子集搜索，首版只对小语料构建临时授权子集索引/受限的授权集合缓存，设置内存上限；否则保持该功能关闭，不能把全局 top20 事后过滤当完整解决方案。缓存键至少包含 generation、授权集合 hash、ACL epoch、tokenizer hash。参考 [BM25Retriever](https://developers.llamaindex.ai/python/framework/integrations/retrievers/bm25_retriever/)。

使用 `QueryFusionRetriever(mode="reciprocal_rerank", num_queries=1)`，显式关闭隐含的多 query 生成，改写由 Graph 管。经典 RRF：`sum(1/(k+rank_r(d)))`，rank 从 1 开始、缺失贡献 0；本项目起点 k=60，实际框架常数/去重实现需在版本锁定时检查，改变常数需自有实现而非假设存在参数。等权基线先跑，之后再验证加权。依据 [官方融合示例](https://developers.llamaindex.ai/python/framework/integrations/retrievers/reciprocal_rerank_fusion/)。

融合按业务 chunk_id 去重，记录 dense_rank、sparse_rank、rrf_rank。高度重复的重叠窗口最多保留一段，不能让同页重叠内容占满 top6。

## 5. LLMRerank：边界与失败

起点候选最多 20，单批 listwise 选择 top6。`LLMRerank.choice_batch_size` 默认/配置可能把列表拆成多批；多批分数未经校准不能称为全局 listwise。本项目尽量单批且控制 token 预算；超预算按固定检索排序裁候选并记录 `rerank_input_capped`，后续再评估独立 cross-encoder。

DeepSeek prompt 带原始问题、检索问题、产品/版本、带短编号的授权证据，要求只选给定编号。解析结果验证编号存在、唯一、分值合法和覆盖必要表格。编号是候选局部编号，不是页码或文档 ID。框架 `_postprocess_nodes` 若为同步远程调用，放有界线程池并设 SDK 连接/读/总截止时间，不能阻塞 FastAPI 事件循环；取消协程不等于底层收费请求已取消。依据 [LLMRerank API/源码](https://developers.llamaindex.ai/python/framework-api-reference/postprocessor/similarity/)。

超时、429、空返回、解析错、候选缺失任一发生，保留原始基础排序、标记明确原因；再次通过证据闸门，不能标记失败却继续消费半截重排结果。

## 6. 证据闸门

**置信度是可审计的证据判定，不是某个相似度阈值或模型自信度。** 分两层：

1. 确定性约束：权限/代际/版本匹配；来源可回溯；候选非空；关键页不是未审核失败页；错误码和型号不冲突；预案有审核版本。
2. 结构化语义审核：DeepSeek 按原始问题判断哪些必要事实被支持、哪些缺失、是否有冲突，返回给定 evidence_id 和短理由。返回四类，不要求其给概率。审核服务失败属于依赖失败，不作为“语料不足”统计。

```json
{
  "decision": "partial",
  "supported_evidence_ids": ["ev-1"],
  "missing_facts": ["设备当前时间与可信时间的差值"],
  "conflicts": [],
  "next_action": "ask_user",
  "reason_codes": ["missing_observation"]
}
```

`sufficient` → 生成或进入有依据的预案；`partial` 且缺用户现场信息 → 追问；可检索信息缺失且 rewrite 尚未执行 → 改写一次再检索；`conflicting` → 版本消歧/人工；`insufficient` → 拒答/升级。若不确定，保守输出缺口，不将没有证据的推测当操作指导。

相似度下限、覆盖特征和审核提示词使用开发集校准，按版本/表格/扫描分层看误拒与误答；保留独立测试集，不能调到测试题全部通过再宣称泛化。

## 7. 上下文组装与生成

每条证据包含 evidence_id、产品版本、标题、实际页/章节、原文、质量标记。表格行必须带表头；必要邻块仅在同修订、当前授权和上下文预算允许时加入，并产生独立来源。总上下文起点约 6,000 中文字符、最多 8 个证据片段，准确限制还须以供应商 tokenizer/保守估计检查，超限整块裁减，不能截断关键警告。

输出以“适用版本 → 文档结论 → 条件/步骤 → 证据引用 → 仍缺什么”为结构。关键参数、故障原因、操作步骤各自关联 evidence_id；在界面中显示如 `[C1]`，页码由服务端根据 source block 渲染，不能从模型输出直接相信。

返回前做引用检查：所有 citation_id 必须在允许证据集合；原文 quote 必须能在规范化来源定位；数字/单位/否定语义需额外规则或抽查；LLM 语义核验能降低风险但不能证明完全正确。引用无效时最多一次受预算约束的修复，仍无效则拒答/升级；不能删掉引用后把原答案照发。

## 8. 降级矩阵

| 故障 | 允许行为 | 必须展示/记录 |
|---|---|---|
| BM25 索引未加载/失败 | dense-only，再过闸门 | `sparse_unavailable`、配置与代际 |
| dense embedding/向量检索失败 | 首版返回 503；未评估 sparse-only 不启用 | `dense_unavailable`，可重试性 |
| rerank 失败 | 原始 dense/RRF 排序，再过闸门 | `rerank_timeout/invalid_output/rate_limited` |
| 证据审核失败 | 503，不借裸 LLM 生成 | `evidence_grader_unavailable` |
| 无相关资料 | 业务 refused 或建议人工 | `no_supporting_evidence`，不是模型故障 |
| 生成失败 | 503，已有证据留给重试 | `generation_unavailable`，trace_id |
| 权限不明/撤权 | 拒绝受保护内容 | 安全审计；不返回存在性线索 |

## 9. 调优诊断顺序

先确认原件是否含答案 → 解析是否保真 → chunk 是否保留表头/前提 → 版本/权限是否过度过滤 → embedding 是否截断/不适配 → 召回是否足够 → 排序/重排是否丢答案 → 上下文是否被裁 → 生成是否引用正确。检索失败不先靠加 Agent 或换更大 LLM 掩盖。

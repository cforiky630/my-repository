# 004｜文档摄入、切分与来源保真

> 版本 0.1 · 2026-11-06 · 关联需求 FR-01/02/03/11；相关：[数据模型](005-data-model.md)

## 1. 数据不变量

1. 原始文件不可变，以 SHA-256 标识；文档逻辑 ID、修订 ID、摄入尝试和索引代际分别建模。
2. 页码来自解析器/原文件结构，章节来自已存的结构块；模型不能编造页码。
3. 清洗和切分后的内容仍能映射回原始页块。表格摘要、图片 caption 是派生内容，不能替代原始数值证据。
4. 新修订没有通过页完整性、质量与引用检查时，不能进入发布代际。
5. 审核、模型参数和解析选项都是版本化输入；同文件换解析参数允许形成新修订，不覆盖旧结果。

## 2. 端到端步骤与持久化点

| 步骤 | 输入/输出 | 持久化与失败语义 |
|---|---|---|
| receive | 文件流 → 临时文件 | 限大小、扩展名/MIME/magic 检查；服务器生成文件名 |
| store | 临时文件 → 内容寻址原件 | 同文件系统原子 rename；记录 hash、字节数；之后事务写修订/任务 |
| inspect | PDF 结构、页数、文本密度 | 加密/损坏/超限拒绝；低文本页仅作 OCR 路由线索 |
| parse | 原件 → 原始解析产物 | 本地结构化 PDF 读取或 LlamaParse；保存 provider job_id、选项和响应 |
| normalize | 解析输出 → 页/块/表格 | 存来源映射、空页/失败页、质量标记；不丢原始响应 |
| review | 质量报告 → ready/needs_review | 异常、重要表格、扫描页抽查；未确认不能自动放行 |
| chunk | 结构块 → LlamaIndex Nodes | 确定 ID、chunk policy 和映射；先于 embedding 验证长度 |
| build | Nodes → 向量/BM25/manifest | 写新代际，校验期望数量/来源/哈希；不改在线指针 |
| publish | ready 代际 → active | 管理接口在短事务原子切指针，见 005 |

文件落盘成功而 DB 失败会留下孤儿文件，周期清理只移除超过保留窗口且无引用的对象；不能先提交 DB 再假装原件一定存在。

## 3. 解析策略

PDF 首版以 LlamaParse 作为复杂布局/扫描主路径；本地 PyMuPDF 用于页数、文本密度、渲染和抽检。可为结构简单的文本 PDF 对照本地解析，只有质量达到同一验收标准才切换。不要仅凭每页字符少就断言“扫描页”：封面、图片页也可能少字。

解析适配器返回自有 `ParsedDocument`。LlamaParse 当前返回按页 markdown/items/metadata 等格式，具体可用项与请求参数、服务层级和版本有关，M0 用一个表格页、一个扫描页、一个失败页验证后固定选项。页连接必须按源 `page_number`，不能按返回数组下标，见 [官方响应格式](https://developers.llamaindex.ai/llamaparse/parse/guides/response-format/)。

MD/TXT 用 `SimpleDirectoryReader` 或明确的单文件 reader 读取后，再按标题/段落构建块。它们没有真实 PDF 页码，引用格式为章节和行区间；不把分页渲染产生的页号当原件页号。

若资料禁止外发，禁用 LlamaParse，摄入返回 `external_processing_not_allowed` 或走经批准的本地 OCR/布局适配器。DeepSeek 的视觉能力可作为后续人工辅助复核，首版不自动把整本 PDF 改走视觉模型。

## 4. 统一来源模型

```json
{
  "document_id": "manual-asterlink",
  "revision_id": "rev-2.0-a",
  "source_block_id": "v2-p3-table-errors-row-e104",
  "media_type": "application/pdf",
  "physical_page": 3,
  "printed_page_label": "2-1",
  "section_path": ["故障排查", "E104"],
  "block_type": "table_row",
  "text": "错误码 E104；含义：设备时间偏差过大；先读取设备时间。",
  "char_span": [0, 36],
  "bbox": null,
  "quality_flags": [],
  "parser_run_id": "parse-run-a"
}
```

以上为结构示例，字符区间在实际产物上计算，不以例子中的数字为断言。`physical_page` 为从 1 开始的 PDF 文件页；印刷页号是可空字符串，允许 `iv/A-3`。默认展示“PDF 第 3 页，印刷页 2-1，故障排查/E104”。

内部 `char_span` 是规范化块文本的 Unicode code point 半开区间 `[start,end)`。服务商提供 UTF-8 byte offset 时单独存 `raw_byte_span` 并转换，保留源文本 hash；浏览器 JavaScript 使用 UTF-16 时也要转换。清洗后不能继续套用清洗前的字符偏移。

bbox 只在服务真实返回且已验证时使用，记录坐标系、页宽高和旋转。缺 bbox 可回页，不伪造精确高亮。依据 [布局与坐标说明](https://developers.llamaindex.ai/llamaparse/parse/features/layout-and-bounding-boxes/)。

## 5. 清洗与结构处理

- 仅删除经跨页重复检测并抽查确认的页眉页脚；保留警告、单位、否定词、错误码、步骤编号。
- 展示文本保持原样；单独生成 `search_text` 做 Unicode 兼容归一化、空白处理、别名扩展。`E-104/E104` 只有领域词典确认等价才映射。
- 表格保留完整原始 HTML/markdown/单元格。检索序列化重复表头，如“版本=2.0；字段=超时；默认=30 s；上限=120 s”。不能只嵌入一行孤立的 `30/120`。
- 大表按行组切分，每组保留列名、表名和来源行；跨页表先按物理页保留证据，再以 `table_group_id` 关联，不让合并表的第一页覆盖后续行真实来源。
- 代码块、配置项、警告和短步骤优先整体保留；长代码按结构/行切，保留行号。相关前提不足时检索阶段允许补充相邻授权块。
- 图片 caption 标 `derived=true`，关联原图页。关键阈值、线路接法和安全指令必须回原图/原表复核，caption 不可单独支撑。

## 6. 切分策略与 embedding 兼容

先按版本→章节→页/表格/步骤结构切块，再对过长文本用 `SentenceSplitter`；首版不跨 PDF 页拼正文 chunk，代价是跨页语义需在检索时扩展邻块。参数起点为正文 384 token、overlap 48，使用 embedding 对应 tokenizer 计数，保留 tokenizer revision。API 实际参数为 `chunk_overlap`，不是 `overlap`，见 [SentenceSplitter](https://developers.llamaindex.ai/python/framework-api-reference/node_parsers/sentence_splitter/)。

BGE small 输入上限 512，**最终 embedding 字符串**（必要标题/章节前缀 + 正文 + special tokens）必须不超过 512；正文 384 不是“自动安全”的保证。额外元数据只选择有检索价值的产品/章节，预算先留 64 token，仍超限则再分割或减少前缀，禁止 silent truncation。表格行本身超限则分列组并重复主键列，不能截去列名/单位。

LlamaIndex Node 明确设置稳定 `id_` 与 metadata；避免默认把全部元数据拼入 embedding。`excluded_embed_metadata_keys` 和 `excluded_llm_metadata_keys` 分别配置；hash、ACL、存储路径、任务日志不进入语义文本。

ID 规则：`chunk_id=SHA256(revision_id + chunk_policy_hash + source_block_id + slice_range + content_hash)`；向量在多代际重用同 chunk 时使用 `vector_node_id=SHA256(generation_id + chunk_id)`，metadata 同时保留两者，避免 PGVectorStore upsert 覆盖旧代际。融合去重按 `chunk_id`，不是向量行 ID。

## 7. 摄入质量闸门

必须满足：原件页数与解析页清单一致；每页有 success/blank/reviewed/failed 状态；每个 chunk 有可回溯来源；关键表格的数值、单位、行列标题抽查通过；字符异常/阅读顺序问题已处理；所有生成向量长度和维度正确。

初版对目录命中的故障码/参数页、所有扫描页、所有关键参数表人工检查；其他文本页抽查 10% 且至少 5 页。这是试点抽查政策，按真实质量调整。人工审核记录 reviewer、时间、范围和处理意见。无供应商 OCR confidence 时只写启发式 `quality_flags`，不发明数值置信度。

`needs_review` 不等于不可用的所有资料；已发布旧修订仍可用。若决定接受缺页修订，必须显式标记 coverage gap、审批者与排除范围，在问答中阻止对缺页内容给确定回答。

## 8. 幂等、缓存与重建

解析缓存键包含组织/资料边界、文件 hash、parser/provider/version、选项 hash；embedding 缓存键包含 embedding 字符串 hash 和完整模型指纹。不得用文件名或 mtime 去重。云端提交超时但未知是否成功时，先按已存 job_id 查询/对账；没有幂等能力时不无限重发收费任务。

每次产物保留 manifest：原件 hash、修订、页数/失败页、解析/清洗/切分指纹、chunk 清单、embedding 模型 revision、维度、向量数、构建时间和审阅者。IngestionPipeline 可提供 transformation/cache 机制，但**业务版本、ACL、发布与外部任务对账由应用负责**，不能只依赖框架 docstore hash。参考 [Ingestion Pipeline](https://developers.llamaindex.ai/python/framework/module_guides/loading/ingestion_pipeline/)。

## 9. 实施验证

用真实 20–30 页样本逐页检查文本、表格、扫描和横向版式；留存 parser 原始响应。比较 256/384 与不同 overlap，报告召回、证据完整性、截断次数和成本，不把任何 chunk size 宣称为通用最佳值。

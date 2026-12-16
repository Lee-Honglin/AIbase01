# 半导体年报检索问答（RAG）

从巨潮资讯网下载 **12 家 A 股半导体公司 2025 年年度报告全文**，还原正文与表格，切块携带
公司 / 章节 / 页码元数据，建立 **BM25 + 向量** 双索引，并提供带出处答案的本地问答页面。

> 语料：12 家公司、2,761 页、8,538 个检索块、15,255 个向量窗口（PDF、抽取结果、索引与模型缓存合计约 200 MB）。
> 评测：10 道题（7 道单公司题 + 3 道跨公司全景题）全部答对，详见 [eval/report.md](eval/report.md)。

## 目录结构

```
semi_rag/
├── config.py                    # 12 家公司、报告年份与路径配置
├── requirements.txt
├── scripts/
│   ├── download_reports.py      # 巨潮资讯 API 查年报并下载 PDF
│   ├── extract_pdf.py           # PyMuPDF 抽取正文 + 表格 → 结构化 chunk
│   ├── build_index.py           # 建立 BM25 倒排 + BGE 向量索引
│   ├── evaluate.py              # 跑 10 道评测题，保存召回块与回答
│   ├── finalize_eval.py         # 人工复核标注 → results.json / report.md
│   └── md_to_pdf.py             # report.md → HTML → PDF（本机 Chrome headless）
├── engine/
│   ├── tokenizer.py             # jieba 搜索模式 + 英文/数字 tokenizer
│   ├── bm25.py                  # 纯 Python BM25（支持公司过滤）
│   ├── vector.py                # BAAI/bge-small-zh-v1.5 分窗向量 + max-pool
│   ├── retriever.py             # RRF 混合检索、公司识别、全景检索改写
│   ├── llm.py                   # Anthropic 兼容 DeepSeek 调用（可降级）
│   └── qa.py                    # 上下文组织、引用约束、降级回答
├── app/
│   ├── server.py                # 标准库 HTTP 服务（/api/ask、/pdf/<code>）
│   └── static/index.html        # 单页问答界面（无外部依赖）
├── eval/
│   ├── questions.json           # 10 题 + 标准答案 + 关键事实 + 标准证据
│   ├── results_raw.json         # 评测原始输出（含完整召回块）
│   ├── results.json             # 复核后的逐题结果（含判定与错误分析）
│   ├── report.md                # 完整评测报告（逐题召回块列表）
│   ├── report.html              # 报告 HTML 版（md_to_pdf.py 生成）
│   └── report.pdf               # 报告 PDF 版（A4 打印排版，约 29 页）
└── data/                        # 运行产物（PDF、抽取 JSONL、索引、模型缓存）
    ├── pdf/                     # 年报 PDF + reports_manifest.json
    ├── extracted/               # {code}.jsonl（每个 chunk 带元数据）
    ├── index/                   # chunks.jsonl / bm25.pkl / vectors.npy ...
    └── models/                  # fastembed ONNX 模型缓存
```

## 选样公司

覆盖半导体产业链：晶圆代工、设备、设计、封测、材料。

| 代码 | 简称 | 环节 | 2025 年报 |
|---|---|---|---|
| 688981 | 中芯国际 | 晶圆代工 | 2025 年年度报告 |
| 688347 | 华虹公司 | 晶圆代工 | 2025 年年度报告（修订版） |
| 002371 | 北方华创 | 半导体设备 | 2025 年年度报告 |
| 688012 | 中微公司 | 半导体设备 | 2025 年年度报告 |
| 688072 | 拓荆科技 | 半导体设备 | 2025 年年度报告 |
| 603501 | 韦尔股份 | 芯片设计-CIS | 2025 年年度报告 |
| 603986 | 兆易创新 | 芯片设计-存储/MCU | 2025 年年度报告 |
| 688008 | 澜起科技 | 芯片设计-接口 | 2025 年年度报告 |
| 002049 | 紫光国微 | 芯片设计-安全/FPGA | 2025 年年度报告 |
| 600584 | 长电科技 | 封装测试 | 2025 年年度报告 |
| 688126 | 沪硅产业 | 半导体材料-硅片 | 2025 年年度报告 |
| 300661 | 圣邦股份 | 芯片设计-模拟 | 2025 年年度报告 |

全部 PDF 及其下载 URL、公告日期、SHA-256 记录在 `data/pdf/reports_manifest.json`。

## 快速开始

以下命令均在仓库根目录 `AIbase01/` 下执行（复用根目录 `.venv`；也可为本项目单建 venv）。

```bash
# 1. 安装依赖
.venv/bin/pip install -r semi_rag/requirements.txt

# 2. 下载 12 份年报（已存在则跳过）
.venv/bin/python -I semi_rag/scripts/download_reports.py

# 3. 抽取正文/表格并切块（约 2 分钟）
.venv/bin/python -I semi_rag/scripts/extract_pdf.py

# 4. 构建 BM25 + 向量索引（首次会下载约 90 MB 的 BGE 模型）
.venv/bin/python -I semi_rag/scripts/build_index.py

# 5. 启动问答页面
.venv/bin/python -I semi_rag/app/server.py --port 8765
# 浏览器打开 http://127.0.0.1:8765
```

> 模型下载默认走镜像 `HF_ENDPOINT=https://hf-mirror.com`（在 `engine/vector.py` 中设置），
> 如可直连 HuggingFace 可覆盖该环境变量后手动重新执行第 4 步（会使用 `data/models` 缓存）。

### 运行评测

```bash
.venv/bin/python -I semi_rag/scripts/evaluate.py            # 调 LLM 跑 10 题
.venv/bin/python -I semi_rag/scripts/finalize_eval.py       # 生成 results.json / report.md
```

`evaluate.py --no-llm` 可只做检索评估（不调用 LLM，使用原文片段降级回答）；`--ids Q8,Q9` 可只重跑指定题。

生成 PDF 版报告（使用本机 Chrome/Chromium headless 打印）：

```bash
.venv/bin/python -I semi_rag/scripts/md_to_pdf.py
# 输出 eval/report.html 与 eval/report.pdf
```

评测结果见 [eval/report.md](eval/report.md) 与 [eval/report.pdf](eval/report.pdf)。

## 方法说明

### 1. 下载（`download_reports.py`）

- 通过巨潮资讯网 `topSearch/query` 用证券代码换取 `orgId`，再用 `hisAnnouncement/query` 检索年报；
- 过滤摘要、英文版、港股公告、问询回复、提示性公告等，优先选“修订版”；
- 从 `static.cninfo.com.cn` 下载 PDF 并生成 manifest。

### 2. 抽取与切块（`extract_pdf.py`）

- **正文**：PyMuPDF `get_text("blocks")` 按阅读顺序取文本块；先统计跨页高频短行，
  自动剔除公司名页眉与 `X / N` 页码页脚。
- **表格**：`page.find_tables()` 识别表格，转成标准 Markdown 表格（第一行为表头），
  与表格区域重叠的文字块不重复输出；超长表格按行切分并重复表头。
- **章节识别**：支持 `第X节`（含“第三节”和标题分两行的情况）、`一、`/`（一）`
  两级标题；跳过目录中的点线行。
- **切块**：正文目标 750 字、上限 1050 字（按句号/分号切分）；表格块调用独立切分。
  每块元数据含 `chunk_id / company / code / segment / report_year / chapter / section /
  page / type / header / content / source_url / pdf_file`，`text = header + "\n" + content`。
- **已知限制**：中微公司前 17 页为图片型页面（无文字层，未做 OCR，正文与财务章节完整）；
  部分复杂合并表头的表格在 Markdown 中会有空列，但数据行保留。

### 3. 索引（`build_index.py`）

- **BM25**：`engine/tokenizer.py` 对中文用 jieba 搜索模式分词，英文/数字保留并转小写，
  数字去千分位逗号；实现 Okapi BM25（k1=1.5，b=0.75），支持按公司过滤。
- **向量**：`BAAI/bge-small-zh-v1.5`（fastembed ONNX，512 维）。由于模型最大 512 token，
  把每个 chunk 切成 ≤440 字的窗口（表格窗口重复表头），保存 15,255 个归一化向量；
  检索时对同一 `doc_id` 的窗口取 max-pool。
- **混合检索**：BM25 top-L 与向量 top-L 用 RRF（k=60）融合；`qa.py` 默认单公司取 top-12。

### 4. 查询理解与全景题（`retriever.py`）

- 识别问题中的公司名/别名/代码：单公司问题自动加公司过滤；
- 识别“各公司/哪些公司/排名/对比/最高/最低/分别”等词或提及 ≥2 家公司时进入**全景模式**：
  - 把原问题改写为年报标准章节词（例如 `主要会计数据 2025年 2024年 营业收入 比上年同期增减`）；
  - 对 12 家公司分别做 BM25 + 向量混合检索，每家取前 2 块交错合并（共 24 块）；
  - 这样避免“12 家/哪家最高”等口语词稀释检索，保证每家公司的主要会计数据表进入上下文。

### 5. 回答与页面（`qa.py`、`app/`）

- Prompt 强制要求：只依据检索资料、每个关键数字/结论后标注 `[编号]`、跨公司题列表对照、
  单位与口径保持原文、资料不足要明说。
- LLM 配置顺序：环境变量 `SEMI_RAG_LLM_*` > `ANTHROPIC_AUTH_TOKEN / ANTHROPIC_BASE_URL` >
  `~/.claude/settings.json` 的 `env`；默认模型 `deepseek-chat`。未配置或调用失败时自动降级为原文片段。
- 页面支持：公司范围下拉（自动/指定/全部）、检索方式切换（混合/BM25/仅向量）、
  LLM 开关、示例问题、回答 Markdown 渲染（表格/列表）、可点击 `[n]` 引用、
  来源卡片（章节、页码、融合/BM25/向量分数与排名、展开原文）、
  新窗口打开本地 PDF 跳到对应页（`/pdf/<code>#page=N`）、检索调试信息。

### 数据与索引规模

| 指标 | 数值 |
|---|---|
| 公司数 | 12 |
| 年报 PDF 页数 | 2,761 |
| 检索块 | 8,538（正文 4,695 / 表格 3,843） |
| 向量窗口 | 15,255（512 维） |
| BM25 词项 | 47,783 |

（正文/表格块数按 `data/extracted/extraction_stats.json` 统计：正文 4,695、表格 3,843。）

## 评测结果

见 [eval/report.md](eval/report.md)。摘要：

- 10 道题全部判定为正确，关键事实覆盖率均为 100%；
- 3 道全景题在首轮因逐公司检索被口语词带偏而失败（证据覆盖 5/12、7/12、7/12），
  加入全景查询改写并逐公司召回后达到 12/12；
- 报告逐题记录了召回块（chunk_id、公司、页码、章节、类型、融合分/BM25/向量排名）
  以及发现的小问题（跨页续块、主表排名、单位口径等）。

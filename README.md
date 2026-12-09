# pdf-ocr-kit

一套面向中文/中英混排扫描版 PDF（教材、讲义、技术书籍）的轻量化数字化工具集，包含两大核心工作流：

1. **无损双层可搜索 PDF 构建**（`scripts/build_dual_layer_pdf.py`）：100% 保留原始扫描页面画质，通过 RapidOCR 生成可复制、可搜索的透明文字层，并注入多级书签、目录页可点击跳转链接与页码标签。
2. **MinerU Markdown 知识库清洗与拆章**（`scripts/clean_mineru_md.py`）：将 MinerU 解析出的原始 Markdown（含 LaTeX 公式与 base64 插图）清洗为适合 Obsidian、LLM 与 RAG 的结构化知识库。

## 核心特性

### 1. 双层可搜索 PDF（`build_dual_layer_pdf.py`）
- **视觉完全无损**：不重采样原始扫描图像，仅叠加 PDF 不可见文字层（`render_mode=3`）。
- **宽度校准对齐**：基于真实中文字体度量计算每行文本的水平缩放比例，提升划词复制与检索体验。
- **防误翻转 + 多进程缓存**：默认关闭方向分类器（`use_cls=False`）避免正立扫描教材出现 180° 误翻转；支持多进程并行 OCR 并将结果缓存至 JSON，便于微调目录或字体后秒级重打包。
- **完整阅读导航**：根据 TOC JSON 自动注入多级书签（PDF Outline）、目录页可点击跳转区域（`LINK_GOTO`）以及前言罗马数字 / 正文阿拉伯数字页码标签（Page Labels）。
- **字体子集化压缩**：自动对嵌入的 CJK 字体执行 `subset_fonts()` 并压缩输出 PDF。

### 2. MinerU Markdown 知识库后处理（`clean_mineru_md.py`）
- **Base64 插图外置**：提取内联 `data:image/...;base64` 图片至 `images/` 目录，显著减小 Markdown 文件体积。
- **目录级联规范化**：依据校对后的 TOC JSON 自动修正一/二/三级标题层级，并过滤孤立的页眉/页脚页码行。
- **单文件 + 分章双输出**：同时产出完整单文件版知识库、按章拆分的独立 `.md` 文件（自动修正相对图片路径）及总览 `README.md`。

## 目录结构

```text
pdf-ocr-kit/
├── scripts/
│   ├── build_dual_layer_pdf.py   # RapidOCR + PyMuPDF 双层可搜索 PDF 构建脚本
│   ├── clean_mineru_md.py        # MinerU Markdown 清洗、提图与分章工具
│   └── toc_linear_algebra.json   # 示例：目录与页码偏移配置文件
├── requirements.txt
└── README.md
```

## 快速开始

### 环境安装

建议使用 Python 3.10+：

```bash
python -m venv .venv

# Windows (PowerShell)
.\.venv\Scripts\Activate.ps1
# Linux / macOS
# source .venv/bin/activate

pip install -r requirements.txt
```

> **提示**：
> - Windows 下如需 DirectML GPU 加速，可将 `onnxruntime` 替换为 `onnxruntime-directml`。
> - 脚本默认在 Windows 上自动查找 `simhei.ttf` / `simfang.ttf` / `simkai.ttf` / `simsun.ttc`；在 Linux/macOS 上请通过 `--font` 指定中文字体路径（如 Noto Sans CJK / Source Han Sans）。

### 1. 构建双层可搜索 PDF

```bash
python scripts/build_dual_layer_pdf.py \
  --input "input.pdf" \
  --output "output/book_searchable.pdf" \
  --cache "output/_cache/rapidocr_pages.json" \
  --toc "scripts/toc_linear_algebra.json" \
  --dpi 200 \
  --workers 4
```

常用参数说明：
- `--input`：源扫描 PDF 路径（必填）
- `--output`：输出双层 PDF 路径（必填）
- `--cache`：RapidOCR 识别缓存 JSON 路径，支持断点续跑与秒级重打包（必填）
- `--toc`：可选目录配置 JSON，用于生成书签、目录页跳转链接和页码标签
- `--dpi`：OCR 渲染分辨率，默认 `200`
- `--workers`：并行 OCR 进程数，默认 `4`
- `--font`：自定义 CJK `.ttf` / `.ttc` 字体路径
- `--start-page` / `--end-page`：仅处理指定页码区间（便于小范围测试）

### 2. 清洗 MinerU Markdown 知识库

使用 [MinerU](https://github.com/opendatalab/MinerU) 将扫描 PDF 解析为原始 `.md` 后，运行：

```bash
python scripts/clean_mineru_md.py \
  --input "output/mineru_kb/raw.md" \
  --output "output/mineru_kb/book_kb_full.md" \
  --chapters-dir "output/mineru_kb/chapters" \
  --toc "scripts/toc_linear_algebra.json"
```

输出目录结构示例：

```text
output/mineru_kb/
├── README.md          # 分章导航索引
├── book_kb_full.md    # 清洗后的完整单文件知识库
├── chapters/          # 按一级标题拆分的分章 Markdown
└── images/            # 从 base64 提取的独立插图文件
```

## TOC 配置格式

可参考 [`scripts/toc_linear_algebra.json`](./scripts/toc_linear_algebra.json)：

```json
{
  "page_offset": 8,
  "toc_pages": [6, 7, 8],
  "entries": [
    [1, "封面", 1],
    [1, "前言", 5],
    [1, "目录", 6],
    [1, "第 1 章 行列式", 9],
    [2, "1.1 二阶与三阶行列式", 9]
  ]
}
```

- `page_offset`：正文第 1 页之前的 PDF 前置页数（用于设置前置罗马页码与正文阿拉伯页码）。
- `toc_pages`：印刷目录所在的 PDF 物理页码列表（1-based），脚本会在这些页面上自动匹配并挂载可点击跳转链接。
- `entries`：书签列表，每项为 `[层级, 标题, PDF物理页码]`。

## License

[MIT](./LICENSE)

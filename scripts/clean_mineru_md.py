#!/usr/bin/env python3
"""
Post-process MinerU Markdown output for《线性代数讲义》into a clean knowledge base:
- Extracts inline base64 data:image URIs to images/*.png so Markdown stays lightweight & LLM/Obsidian-friendly.
- Normalizes chapter / section / subsection heading levels against verified TOC.
- Keeps Appendix B's per-chapter answer headings as H2 so Appendix B stays intact.
- Outputs both a complete single-file Markdown knowledge base and per-chapter Markdown files.
"""

from __future__ import annotations

import argparse
import base64
import json
import re
from pathlib import Path


def clean_heading_key(text: str) -> str:
    return re.sub(r"[\s\*（）()，,、\.]+", "", text).lower()


def build_toc_level_map(toc_entries: list[list]) -> dict[str, tuple[int, str]]:
    mapping: dict[str, tuple[int, str]] = {}
    for lvl, title, _ in toc_entries:
        if title in ("封面", "目录"):
            continue
        mapping[clean_heading_key(title)] = (lvl, title)
    return mapping


def extract_base64_images(raw_md: str, images_dir: Path) -> tuple[str, int]:
    """Replace embedded data:image/...;base64,... URIs with real image files under images_dir."""
    images_dir.mkdir(parents=True, exist_ok=True)
    counter = 0

    pattern = re.compile(r"data:image/(png|jpe?g|webp|gif);base64,([A-Za-z0-9+/=\r\n]+)")

    def _repl(match: re.Match[str]) -> str:
        nonlocal counter
        counter += 1
        ext = match.group(1).lower()
        if ext == "jpeg":
            ext = "jpg"
        b64_data = re.sub(r"\s+", "", match.group(2))
        fname = f"img_{counter:03d}.{ext}"
        (images_dir / fname).write_bytes(base64.b64decode(b64_data))
        return f"images/{fname}"

    updated = pattern.sub(_repl, raw_md)
    return updated, counter


def normalize_markdown(raw_md: str, toc_entries: list[list]) -> str:
    toc_map = build_toc_level_map(toc_entries)
    lines = raw_md.splitlines()
    out_lines: list[str] = []

    page_num_re = re.compile(r"^\s*[·\.\-—]?\s*\d{1,3}\s*[·\.\-—]?\s*$")
    roman_num_re = re.compile(r"^\s*[·\.\-—]?\s*[ivxIVX]{1,6}\s*[·\.\-—]?\s*$")
    heading_re = re.compile(r"^(#{1,6})\s+(.*)$")
    chap_pat = re.compile(r"^第\s*([1-7一二三四五六七])\s*章\s*(.*)$")
    sec3_pat = re.compile(r"^(\d+\.\d+\.\d+\*?)\s+(.+)$")
    sec2_pat = re.compile(r"^(\d+\.\d+\*?|[AB]\.\d+)\s+(.+)$")
    ex_pat = re.compile(r"^习题[一二三四五六七]$")
    app_pat = re.compile(r"^附录\s*([AB])\s*(.+)$")

    in_code_block = False
    in_appendix_b = False
    seen_front_title = False

    for line in lines:
        if line.strip().startswith("```"):
            in_code_block = not in_code_block
            out_lines.append(line)
            continue
        if in_code_block:
            out_lines.append(line)
            continue

        stripped = line.strip()
        # Drop isolated page numbers
        if page_num_re.match(stripped) or roman_num_re.match(stripped):
            continue

        m = heading_re.match(stripped)
        candidate = m.group(2).strip() if m else stripped
        key = clean_heading_key(candidate)

        # Collapse duplicate cover/title headings before 前言
        if candidate == "线性代数讲义":
            if not seen_front_title:
                seen_front_title = True
                out_lines.append("# 线性代数讲义（封面与版权页）")
            continue

        if key in toc_map:
            lvl, canonical = toc_map[key]
            if canonical.startswith("附录 B"):
                in_appendix_b = True
            out_lines.append(f"{'#' * lvl} {canonical}")
            continue

        if m:
            cm = chap_pat.match(candidate)
            if in_appendix_b and cm:
                # Inside Appendix B (exercise answers), "第 1 章".."第 7 章" are subsections (H2)
                out_lines.append(f"## {candidate}")
            elif cm and cm.group(2).strip():
                out_lines.append(f"# {candidate}")
            elif app_pat.match(candidate) or candidate in ("前言", "参考文献"):
                if candidate.startswith("附录 B") or candidate.startswith("附录B"):
                    in_appendix_b = True
                out_lines.append(f"# {candidate}")
            elif sec3_pat.match(candidate):
                out_lines.append(f"### {candidate}")
            elif sec2_pat.match(candidate) or ex_pat.match(candidate):
                out_lines.append(f"## {candidate}")
            else:
                out_lines.append(line)
        else:
            out_lines.append(line)

    cleaned = "\n".join(out_lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip() + "\n"
    return cleaned


def split_chapters(cleaned_md: str, chapters_dir: Path) -> list[tuple[str, str]]:
    chapters_dir.mkdir(parents=True, exist_ok=True)
    # Remove stale chapter markdown files before rewriting
    for old in chapters_dir.glob("*.md"):
        old.unlink()

    lines = cleaned_md.splitlines()
    sections: list[tuple[str, list[str]]] = []
    cur_title = "封面与版权页"
    cur_buf: list[str] = []

    for line in lines:
        if line.startswith("# "):
            if cur_buf and any(l.strip() for l in cur_buf):
                sections.append((cur_title, cur_buf))
            cur_title = line[2:].strip()
            cur_buf = [line]
        else:
            cur_buf.append(line)
    if cur_buf and any(l.strip() for l in cur_buf):
        sections.append((cur_title, cur_buf))

    written: list[tuple[str, str]] = []
    for idx, (title, buf) in enumerate(sections):
        safe_name = re.sub(r'[\\/:*?"<>|\s（）()]+', "_", title).strip("_")
        fname = f"{idx:02d}_{safe_name}.md"
        body = "\n".join(buf).strip() + "\n"
        body = re.sub(r"\]\((?:\./)?images/", "](../images/", body)
        body = re.sub(r'src="(?:\./)?images/', 'src="../images/', body)
        (chapters_dir / fname).write_text(body, encoding="utf-8")
        written.append((title, fname))
    return written


def main() -> None:
    parser = argparse.ArgumentParser(description="Clean MinerU Markdown output into a structured knowledge base.")
    parser.add_argument("--input", required=True, type=Path, help="Raw MinerU .md file")
    parser.add_argument("--output", required=True, type=Path, help="Cleaned full .md output path")
    parser.add_argument("--chapters-dir", type=Path, default=None, help="Directory for per-chapter .md files")
    parser.add_argument("--toc", type=Path, default=None, help="Verified TOC JSON config")
    args = parser.parse_args()

    raw_md = args.input.read_text(encoding="utf-8")
    toc_entries = json.loads(args.toc.read_text(encoding="utf-8")).get("entries", []) if args.toc and args.toc.is_file() else []

    images_dir = args.output.parent / "images"
    md_with_files, img_count = extract_base64_images(raw_md, images_dir)
    cleaned = normalize_markdown(md_with_files, toc_entries)

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(cleaned, encoding="utf-8")
    print(f"[CLEAN] Extracted {img_count} embedded images -> {images_dir}")
    print(f"[CLEAN] Wrote full KB: {args.output} ({len(cleaned):,} chars, {args.output.stat().st_size / 1024:.1f} KB)")

    if args.chapters_dir:
        written = split_chapters(cleaned, args.chapters_dir)
        index_lines = [
            "# 线性代数讲义（MinerU Markdown + LaTeX 知识库）",
            "",
            f"- 完整单文件版：[{args.output.name}](./{args.output.name})",
            f"- 提取插图目录：`images/`（共 {img_count} 张）",
            "",
            "## 分章目录",
            "",
        ]
        for title, fname in written:
            index_lines.append(f"- [{title}](./{args.chapters_dir.name}/{fname})")
        index_path = args.output.parent / "README.md"
        index_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
        print(f"[CLEAN] Split into {len(written)} chapter files under {args.chapters_dir} + index {index_path}")


if __name__ == "__main__":
    main()

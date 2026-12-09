#!/usr/bin/env python3
"""
Dual-layer searchable PDF builder (Scheme B/C):
- Keeps original scanned images 100% lossless visually.
- Uses RapidOCR (upright mode, use_cls=False) to detect text lines & bounding boxes (cached for instant rebuilds).
- Overlays invisible (render_mode=3), width-calibrated Chinese/English text layer.
- Injects multi-level PDF Outline (bookmarks), clickable TOC links, and book page labels.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import time
from pathlib import Path
from typing import Any

import numpy as np
import pymupdf as fitz


DEFAULT_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simfang.ttf",
    r"C:\Windows\Fonts\simkai.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
]

_WORKER_OCR = None
_WORKER_DOC = None


def find_cjk_font(font_path: str | None) -> str:
    if font_path and os.path.isfile(font_path):
        return font_path
    for cand in DEFAULT_FONT_CANDIDATES:
        if os.path.isfile(cand):
            return cand
    raise FileNotFoundError("No usable CJK TTF/TTC font found on system.")


def init_rapidocr():
    """Initialize RapidOCR with use_cls=False to prevent 180-deg flip glitches on upright textbook scans."""
    try:
        from rapidocr import RapidOCR

        engine = RapidOCR(params={"Global.use_cls": False})
        return ("v3", engine)
    except ImportError:
        from rapidocr_onnxruntime import RapidOCR

        engine = RapidOCR(use_cls=False)
        return ("ort", engine)


def run_ocr_on_image(ocr_tuple, img_rgb: np.ndarray) -> list[dict[str, Any]]:
    mode, engine = ocr_tuple
    items: list[dict[str, Any]] = []
    if mode == "v3":
        res = engine(img_rgb)
        if res is None or getattr(res, "boxes", None) is None or getattr(res, "txts", None) is None:
            return items
        boxes = res.boxes
        txts = res.txts
        scores = getattr(res, "scores", None)
        for i, (box, txt) in enumerate(zip(boxes, txts)):
            if not txt or not str(txt).strip():
                continue
            pts = np.asarray(box, dtype=float)
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            score = float(scores[i]) if scores is not None and i < len(scores) else 1.0
            items.append({"bbox": [x0, y0, x1, y1], "text": str(txt).strip(), "score": score})
    else:
        res, _ = engine(img_rgb)
        if not res:
            return items
        for box, txt, score in res:
            if not txt or not str(txt).strip():
                continue
            pts = np.asarray(box, dtype=float)
            x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
            x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
            items.append({"bbox": [x0, y0, x1, y1], "text": str(txt).strip(), "score": float(score)})
    # Sort top-to-bottom, left-to-right for natural text selection order
    items.sort(key=lambda d: (round(d["bbox"][1] / 12.0), d["bbox"][0]))
    return items


def _worker_init(pdf_path_str: str):
    global _WORKER_OCR, _WORKER_DOC
    _WORKER_DOC = fitz.open(pdf_path_str)
    _WORKER_OCR = init_rapidocr()


def _worker_ocr_page(args: tuple[int, int]) -> tuple[int, dict[str, Any]]:
    pno, dpi = args
    page = _WORKER_DOC[pno - 1]
    pix = page.get_pixmap(dpi=dpi, colorspace=fitz.csRGB)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    items = run_ocr_on_image(_WORKER_OCR, img)
    return pno, {"img_w": pix.width, "img_h": pix.height, "items": items}


def ocr_all_pages(
    pdf_path: Path,
    cache_path: Path,
    dpi: int = 200,
    start_page: int = 1,
    end_page: int | None = None,
    workers: int = 4,
) -> dict[str, Any]:
    doc = fitz.open(pdf_path)
    total_pages = len(doc)
    doc.close()
    end_page = min(end_page or total_pages, total_pages)

    cache: dict[str, Any] = {"dpi": dpi, "use_cls": False, "pages": {}}
    if cache_path.is_file():
        try:
            loaded = json.loads(cache_path.read_text(encoding="utf-8"))
            if loaded.get("dpi") == dpi and loaded.get("use_cls") is False:
                cache = loaded
        except Exception:
            pass

    pages_to_run = [p for p in range(start_page, end_page + 1) if str(p) not in cache["pages"]]
    if not pages_to_run:
        print(f"[OCR] All {end_page - start_page + 1} pages loaded from cache: {cache_path}")
        return cache

    workers = max(1, min(workers, len(pages_to_run)))
    print(f"[OCR] Running RapidOCR (use_cls=False) on {len(pages_to_run)} pages at {dpi} DPI using {workers} workers...", flush=True)
    t0 = time.time()
    cache_path.parent.mkdir(parents=True, exist_ok=True)

    if workers == 1:
        _worker_init(str(pdf_path))
        for idx, pno in enumerate(pages_to_run, 1):
            _, pdata = _worker_ocr_page((pno, dpi))
            cache["pages"][str(pno)] = pdata
            if idx % 20 == 0 or idx == len(pages_to_run):
                elapsed = time.time() - t0
                rate = idx / max(elapsed, 1e-3)
                eta = (len(pages_to_run) - idx) / max(rate, 1e-3)
                print(f"  [{idx}/{len(pages_to_run)}] page {pno} ({len(pdata['items'])} lines) | {rate:.2f} pg/s | ETA {eta:.0f}s", flush=True)
                cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    else:
        with concurrent.futures.ProcessPoolExecutor(
            max_workers=workers,
            initializer=_worker_init,
            initargs=(str(pdf_path),),
        ) as ex:
            futures = {ex.submit(_worker_ocr_page, (pno, dpi)): pno for pno in pages_to_run}
            done_cnt = 0
            for fut in concurrent.futures.as_completed(futures):
                pno, pdata = fut.result()
                cache["pages"][str(pno)] = pdata
                done_cnt += 1
                if done_cnt % 20 == 0 or done_cnt == len(pages_to_run):
                    elapsed = time.time() - t0
                    rate = done_cnt / max(elapsed, 1e-3)
                    eta = (len(pages_to_run) - done_cnt) / max(rate, 1e-3)
                    print(f"  [{done_cnt}/{len(pages_to_run)}] latest page {pno} ({len(pdata['items'])} lines) | {rate:.2f} pg/s | ETA {eta:.0f}s", flush=True)
                    cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")

    return cache


def normalize_for_match(s: str) -> str:
    return re.sub(r"[\s\.\·\…\-\*（）()，,、。]+", "", s).lower()


def add_toc_links(
    page: fitz.Page,
    ocr_items: list[dict[str, Any]],
    sx: float,
    sy: float,
    toc_entries: list[list[Any]],
) -> int:
    """Attach clickable LINK_GOTO annotations on printed TOC pages."""
    candidates = []
    for level, title, target_page in toc_entries:
        if title in ("封面", "目录"):
            continue
        norm_full = normalize_for_match(title)
        # Also prepare title without leading section numbering (e.g., "1.1.2 ") for fuzzy fallback
        title_no_num = re.sub(r"^(?:第\s*\d+\s*章|\d+(?:\.\d+)*\*?|附录\s*[AB]|[AB]\.\d+)\s*", "", title).strip()
        norm_body = normalize_for_match(title_no_num)
        if len(norm_full) >= 2:
            candidates.append((norm_full, norm_body, title, target_page))
    candidates.sort(key=lambda x: len(x[0]), reverse=True)

    # Group OCR items on the same horizontal row
    rows: list[list[dict[str, Any]]] = []
    for item in sorted(ocr_items, key=lambda d: (d["bbox"][1], d["bbox"][0])):
        y_mid = 0.5 * (item["bbox"][1] + item["bbox"][3])
        placed = False
        for row in rows:
            ry_mid = 0.5 * (row[0]["bbox"][1] + row[0]["bbox"][3])
            rh = max(row[0]["bbox"][3] - row[0]["bbox"][1], 10.0)
            if abs(y_mid - ry_mid) <= rh * 0.65:
                row.append(item)
                placed = True
                break
        if not placed:
            rows.append([item])

    added = 0
    for row in rows:
        row.sort(key=lambda d: d["bbox"][0])
        full_text = " ".join(d["text"] for d in row)
        norm_row = normalize_for_match(full_text)
        norm_row_no_tail = re.sub(r"\d+$", "", norm_row)
        matched_target = None
        # Pass 1: exact / substring match on full normalized title
        for norm_full, norm_body, _, target_page in candidates:
            if norm_full in norm_row or (norm_row_no_tail and norm_full == norm_row_no_tail):
                matched_target = target_page
                break
        # Pass 2: match on body title (length >= 4) if section number had a minor OCR glitch
        if matched_target is None:
            for norm_full, norm_body, _, target_page in candidates:
                if len(norm_body) >= 4 and norm_body in norm_row:
                    matched_target = target_page
                    break
        if matched_target is not None:
            x0 = min(d["bbox"][0] for d in row) * sx
            y0 = min(d["bbox"][1] for d in row) * sy
            x1 = max(d["bbox"][2] for d in row) * sx
            y1 = max(d["bbox"][3] for d in row) * sy
            rect = fitz.Rect(x0, y0, x1, y1)
            page.insert_link(
                {
                    "kind": fitz.LINK_GOTO,
                    "from": rect,
                    "page": matched_target - 1,
                }
            )
            added += 1
    return added


def build_pdf(
    input_pdf: Path,
    output_pdf: Path,
    ocr_cache: dict[str, Any],
    font_path: str,
    toc_config: dict[str, Any] | None = None,
) -> None:
    print(f"[BUILD] Assembling dual-layer PDF -> {output_pdf}", flush=True)
    doc = fitz.open(input_pdf)
    font_obj = fitz.Font(fontfile=font_path)
    fontname = "cjkocr"

    toc_entries = toc_config.get("entries", []) if toc_config else []
    toc_pages = set(toc_config.get("toc_pages", [])) if toc_config else set()
    page_offset = toc_config.get("page_offset", 0) if toc_config else 0

    total_lines = 0
    total_links = 0

    for pno in range(1, len(doc) + 1):
        page_data = ocr_cache["pages"].get(str(pno))
        if not page_data:
            continue
        page = doc[pno - 1]
        rect = page.rect
        sx = rect.width / float(page_data["img_w"])
        sy = rect.height / float(page_data["img_h"])

        page.insert_font(fontname=fontname, fontfile=font_path)

        for item in page_data["items"]:
            text = item["text"]
            if not text:
                continue
            bx0, by0, bx1, by1 = item["bbox"]
            x0, y0, x1, y1 = bx0 * sx, by0 * sy, bx1 * sx, by1 * sy
            box_w = max(x1 - x0, 1.0)
            box_h = max(y1 - y0, 4.0)

            fontsize = max(min(box_h * 0.85, 48.0), 4.0)
            nat_w = font_obj.text_length(text, fontsize=fontsize)
            if nat_w <= 0.1:
                continue
            scale_x = max(min(box_w / nat_w, 3.5), 0.25)

            baseline = fitz.Point(x0, y1 - box_h * 0.15)
            page.insert_text(
                baseline,
                text,
                fontname=fontname,
                fontsize=fontsize,
                render_mode=3,  # Invisible (searchable & selectable)
                morph=(baseline, fitz.Matrix(scale_x, 1.0)),
            )
            total_lines += 1

        if pno in toc_pages and toc_entries:
            total_links += add_toc_links(page, page_data["items"], sx, sy, toc_entries)

    if toc_entries:
        valid_toc = [[lvl, title, max(1, min(pg, len(doc)))] for lvl, title, pg in toc_entries]
        doc.set_toc(valid_toc)
        print(f"[BUILD] Injected {len(valid_toc)} bookmark entries & {total_links} clickable TOC links.", flush=True)

    if page_offset > 0 and len(doc) > page_offset:
        doc.set_page_labels(
            [
                {"startpage": 0, "prefix": "", "style": "r", "firstpagenum": 1},
                {"startpage": page_offset, "prefix": "", "style": "D", "firstpagenum": 1},
            ]
        )

    print("[BUILD] Subsetting embedded CJK font & saving compressed PDF...", flush=True)
    try:
        doc.subset_fonts()
    except Exception as exc:
        print(f"[WARN] subset_fonts skipped: {exc}", flush=True)

    output_pdf.parent.mkdir(parents=True, exist_ok=True)
    doc.save(output_pdf, garbage=4, deflate=True, clean=True)
    doc.close()

    size_mb = output_pdf.stat().st_size / (1024 * 1024)
    print(f"[DONE] Saved {output_pdf} ({size_mb:.2f} MB, {total_lines} searchable text lines).", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build dual-layer searchable PDF with TOC bookmarks.")
    parser.add_argument("--input", required=True, type=Path, help="Source scanned PDF path")
    parser.add_argument("--output", required=True, type=Path, help="Output dual-layer PDF path")
    parser.add_argument("--cache", required=True, type=Path, help="RapidOCR JSON cache path")
    parser.add_argument("--toc", type=Path, default=None, help="Optional TOC JSON config")
    parser.add_argument("--dpi", type=int, default=200, help="OCR rendering DPI (default: 200)")
    parser.add_argument("--workers", type=int, default=4, help="Parallel worker processes (default: 4)")
    parser.add_argument("--font", type=str, default=None, help="CJK TTF/TTC font path")
    parser.add_argument("--start-page", type=int, default=1)
    parser.add_argument("--end-page", type=int, default=None)
    args = parser.parse_args()

    font_path = find_cjk_font(args.font)
    toc_config = json.loads(args.toc.read_text(encoding="utf-8")) if args.toc and args.toc.is_file() else None

    cache = ocr_all_pages(
        pdf_path=args.input,
        cache_path=args.cache,
        dpi=args.dpi,
        start_page=args.start_page,
        end_page=args.end_page,
        workers=args.workers,
    )
    build_pdf(
        input_pdf=args.input,
        output_pdf=args.output,
        ocr_cache=cache,
        font_path=font_path,
        toc_config=toc_config,
    )


if __name__ == "__main__":
    main()

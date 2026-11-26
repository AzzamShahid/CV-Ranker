from pathlib import Path
import re


SUPPORTED_EXTENSIONS = {".txt", ".md", ".pdf", ".docx"}

# Zero-width Unicode characters used for invisible prompt injection or watermarking
_ZERO_WIDTH_CHARS = re.compile(r"[\u200B\u200C\u200D\u200E\u200F\uFEFF\u00AD\u2060\u200A\u2028\u2029]")


class DocumentError(RuntimeError):
    pass


def _sanitize_text(text: str) -> str:
    """Strip zero-width characters and normalize basic spacing."""
    if not text:
        return ""
    return _ZERO_WIDTH_CHARS.sub("", text)


def _sort_pdf_blocks(blocks: list[dict], page_width: float) -> list[dict]:
    """Sort PDF text blocks by column-aware reading order."""
    if len(blocks) <= 1:
        return blocks

    # Partition blocks into vertical bands separated by full-width headers/banners
    bands: list[list[dict]] = []
    current_band: list[dict] = []
    for b in sorted(blocks, key=lambda x: x["bbox"][1]):
        bw = b["bbox"][2] - b["bbox"][0]
        if bw >= page_width * 0.65:
            if current_band:
                bands.append(current_band)
                current_band = []
            bands.append([b])
        else:
            current_band.append(b)
    if current_band:
        bands.append(current_band)

    ordered: list[dict] = []
    for band in bands:
        if len(band) <= 1:
            ordered.extend(band)
            continue
        # Check if band has multiple columns
        left_col = [b for b in band if (b["bbox"][0] + b["bbox"][2]) / 2.0 < page_width * 0.5]
        right_col = [b for b in band if (b["bbox"][0] + b["bbox"][2]) / 2.0 >= page_width * 0.5]
        if left_col and right_col:
            ordered.extend(sorted(left_col, key=lambda x: x["bbox"][1]))
            ordered.extend(sorted(right_col, key=lambda x: x["bbox"][1]))
        else:
            ordered.extend(sorted(band, key=lambda x: x["bbox"][1]))
    return ordered


def _extract_pdf_page_defended(page, fitz) -> str:
    """Extract page text with anti-injection defenses: font size, contrast, off-page."""
    page_rect = page.rect
    width, height = page_rect.width, page_rect.height
    pixmap = None

    # 1. Collect filled rectangles from vector drawings to determine background fills
    rectangles: list[tuple[fitz.Rect, tuple[float, float, float]]] = []
    try:
        for d in page.get_drawings():
            fill = d.get("fill")
            if fill is not None and isinstance(fill, (list, tuple)):
                if len(fill) == 1:
                    rectangles.append((fitz.Rect(d["rect"]), (float(fill[0]), float(fill[0]), float(fill[0]))))
                elif len(fill) >= 3:
                    rectangles.append((fitz.Rect(d["rect"]), (float(fill[0]), float(fill[1]), float(fill[2]))))
    except Exception:
        pass

    # 2. Extract structured dict
    page_dict = page.get_text("dict")
    raw_blocks = page_dict.get("blocks", [])
    valid_blocks: list[dict] = []

    for b in raw_blocks:
        if b.get("type") != 0:
            continue
        valid_lines: list[str] = []
        for line in b.get("lines", []):
            line_parts: list[str] = []
            for span in line.get("spans", []):
                span_text = span.get("text", "")
                if not span_text or not span_text.strip():
                    if span_text:
                        line_parts.append(span_text)
                    continue

                # Defend against tiny font injection (< 2.0 pt)
                size = span.get("size", 10.0)
                if size < 2.0:
                    continue

                # Defend against off-canvas coordinates
                bbox = fitz.Rect(span["bbox"])
                if bbox.x1 <= 0 or bbox.y1 <= 0 or bbox.x0 >= width or bbox.y0 >= height:
                    continue

                # Defend against invisible low-contrast text (e.g. white on white or dark on dark)
                color_int = span.get("color", 0)
                tr = ((color_int >> 16) & 0xFF) / 255.0
                tg = ((color_int >> 8) & 0xFF) / 255.0
                tb = (color_int & 0xFF) / 255.0
                l_text = 0.2126 * tr + 0.7152 * tg + 0.0722 * tb

                # Determine background color behind span center point
                cx = (bbox.x0 + bbox.x1) / 2.0
                cy = (bbox.y0 + bbox.y1) / 2.0
                pt = fitz.Point(cx, cy)
                bg_color = None
                for r_rect, r_fill in reversed(rectangles):
                    if pt in r_rect:
                        bg_color = r_fill
                        break

                # If no vector fill rectangle covers the span, fall back to sampling
                # rendered page pixmap (preserves Canva/Figma raster image sidebars & shaded paths)
                if bg_color is None:
                    if pixmap is None:
                        try:
                            pixmap = page.get_pixmap(dpi=72)
                        except Exception:
                            pixmap = False

                    if pixmap and pixmap is not False:
                        sample_points = [
                            (cx, cy),
                            (bbox.x0 - 2.0, cy),
                            (cx, bbox.y0 - 2.0),
                            (bbox.x1 + 2.0, cy),
                            (cx, bbox.y1 + 2.0),
                        ]
                        best_contrast = 1.0
                        best_bg = (1.0, 1.0, 1.0)
                        for sx, sy in sample_points:
                            px = max(0, min(int(round(sx)), pixmap.width - 1))
                            py = max(0, min(int(round(sy)), pixmap.height - 1))
                            try:
                                p = pixmap.pixel(px, py)
                                if len(p) == 1:
                                    s_bg = (p[0] / 255.0, p[0] / 255.0, p[0] / 255.0)
                                else:
                                    s_bg = (p[0] / 255.0, p[1] / 255.0, p[2] / 255.0)
                                s_l_bg = 0.2126 * s_bg[0] + 0.7152 * s_bg[1] + 0.0722 * s_bg[2]
                                s_c_max = max(l_text, s_l_bg) + 0.05
                                s_c_min = min(l_text, s_l_bg) + 0.05
                                s_contrast = s_c_max / s_c_min
                                if s_contrast > best_contrast:
                                    best_contrast = s_contrast
                                    best_bg = s_bg
                            except Exception:
                                continue
                        bg_color = best_bg
                    else:
                        bg_color = (1.0, 1.0, 1.0)

                l_bg = 0.2126 * bg_color[0] + 0.7152 * bg_color[1] + 0.0722 * bg_color[2]
                c_max = max(l_text, l_bg) + 0.05
                c_min = min(l_text, l_bg) + 0.05
                contrast = c_max / c_min

                # If text has near-zero contrast against background (< 1.15), drop it
                if contrast < 1.15:
                    continue

                line_parts.append(span_text)

            line_str = "".join(line_parts).strip()
            if line_str:
                valid_lines.append(line_str)

        if valid_lines:
            valid_blocks.append({
                "bbox": b["bbox"],
                "text": "\n".join(valid_lines),
            })

    # 3. Sort blocks respecting columns
    sorted_blocks = _sort_pdf_blocks(valid_blocks, width)
    return "\n\n".join(b["text"] for b in sorted_blocks)


def _docx_paragraph_visible_text(paragraph) -> str:
    """Extract visible paragraph text, skipping runs with w:vanish or font.hidden."""
    visible: list[str] = []
    runs = getattr(paragraph, "runs", [])
    if not runs:
        return paragraph.text
    for run in runs:
        if getattr(run.font, "hidden", False):
            continue
        rPr = getattr(run._element, "rPr", None)
        if rPr is not None:
            if (rPr.find("{http://schemas.openxmlformats.org/wordprocessingml/2006/main}vanish") is not None
                    or rPr.find("vanish") is not None):
                continue
        visible.append(run.text)
    return "".join(visible)


def extract_text(path: str | Path) -> str:
    path = Path(path)
    if not path.exists():
        raise DocumentError(f"File not found: {path}")
    if not path.is_file():
        raise DocumentError(f"Expected a file but received: {path}")

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise DocumentError(f"Unsupported file type: {suffix}")

    if suffix in {".txt", ".md"}:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            raise DocumentError(f"Could not read text file {path.name}: {exc}") from exc

    elif suffix == ".pdf":
        try:
            import fitz  # PyMuPDF
        except ImportError as exc:
            raise DocumentError("PyMuPDF is required for PDF files.") from exc
        try:
            with fitz.open(path) as doc:
                extracted_pages: list[str] = []
                unreadable_pages: list[int] = []
                for number, page in enumerate(doc, 1):
                    page_text = _extract_pdf_page_defended(page, fitz)
                    extracted_pages.append(page_text)
                    if len(page_text.strip()) >= 20:
                        continue
                    # A text-rich page must not hide an image-only CV page.
                    # Large raster images imply *possible* unseen source data;
                    # small logos on otherwise blank pages are not sufficient.
                    extent = max(1.0, float(page.rect.get_area()))
                    if any((fitz.Rect(item["bbox"]).get_area() / extent) >= 0.15
                           for item in page.get_image_info()):
                        unreadable_pages.append(number)
                if unreadable_pages:
                    pages = ", ".join(str(p) for p in unreadable_pages)
                    raise DocumentError(
                        f"PDF {path.name} has potentially unreadable image-only "
                        f"page(s): {pages}. Review or transcribe those pages "
                        "before assessing qualifications; partial text is unsafe.")
                text = "\n".join(extracted_pages)
        except DocumentError:
            raise
        except Exception as exc:
            raise DocumentError(f"Could not read PDF {path.name}: {exc}") from exc

    else:  # .docx
        try:
            from docx import Document
        except ImportError as exc:
            raise DocumentError("python-docx is required for DOCX files.") from exc
        try:
            from docx.table import Table
            from docx.text.paragraph import Paragraph

            doc = Document(path)
            parts: list[str] = []

            def iter_container(container):
                for child in container._element.iterchildren():
                    tag = child.tag.rsplit("}", 1)[-1]
                    if tag == "p":
                        value = _docx_paragraph_visible_text(Paragraph(child, container))
                        if value.strip():
                            yield value
                    elif tag == "tbl":
                        table = Table(child, container)
                        for row in table.rows:
                            cells_text = [
                                " ".join(_docx_paragraph_visible_text(p) for p in cell.paragraphs).strip()
                                for cell in row.cells
                            ]
                            value = " | ".join(c for c in cells_text if c)
                            if value.strip():
                                yield value

            headers: list[str] = []
            footers: list[str] = []
            seen_parts: set[str] = set()
            for section in doc.sections:
                for name, destination in (("header", headers), ("footer", footers)):
                    container = getattr(section, name)
                    identity = str(container.part.partname)
                    if identity in seen_parts:
                        continue
                    seen_parts.add(identity)
                    destination.extend(iter_container(container))
            parts.extend(headers)

            for child in doc.element.body.iterchildren():
                tag = child.tag.rsplit("}", 1)[-1]
                if tag == "p":
                    value = _docx_paragraph_visible_text(Paragraph(child, doc))
                    if value.strip():
                        parts.append(value)
                elif tag == "tbl":
                    table = Table(child, doc)
                    for row in table.rows:
                        cells_text = [
                            " ".join(_docx_paragraph_visible_text(p) for p in cell.paragraphs).strip()
                            for cell in row.cells
                        ]
                        value = " | ".join(c for c in cells_text if c)
                        if value.strip():
                            parts.append(value)
            parts.extend(footers)
            text = "\n".join(parts)
        except Exception as exc:
            raise DocumentError(f"Could not read DOCX {path.name}: {exc}") from exc

    # Sanitize zero-width characters across all file types
    text = _sanitize_text(text)

    if suffix == ".pdf" and len(text.strip()) < 50:
        raise DocumentError(
            f"PDF {path.name} is a scanned/image-only document with unreadable text; OCR transcription required."
        )
    elif len(text.strip()) < 20:
        raise DocumentError(
            f"Very little extractable text in {path.name}."
        )
    return text


def collect_resume_paths(input_paths: list[str]) -> list[Path]:
    results: list[Path] = []
    for raw in input_paths:
        path = Path(raw)
        if path.is_dir():
            try:
                results.extend(
                    sorted(
                        p for p in path.iterdir()
                        if p.is_file() and p.suffix.lower() in SUPPORTED_EXTENSIONS
                    )
                )
            except OSError:
                continue
        elif path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS:
            results.append(path)
    seen: set[Path] = set()
    unique: list[Path] = []
    for path in results:
        try:
            resolved = path.resolve()
        except OSError:
            resolved = path.absolute()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique

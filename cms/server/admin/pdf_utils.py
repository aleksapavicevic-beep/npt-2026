#!/usr/bin/env python3

from typing import List


PAGE_WIDTH = 595
PAGE_HEIGHT = 842
LEFT_MARGIN = 50
TOP_MARGIN = 800
BOTTOM_MARGIN = 40
LINE_HEIGHT = 14
FONT_SIZE = 10
MAX_CHARS_PER_LINE = 100


def _escape_pdf_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("(", "\\(")
        .replace(")", "\\)")
    )


def _wrap_lines(lines: List[str], max_chars_per_line: int) -> List[str]:
    wrapped_lines = []

    for line in lines:
        if line == "":
            wrapped_lines.append("")
            continue

        remaining = line
        while len(remaining) > max_chars_per_line:
            wrapped_lines.append(remaining[:max_chars_per_line])
            remaining = remaining[max_chars_per_line:]
        wrapped_lines.append(remaining)

    return wrapped_lines


def _split_into_pages(lines: List[str]) -> List[List[str]]:
    pages = []
    current_page = []

    y = TOP_MARGIN
    for line in lines:
        if y < BOTTOM_MARGIN:
            pages.append(current_page)
            current_page = []
            y = TOP_MARGIN

        current_page.append(line)
        y -= LINE_HEIGHT

    if current_page or not pages:
        pages.append(current_page)

    return pages


def text_to_pdf_bytes(text: str, title: str = "Generated Code") -> bytes:
    """
    Create a simple valid multi-page PDF containing the given text.
    No external dependencies required.
    """

    raw_lines = [title, ""] + text.splitlines()
    wrapped_lines = _wrap_lines(raw_lines, MAX_CHARS_PER_LINE)
    pages = _split_into_pages(wrapped_lines)

    objects = []
    offsets = []

    def add_object(obj: bytes):
        objects.append(obj)

    page_object_numbers = []
    content_object_numbers = []

    # Object numbering plan:
    # 1 = Catalog
    # 2 = Pages
    # 3 = Font
    # then alternating page/content objects
    next_object_number = 4
    for _ in pages:
        page_object_numbers.append(next_object_number)
        next_object_number += 1
        content_object_numbers.append(next_object_number)
        next_object_number += 1

    add_object(b"<< /Type /Catalog /Pages 2 0 R >>")

    kids = " ".join(f"{num} 0 R" for num in page_object_numbers)
    add_object(
        f"<< /Type /Pages /Kids [{kids}] /Count {len(page_object_numbers)} >>".encode("ascii")
    )

    add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")

    for page_index, page_lines in enumerate(pages):
        page_obj_num = page_object_numbers[page_index]
        content_obj_num = content_object_numbers[page_index]

        page_object = (
            f"<< /Type /Page /Parent 2 0 R "
            f"/MediaBox [0 0 {PAGE_WIDTH} {PAGE_HEIGHT}] "
            f"/Resources << /Font << /F1 3 0 R >> >> "
            f"/Contents {content_obj_num} 0 R >>"
        ).encode("ascii")
        add_object(page_object)

        y = TOP_MARGIN
        content_lines = []
        for line in page_lines:
            escaped = _escape_pdf_text(line)
            content_lines.append(
                f"BT /F1 {FONT_SIZE} Tf {LEFT_MARGIN} {y} Td ({escaped}) Tj ET"
            )
            y -= LINE_HEIGHT

        content_stream = "\n".join(content_lines).encode("latin-1", errors="replace")
        content_object = (
            b"<< /Length " + str(len(content_stream)).encode("ascii") + b" >>\nstream\n" +
            content_stream +
            b"\nendstream"
        )
        add_object(content_object)

    pdf = bytearray()
    pdf.extend(b"%PDF-1.4\n")

    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode("ascii"))
        pdf.extend(obj)
        pdf.extend(b"\nendobj\n")

    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    pdf.extend(b"0000000000 65535 f \n")

    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode("ascii"))

    pdf.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("ascii")
    )

    return bytes(pdf)

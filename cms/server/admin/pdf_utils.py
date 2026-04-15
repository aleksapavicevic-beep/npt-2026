#!/usr/bin/env python3

def text_to_pdf_bytes(text: str, title: str = "Generated Code") -> bytes:
    """
    Create a simple valid PDF containing the given text.
    No external dependencies required.
    """

    def escape_pdf_text(value: str) -> str:
        return (
            value.replace("\\", "\\\\")
            .replace("(", "\\(")
            .replace(")", "\\)")
        )

    lines = [title, ""] + text.splitlines()

    max_chars_per_line = 100
    wrapped_lines = []

    for line in lines:
        if line == "":
            wrapped_lines.append("")
            continue

        while len(line) > max_chars_per_line:
            wrapped_lines.append(line[:max_chars_per_line])
            line = line[max_chars_per_line:]
        wrapped_lines.append(line)

    y = 800
    line_height = 14

    content_lines = []
    for line in wrapped_lines:
        escaped = escape_pdf_text(line)
        content_lines.append(f"BT /F1 10 Tf 50 {y} Td ({escaped}) Tj ET")
        y -= line_height
        if y < 40:
            break

    content_stream = "\n".join(content_lines).encode("latin-1", errors="replace")

    objects = []
    offsets = []

    def add_object(obj: bytes):
        objects.append(obj)

    add_object(b"<< /Type /Catalog /Pages 2 0 R >>")
    add_object(b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>")
    add_object(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
        b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
    )
    add_object(b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier >>")
    add_object(
        b"<< /Length " + str(len(content_stream)).encode("ascii") + b" >>\nstream\n" +
        content_stream +
        b"\nendstream"
    )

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

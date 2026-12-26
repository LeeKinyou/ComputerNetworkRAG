import pytest

from app.ingest import MAX_CHARS, OVERLAP_CHARS, Section, chunk_sections, parse_document


def test_markdown_sections_follow_headings():
    text = (
        "# 第 4 章 网络层\n\n"
        "IPv4 提供无连接的分组交付服务。\n\n"
        "## 4.3 IPv4\n\n"
        "地址由网络位与主机位组成，掩码决定边界。\n"
    )
    sections = parse_document("lesson.md", text.encode("utf-8"))
    assert [section.section_path for section in sections] == [
        ["第 4 章 网络层"],
        ["第 4 章 网络层", "4.3 IPv4"],
    ]
    assert "无连接" in sections[0].text
    assert "掩码" in sections[1].text


def test_plain_text_becomes_single_section():
    sections = parse_document("note.txt", b"TCP uses a three-way handshake.")
    assert len(sections) == 1
    assert sections[0].section_path == []
    assert sections[0].page is None


def test_unsupported_extension_is_rejected():
    with pytest.raises(Exception) as info:
        parse_document("slides.key", b"binary")
    assert getattr(info.value, "code", "") == "UNSUPPORTED_FILE_TYPE"


def test_legacy_office_formats_are_rejected():
    with pytest.raises(Exception) as info:
        parse_document("old.doc", b"binary")
    assert getattr(info.value, "code", "") == "UNSUPPORTED_FILE_TYPE"


def test_chunk_sections_keeps_max_chars_and_overlap():
    paragraphs = [f"第{index}段：" + "网络层负责分组转发与路由选择。" * 12 for index in range(14)]
    sections = [Section(section_path=["第 4 章"], page=None, text="\n".join(paragraphs))]

    chunks = chunk_sections(sections)

    assert len(chunks) >= 2
    assert all(len(chunk[2]) <= MAX_CHARS for chunk in chunks)
    assert all(chunk[0] == ["第 4 章"] for chunk in chunks)
    # 第二块开头承接上一块的尾部，保证跨块检索不断裂
    assert chunks[0][2][-OVERLAP_CHARS:] in chunks[1][2]


def test_docx_extracts_tables_and_corrupted_raises_ingest_error():
    import io
    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.add_heading("路由协议对比", level=1)
    doc.add_paragraph("下面是 RIP 与 OSPF 的主要差异：")
    table = doc.add_table(rows=2, cols=2)
    table.rows[0].cells[0].text = "协议"
    table.rows[0].cells[1].text = "算法"
    table.rows[1].cells[0].text = "OSPF"
    table.rows[1].cells[1].text = "Dijkstra"
    buf = io.BytesIO()
    doc.save(buf)

    sections = parse_document("routing.docx", buf.getvalue())
    joined = "\n".join(s.text for s in sections)
    assert "OSPF | Dijkstra" in joined

    with pytest.raises(Exception) as info:
        parse_document("broken.docx", b"not-a-valid-zip")
    assert getattr(info.value, "code", "") == "DOCUMENT_PARSE_FAILED"


def test_pptx_extracts_tables_and_corrupted_raises_ingest_error():
    import io
    from pptx import Presentation
    from pptx.util import Inches

    prs = Presentation()
    slide = prs.slides.add_slide(prs.slide_layouts[5])
    table_shape = slide.shapes.add_table(2, 2, Inches(1), Inches(1), Inches(4), Inches(2))
    table_shape.table.cell(0, 0).text = "层"
    table_shape.table.cell(0, 1).text = "协议"
    table_shape.table.cell(1, 0).text = "传输层"
    table_shape.table.cell(1, 1).text = "TCP/UDP"
    buf = io.BytesIO()
    prs.save(buf)

    sections = parse_document("layers.pptx", buf.getvalue())
    assert len(sections) == 1
    assert "传输层 | TCP/UDP" in sections[0].text

    with pytest.raises(Exception) as info:
        parse_document("broken.pptx", b"corrupt-pptx-bytes")
    assert getattr(info.value, "code", "") == "DOCUMENT_PARSE_FAILED"

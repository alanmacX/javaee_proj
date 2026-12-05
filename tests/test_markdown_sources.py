def test_markdown_structure_parsing_and_metadata(tmp_path):
    from folio.documents import form_structure, parse
    from folio.documents.metadata import structural_metadata

    md_path = tmp_path / "notes.md"
    md_path.write_text(
        "# 项目总结\n"
        "\n"
        "## 获奖记录\n"
        "| 竞赛 | 奖项 | 时间 |\n"
        "| --- | --- | --- |\n"
        "| 蓝桥杯 | 省一等奖 | 2026-04 |\n"
        "| 计算机设计大赛 | 国二等奖 | 2026-08 |\n"
        "\n"
        "```python\n"
        "# not a heading\n"
        "print('ok')\n"
        "```\n"
        "备注：____\n",
        encoding="utf-8",
    )

    blocks = parse(md_path)
    by_addr = {b["address"]: b["text"] for b in blocks}
    assert by_addr["heading:0/level:1"] == "项目总结"
    assert by_addr["heading:1/level:2"] == "获奖记录"
    assert by_addr["table:0/row:0/cell:0"] == "竞赛"
    assert by_addr["table:0/row:1/cell:1"] == "省一等奖"
    assert by_addr["table:0/row:2/cell:0"] == "计算机设计大赛"
    assert "# not a heading" in by_addr["code:0/offset:0"]
    assert not any(a.startswith("heading:2") for a in by_addr)

    meta = structural_metadata("notes.md", "source", blocks)
    assert meta["doc_type"] == "Markdown 文档"
    assert "标题结构" in meta["data_types"]
    assert "表格结构" in meta["data_types"]

    structure = form_structure(md_path)
    assert len(structure["headings"]) == 2
    assert structure["tables"] == [{"table": 0, "headers": ["竞赛", "奖项", "时间"], "rows": 2}]
    assert len(structure["text_slots"]) >= 1

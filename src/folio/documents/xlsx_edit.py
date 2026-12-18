"""Safe Excel workbook editing and image embedding with header/formula protections."""

import re
from contextlib import closing
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.drawing.image import Image as XLImage
from openpyxl.utils import get_column_letter
from openpyxl.utils.cell import coordinate_to_tuple
from PIL import Image as PILImage

from folio.documents.xlsx_read import EXCEL_ADDR_RE

_RANGE_ADDR_RE = re.compile(
    r"^(?P<sheet>[^!]+)!(?P<start>[A-Za-z]{1,3}\d+)(?::(?P<end>[A-Za-z]{1,3}\d+))?$"
)
_INVALID_SHEET_CHARS = re.compile(r"[\\/*?:\[\]]")


def _display_width(text: str) -> int:
    best = 0
    for line in str(text).splitlines() or [""]:
        best = max(best, sum(2 if ord(ch) > 127 else 1 for ch in line))
    return best


def embed_images_in_xlsx(book, specs: list[dict]) -> list[str]:
    """Anchor PNG/JPEG screenshots onto worksheet cells with header/formula protection."""
    if not specs:
        return []
    operations: list[str] = []
    append_offset: dict[str, int] = {}
    for spec in specs:
        image_path = Path(spec["image_path"])
        if not image_path.is_file():
            raise ValueError(f"待插入图片文件不存在：{image_path.name}")
        address = str(spec.get("address") or "").strip()
        source_label = str(spec.get("source_label") or image_path.name)

        if not address or address == "append":
            sheet = book.active
            base_row = append_offset.get(sheet.title, (sheet.max_row or 1) + 1)
            coord = f"A{base_row}"
            append_offset[sheet.title] = base_row + 12
            resolved_addr = f"{sheet.title}!{coord}"
        else:
            match = EXCEL_ADDR_RE.fullmatch(address)
            if not match or match["sheet"] not in book.sheetnames:
                raise ValueError(f"Excel 插图位置不存在或格式无效：{address}")
            sheet = book[match["sheet"]]
            row = int(match["row"])
            col = match["col"].upper()
            coord = f"{col}{row}"
            cell = sheet[coord]
            if row == 1:
                raise ValueError(f"位置属于受保护的表头行，禁止插图：{address}")
            if cell.data_type == "f" or str(cell.value or "").lstrip().startswith("="):
                raise ValueError(f"位置包含公式，禁止插图覆盖：{address}")
            resolved_addr = f"{sheet.title}!{coord}"

        width_cm = float(spec.get("width_cm") or 8.0)
        if not 0.5 <= width_cm <= 25.0:
            raise ValueError("Excel 图片宽度须在 0.5–25.0 cm 之间")
        with PILImage.open(image_path) as probe:
            orig_w, orig_h = probe.size
        px_w = max(16, round(width_cm / 2.54 * 96))
        px_h = max(16, round(px_w * orig_h / max(1, orig_w)))

        xl_img = XLImage(str(image_path))
        xl_img.width = px_w
        xl_img.height = px_h
        sheet.add_image(xl_img, coord)
        operations.append(f"在 {resolved_addr} 插入截图「{source_label}」")
    return operations


def _validate_sheet_name(name: str, existing: set[str]) -> str:
    clean = name.strip()
    if not clean or len(clean) > 31 or _INVALID_SHEET_CHARS.search(clean):
        raise ValueError(f"工作表名称不合法（1–31 字且不能含 \\/*?:[]）：{name}")
    if clean in existing:
        raise ValueError(f"目标工作表名称已存在：{clean}")
    return clean


def edit_xlsx(
    source: Path,
    output: Path,
    *,
    delete_rows: list[dict] | None = None,
    rename_sheets: dict[str, str] | None = None,
    copy_sheets: list[dict] | None = None,
    number_formats: list[dict] | None = None,
    freeze_panes: dict[str, str] | None = None,
    auto_fit: bool = False,
    images: list[dict] | None = None,
    page_setup: list[dict] | None = None,
) -> tuple[list[str], int]:
    """Safely edit an Excel workbook copy while protecting headers and formulas."""
    operations: list[str] = []
    with closing(load_workbook(source, rich_text=True)) as book:
        initial_images = sum(len(s._images) for s in book.worksheets)

        for spec in copy_sheets or ():
            src_name = str(spec.get("source") or "")
            tgt_name = str(spec.get("target") or "")
            if src_name not in book.sheetnames:
                raise ValueError(f"不存在的源工作表：{src_name}")
            clean_target = _validate_sheet_name(tgt_name, set(book.sheetnames))
            copied = book.copy_worksheet(book[src_name])
            copied.title = clean_target
            operations.append(f"复制工作表「{src_name}」→「{clean_target}」")

        for old_name, new_name in (rename_sheets or {}).items():
            if old_name not in book.sheetnames:
                raise ValueError(f"不存在的工作表：{old_name}")
            clean_new = _validate_sheet_name(new_name, set(book.sheetnames))
            book[old_name].title = clean_new
            operations.append(f"重命名工作表「{old_name}」→「{clean_new}」")

        for spec in delete_rows or ():
            sheet_name = str(spec.get("sheet") or "")
            if sheet_name not in book.sheetnames:
                raise ValueError(f"不存在的工作表：{sheet_name}")
            sheet = book[sheet_name]
            rows = sorted({int(r) for r in spec.get("rows") or ()})
            if not rows:
                raise ValueError(f"请指定工作表「{sheet_name}」待删除行号")
            for r in rows:
                if r <= 1 or r > sheet.max_row:
                    raise ValueError(f"工作表「{sheet_name}」第 {r} 行不可删除（表头或越界）")
                for col in range(1, sheet.max_column + 1):
                    cell = sheet.cell(row=r, column=col)
                    if cell.data_type == "f" or str(cell.value or "").lstrip().startswith("="):
                        raise ValueError(f"「{sheet_name}」第 {r} 行包含公式，禁止删除")
                for m_range in sheet.merged_cells.ranges:
                    if m_range.min_row <= r <= m_range.max_row:
                        raise ValueError(f"「{sheet_name}」第 {r} 行涉及合并单元格，禁止删除")
            for r in reversed(rows):
                sheet.delete_rows(r, 1)
            operations.append(
                f"删除「{sheet_name}」第 {', '.join(map(str, rows))} 行"
            )

        for spec in number_formats or ():
            addr = str(spec.get("address") or "").strip()
            fmt = str(spec.get("format") or "").strip()
            if not fmt:
                raise ValueError("number_formats 须指定非空 format 字符串")
            match = _RANGE_ADDR_RE.fullmatch(addr)
            if not match or match["sheet"] not in book.sheetnames:
                raise ValueError(f"无效的单元格或区域地址：{addr}")
            sheet = book[match["sheet"]]
            r1, c1 = coordinate_to_tuple(match["start"].upper())
            if match["end"]:
                r2, c2 = coordinate_to_tuple(match["end"].upper())
            else:
                r2, c2 = r1, c1
            r_lo, r_hi = min(r1, r2), max(r1, r2)
            c_lo, c_hi = min(c1, c2), max(c1, c2)
            if (r_hi - r_lo + 1) * (c_hi - c_lo + 1) > 10_000:
                raise ValueError("单次设置数字格式的区域不能超过 10000 格")
            for r in range(r_lo, r_hi + 1):
                for c in range(c_lo, c_hi + 1):
                    sheet.cell(row=r, column=c).number_format = fmt
            operations.append(f"设置 {addr} 格式为「{fmt}」")

        for sheet_name, cell_coord in (freeze_panes or {}).items():
            if sheet_name not in book.sheetnames:
                raise ValueError(f"不存在的工作表：{sheet_name}")
            clean_coord = str(cell_coord).strip().upper()
            coordinate_to_tuple(clean_coord)
            book[sheet_name].freeze_panes = clean_coord
            operations.append(f"冻结「{sheet_name}」窗格至 {clean_coord}")

        if auto_fit:
            for sheet in book.worksheets:
                for col_idx in range(1, sheet.max_column + 1):
                    widths = [
                        _display_width(str(sheet.cell(row=r, column=col_idx).value or "")) + 4
                        for r in range(1, min(sheet.max_row, 500) + 1)
                    ]
                    if widths:
                        sheet.column_dimensions[get_column_letter(col_idx)].width = max(
                            10, min(50, max(widths))
                        )
            operations.append("自适应调整所有工作表列宽")

        if images:
            operations.extend(embed_images_in_xlsx(book, list(images)))

        for spec in page_setup or ():
            target_name = spec.get("sheet")
            if target_name is not None:
                if target_name not in book.sheetnames:
                    raise ValueError(f"不存在的工作表：{target_name}")
                sheets = [book[target_name]]
                label = f"「{target_name}」"
            else:
                sheets = list(book.worksheets)
                label = "全部工作表"
            orientation = spec.get("orientation")
            fit_w = spec.get("fit_to_width")
            fit_h = spec.get("fit_to_height")
            if orientation is None and fit_w is None and fit_h is None:
                raise ValueError("page_setup 须指定 orientation、fit_to_width 或 fit_to_height")
            parts = []
            for ws in sheets:
                if orientation == "landscape":
                    ws.page_setup.orientation = ws.ORIENTATION_LANDSCAPE
                elif orientation == "portrait":
                    ws.page_setup.orientation = ws.ORIENTATION_PORTRAIT
                if fit_w is not None or fit_h is not None:
                    ws.sheet_properties.pageSetUpPr.fitToPage = True
                    if fit_w is not None:
                        ws.page_setup.fitToWidth = int(fit_w)
                    if fit_h is not None:
                        ws.page_setup.fitToHeight = int(fit_h)
            if orientation:
                parts.append("横向" if orientation == "landscape" else "纵向")
            if fit_w is not None or fit_h is not None:
                fw = fit_w if fit_w is not None else "-"
                fh = fit_h if fit_h is not None else "-"
                parts.append(f"缩放={fw}x{fh}")
            operations.append(f"设置{label}打印页面（{', '.join(parts)}）")

        if not operations:
            raise ValueError("未指定任何有效的 Excel 修改操作")
        book.calculation.fullCalcOnLoad = True
        book.save(output)
        expected_sheets = list(book.sheetnames)

    with closing(load_workbook(output, rich_text=True)) as verified:
        if list(verified.sheetnames) != expected_sheets:
            raise ValueError("Excel 工作表结构回读校验失败")
        if images:
            img_total = sum(len(s._images) for s in verified.worksheets)
            if img_total < initial_images + len(images):
                raise ValueError("Excel 图片嵌入回读校验失败")
    return operations, len(operations)

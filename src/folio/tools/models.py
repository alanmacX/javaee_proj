from typing import Literal

from pydantic import (
    BaseModel,
    Field,
    PrivateAttr,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    model_validator,
)

CellValue = StrictStr | StrictInt | StrictFloat | StrictBool
DataType = Literal["", "text", "number", "boolean", "date", "contact", "identifier"]


class Citation(BaseModel):
    document_id: str
    address: str
    quote: str = Field(min_length=1, max_length=2000)
    source_task_id: str | None = None
    value_mode: Literal["display", "raw"] = "display"
    _verified_text: str | None = PrivateAttr(default=None)
    _xlsx_cells: list[dict] = PrivateAttr(default_factory=list)


class NumericInput(BaseModel):
    value: StrictInt | StrictFloat
    unit: str = Field(min_length=1)
    sources: list[Citation] = Field(min_length=1)
    unit_sources: list[Citation] = Field(default_factory=list)


class Derivation(BaseModel):
    operation: Literal["sum", "difference", "product", "quotient"]
    inputs: list[NumericInput] = Field(min_length=2, max_length=100)
    output_unit: str = Field(min_length=1)


class Patch(BaseModel):
    address: str = Field(min_length=1, max_length=256)
    value: CellValue
    sources: list[Citation] = Field(min_length=1)
    explanation: str = ""
    placeholder: str = ""
    slot_index: int | None = Field(default=None, ge=0, strict=True)
    record_group: str = ""
    data_type: DataType = ""
    derivation: Derivation | None = None


class SummaryRow(BaseModel):
    values: list[CellValue] = Field(min_length=1)
    sources: list[Citation] = Field(min_length=1)
    derivations: dict[int, Derivation] = Field(default_factory=dict)
    cell_sources: dict[int, list[Citation]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_derivations(self):
        for column, citations in self.cell_sources.items():
            if not 0 <= column < len(self.values) or not citations:
                raise ValueError("逐列来源须指定当前行内的零起始列索引和至少一项引用")
        for column in self.derivations:
            if not 0 <= column < len(self.values):
                raise ValueError("推导列索引须从 0 开始且位于当前行范围内")
            value = self.values[column]
            if value is None or isinstance(value, str) and not value.strip():
                raise ValueError("推导列必须提供待核验的数值，不能指向空值")
        return self


class MissingTarget(BaseModel):
    address: str = Field(min_length=1, max_length=256)
    placeholder: str = Field(
        default="",
        description="原文件中的完整占位标记，如 {{contact}} 或 ____；不是字段名。整格空白可省略。",
    )
    slot_index: int | None = Field(default=None, ge=0, strict=True)


class MissingItem(BaseModel):
    description: str = Field(
        min_length=1, max_length=1000, description="这项待补内容或尚未解决的冲突"
    )
    targets: list[MissingTarget] = Field(
        default_factory=list, description="明确位置；未定位时用空列表"
    )
    unresolved_conflict: bool | None = Field(
        default=None,
        description="仍有实质冲突时为 true；已明确消除时为 false；省略继承既有状态",
    )


class ReplacementPair(BaseModel):
    old: str = Field(min_length=1)
    new: str


class TableRow(SummaryRow):
    values: list[CellValue | None] = Field(min_length=1)


class SourceRange(BaseModel):
    document_id: str
    sheet: str
    start_row: int = Field(ge=1, le=1048576)
    end_row: int = Field(ge=1, le=1048576)
    columns: list[str | None] = Field(min_length=1)
    value_mode: Literal["display", "raw"] = "display"


class RowBatch(BaseModel):
    sheet: str | None = None
    table: int | None = Field(default=None, ge=0)
    header_row: int | None = Field(default=None, ge=0)
    start_row: int = Field(ge=1)
    headers: list[str] = Field(min_length=1)
    column_types: dict[str, DataType] = Field(default_factory=dict)
    rows: list[TableRow] = Field(default_factory=list)
    source: SourceRange | None = None

    @model_validator(mode="after")
    def validate_batch(self):
        if (self.sheet is None) == (self.table is None):
            raise ValueError("行批次须指定一个 Excel 工作表或 Word 表格")
        if bool(self.rows) == (self.source is not None):
            raise ValueError("行批次须提供明确行值或一个来源区域")
        if not all(label.strip() for label in self.headers) or len(set(self.headers)) != len(
            self.headers
        ):
            raise ValueError("表头须为非空且互不重复的列名")
        if self.column_types.keys() - set(self.headers):
            raise ValueError("列类型须对应批次中已有的表头")
        if self.source and (
            len(self.source.columns) != len(self.headers)
            or not 0 <= self.source.end_row - self.source.start_row < 1000
        ):
            raise ValueError("来源列数须与目标一致，单个来源区域最多 1000 行")
        if any(
            len(row.values) != len(self.headers)
            or not any(value is not None and value != "" for value in row.values)
            for row in self.rows
        ):
            raise ValueError("行值须与列数一致且每行至少有一个值")
        return self

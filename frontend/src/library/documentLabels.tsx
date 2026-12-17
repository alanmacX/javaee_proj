import { FileSpreadsheet, FileText, Image } from "lucide-react";
import type { Doc } from "../api";

export const documentRoleLabels = {
  source: "资料",
  template: "待填表格",
} satisfies Record<Doc["role"], string>;

// The format labels used by the backend's structural metadata.
const structuralTypes: Partial<Record<string, string>> = {
  docx: "Word 文档",
  jpeg: "图片文件",
  jpg: "图片文件",
  md: "Markdown 文档",
  pdf: "PDF 文档",
  png: "图片文件",
  txt: "纯文本文档",
  xlsx: "Excel 工作簿",
};

export function documentCategory(doc: Doc) {
  const extension = doc.name.slice(doc.name.lastIndexOf(".") + 1).toLowerCase();
  const structuralType = structuralTypes[extension];
  const category = doc.doc_type?.trim() ?? "";
  const summary = doc.summary?.trim() ?? "";
  const isStructuralCategory =
    structuralType &&
    (category === structuralType || category === `${structuralType}模板`);
  const semanticCategory = isStructuralCategory ? "" : category;
  const isStructuralSummary =
    !semanticCategory &&
    structuralType &&
    (summary === structuralType || summary.startsWith(`${structuralType} · `));

  return {
    category: semanticCategory,
    summary: isStructuralSummary || summary === category ? "" : summary,
  };
}

export const dataTypeNames: Record<string, string> = {
  text: "文本",
  number: "数值",
  date: "日期",
  contact: "联系方式",
  identifier: "编号",
  boolean: "布尔",
};

export function addressLabel(address: string) {
  const pdfBlock = address.match(/^page:(\d+)\/block:(\d+)$/);
  if (pdfBlock)
    return `第 ${pdfBlock[1]} 页 · 第 ${Number(pdfBlock[2]) + 1} 块`;
  const paragraph = address.match(/^paragraph:(\d+)$/);
  if (paragraph) return `第 ${Number(paragraph[1]) + 1} 段`;
  const header = address.match(/^header:(\d+)\/paragraph:(\d+)$/);
  if (header) return `页眉 · 第 ${Number(header[2]) + 1} 段`;
  const footer = address.match(/^footer:(\d+)\/paragraph:(\d+)$/);
  if (footer) return `页脚 · 第 ${Number(footer[2]) + 1} 段`;
  const line = address.match(/^line:(\d+)\/offset:(\d+)$/);
  if (line)
    return `第 ${Number(line[1]) + 1} 行${Number(line[2]) ? "（续）" : ""}`;
  const cell = address.match(/^table:(\d+)\/row:(\d+)\/cell:(\d+)$/);
  if (cell)
    return `表 ${Number(cell[1]) + 1} · ${Number(cell[2]) + 1} 行 ${Number(cell[3]) + 1} 列`;
  if (/^image:\d+$/.test(address)) return "图片原件";
  return address.replace("!", " · ");
}
function docTone(name: string) {
  const lower = name.toLowerCase();
  if (lower.endsWith(".xlsx")) return "sheet";
  if (lower.endsWith(".docx")) return "word";
  if (lower.endsWith(".md")) return "note";
  return "text";
}

export function DocIcon({
  name,
  size = "md",
}: {
  name: string;
  size?: "sm" | "md";
}) {
  const lower = name.toLowerCase();
  if (lower.endsWith(".xlsx")) return <FileSpreadsheet className={`icon-${size}`} />;
  if (/\.(png|jpe?g)$/.test(lower)) return <Image className={`icon-${size}`} />;
  return <FileText className={`icon-${size}`} />;
}

export function DocBadge({
  name,
  size = "sm",
}: {
  name: string;
  size?: "sm" | "md";
}) {
  return (
    <span className={`doc-badge doc-badge-${size} tone-${docTone(name)}`}>
      <DocIcon name={name} size={size} />
    </span>
  );
}

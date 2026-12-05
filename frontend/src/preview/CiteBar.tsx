import { MessageSquarePlus, X } from "lucide-react";
import { useState } from "react";

export type CiteSelection = {
  label: string;
  preview: string;
} & ({ addresses: string[]; range?: never } | { range: SheetRange; addresses?: never });

export type SheetRange = {
  sheet: string;
  firstRow: number;
  lastRow: number;
  firstCol: number;
  lastCol: number;
};

export function formatCiteText(
  documentName: string,
  documentId: string,
  kind: "document" | "artifact",
  selection: CiteSelection,
  comment: string,
): string {
  const refKind = kind === "artifact" ? "生成文件" : "资料";
  const quote = selection.preview.trim().replace(/\s+/g, " ").slice(0, 140);
  const header = `[批注引用 · ${refKind}「${documentName}」(id=${documentId}) | 位置: ${selection.label}]`;
  const lines = [header];
  if (quote) lines.push(`原文片段：${quote}`);
  if (comment.trim()) lines.push(`批注说明：${comment.trim()}`);
  return lines.join("\n");
}

export function CiteBar({
  selection,
  onClear,
  onSubmit,
}: {
  selection: CiteSelection | null;
  onClear: () => void;
  onSubmit: (comment: string) => void;
}) {
  const [comment, setComment] = useState("");

  if (!selection) {
    return (
      <div className="cite-hint">
        选择段落或表格内容后可添加批注并引用到对话
      </div>
    );
  }

  function submit() {
    onSubmit(comment);
    setComment("");
  }

  return (
    <div className="cite-bar" role="region" aria-label="批注引用">
      <div className="cite-bar-meta">
        <span className="cite-badge" title={selection.label}>
          {selection.label}
        </span>
        {selection.preview && (
          <span className="cite-snippet" title={selection.preview}>
            {selection.preview.slice(0, 64)}
          </span>
        )}
        <button
          type="button"
          className="icon-button cite-clear"
          aria-label="取消选择"
          onClick={onClear}
        >
          <X size="var(--icon-sm)" />
        </button>
      </div>
      <div className="cite-bar-input">
        <input
          type="text"
          value={comment}
          onChange={(e) => setComment(e.target.value)}
          onKeyDown={(e) => {
            if (
              e.key === "Enter" &&
              !e.shiftKey &&
              !e.nativeEvent.isComposing &&
              e.keyCode !== 229
            ) {
              e.preventDefault();
              submit();
            }
          }}
          placeholder="批注说明（可选）"
          aria-label="批注说明"
        />
        <button type="button" className="primary cite-submit" onClick={submit}>
          <MessageSquarePlus size="var(--icon-sm)" />
          批注引用
        </button>
      </div>
    </div>
  );
}

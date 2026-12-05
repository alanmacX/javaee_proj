import { ChevronLeft, ChevronRight } from "lucide-react";
import { previewPageSize } from "./usePreview";

export function PreviewPagination({
  offset,
  total,
  onPage,
  loading,
}: {
  offset: number;
  total: number;
  onPage: (offset: number) => void;
  loading: boolean;
}) {
  if (total <= previewPageSize) return null;
  return (
    <>
      <button
        className="icon-button"
        aria-label="上一页"
        disabled={loading || offset === 0}
        onClick={() => onPage(Math.max(0, offset - previewPageSize))}
      >
        <ChevronLeft size="var(--icon-md)" />
      </button>
      <span>
        {offset + 1}–{Math.min(offset + previewPageSize, total)} / {total}
      </span>
      <button
        className="icon-button"
        aria-label="下一页"
        disabled={loading || offset + previewPageSize >= total}
        onClick={() => onPage(offset + previewPageSize)}
      >
        <ChevronRight size="var(--icon-md)" />
      </button>
    </>
  );
}

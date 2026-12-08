import { useEffect, useState } from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Loading } from "../workspace/WorkspaceFeedback";

const SAFE_LINK_RE = /^(?:https?:|mailto:|#)/i;
const SAFE_IMAGE_RE = /^https?:/i;

function decodeMarkdownBytes(buffer: ArrayBuffer): string {
  const bytes = new Uint8Array(buffer);
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
  } catch {
    try {
      text = new TextDecoder("gb18030").decode(bytes);
    } catch {
      text = new TextDecoder("utf-8").decode(bytes);
    }
  }
  return text.replace(/^\uFEFF/, "");
}

export function MarkdownPreview({
  url,
  name,
}: {
  url: string;
  name?: string;
}) {
  const [state, setState] = useState<{
    url: string;
    text: string | null;
    error: string | null;
  }>({ url, text: null, error: null });

  useEffect(() => {
    const controller = new AbortController();
    fetch(url, { signal: controller.signal })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(`无法加载 Markdown 文档（${response.status}）`);
        }
        return decodeMarkdownBytes(await response.arrayBuffer());
      })
      .then((text) => {
        setState({ url, text, error: null });
      })
      .catch((err: unknown) => {
        if (controller.signal.aborted) return;
        const message =
          err instanceof Error && err.message
            ? err.message
            : "无法加载 Markdown 文档";
        setState({ url, text: null, error: message });
      });
    return () => controller.abort();
  }, [url]);

  if (state.url !== url || (state.text === null && state.error === null)) {
    return <Loading />;
  }
  if (state.error) {
    return (
      <p role="alert" className="inline-error">
        {state.error}
      </p>
    );
  }
  if (!state.text?.trim()) {
    return <p className="panel-empty">无内容</p>;
  }

  return (
    <article
      className="markdown markdown-preview"
      aria-label={name ? `${name} · Markdown 预览` : "Markdown 预览"}
    >
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          h1: ({ children }) => <h2>{children}</h2>,
          h2: ({ children }) => <h3>{children}</h3>,
          h3: ({ children }) => <h4>{children}</h4>,
          h4: ({ children }) => <h5>{children}</h5>,
          h5: ({ children }) => <h6>{children}</h6>,
          h6: ({ children }) => <h6>{children}</h6>,
          a: ({ children, href }) => {
            if (!href || !SAFE_LINK_RE.test(href.trim())) {
              return <span>{children}</span>;
            }
            const isAnchor = href.trim().startsWith("#");
            return (
              <a
                href={href}
                target={isAnchor ? undefined : "_blank"}
                rel={isAnchor ? undefined : "noopener noreferrer"}
              >
                {children}
              </a>
            );
          },
          img: ({ src, alt }) => {
            if (!src || !SAFE_IMAGE_RE.test(src.trim())) {
              return alt ? <span>[{alt}]</span> : null;
            }
            return <img src={src} alt={alt ?? ""} loading="lazy" />;
          },
          table: ({ children }) => (
            <div className="markdown-table-scroll" tabIndex={0}>
              <table>{children}</table>
            </div>
          ),
        }}
      >
        {state.text}
      </ReactMarkdown>
    </article>
  );
}

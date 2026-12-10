import { useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

const openLayers: HTMLDivElement[] = [];
const focusableSelector =
  'button:not(:disabled), input:not(:disabled), textarea:not(:disabled), select:not(:disabled), a[href], [tabindex="0"]';

function focusableWithin(element?: HTMLElement | null) {
  return Array.from(
    element?.querySelectorAll<HTMLElement>(focusableSelector) ?? [],
  ).filter((item) => item.getClientRects().length > 0);
}

function setLayerInert(element: HTMLElement | null | undefined, inert: boolean) {
  if (!element) return;
  if ("inert" in HTMLElement.prototype) {
    element.inert = inert;
  } else {
    element.toggleAttribute("data-folio-inert", inert);
    if (inert) element.setAttribute("aria-hidden", "true");
    else element.removeAttribute("aria-hidden");
  }
}

type Props = {
  children: ReactNode;
  onDismiss: () => void;
  busy?: boolean;
  kind?: "form" | "preview" | "inspector" | "navigation";
  fallbackFocus?: string;
};

export function Sheet({
  children,
  onDismiss,
  busy = false,
  kind = "form",
  fallbackFocus,
}: Props) {
  const layer = useRef<HTMLDivElement>(null);
  const beganOutside = useRef(false);
  const dismiss = useRef(onDismiss);
  const pending = useRef(busy);
  dismiss.current = onDismiss;
  pending.current = busy;

  useLayoutEffect(() => {
    const surface = layer.current;
    if (!surface) return;
    const origin = document.activeElement as HTMLElement | null;
    const root = document.querySelector<HTMLElement>(".app");
    const underlying = openLayers.at(-1);
    openLayers.push(surface);
    const dialog = surface.querySelector<HTMLElement>('[role="dialog"]');
    const preferred = dialog?.querySelector<HTMLElement>("[data-autofocus]");
    const focusStart = () => (preferred || focusableWithin(dialog)[0] || dialog)?.focus();
    focusStart();
    setLayerInert(underlying, true);
    setLayerInert(root, true);
    const containLegacyFocus = (event: FocusEvent) => {
      if (openLayers.at(-1) !== surface || !(event.target instanceof Element)) return;
      if (surface.contains(event.target) || event.target.closest("[data-folio-menu], dialog[open]"))
        return;
      focusStart();
    };
    const keyboard = (event: KeyboardEvent) => {
      if (
        openLayers.at(-1) !== surface ||
        (event.target instanceof Element &&
          event.target.closest("[data-folio-menu], dialog[open]"))
      )
        return;
      if (event.key === "Escape") {
        if (
          event.isComposing ||
          event.keyCode === 229 ||
          (event.target instanceof Element &&
            event.target.closest("[data-sheet-inline-editor]"))
        )
          return;
        event.preventDefault();
        event.stopPropagation();
        if (!pending.current) dismiss.current();
      }
      if (event.key !== "Tab") return;
      const items = focusableWithin(dialog);
      const first = items[0],
        last = items.at(-1);
      if (!first) {
        event.preventDefault();
        dialog?.focus();
        return;
      }
      if (
        event.shiftKey &&
        (document.activeElement === first ||
          !dialog?.contains(document.activeElement))
      ) {
        event.preventDefault();
        last?.focus();
      } else if (
        !event.shiftKey &&
        (document.activeElement === last ||
          !dialog?.contains(document.activeElement))
      ) {
        event.preventDefault();
        first.focus();
      }
    };
    document.addEventListener("keydown", keyboard, true);
    const legacy = !("inert" in HTMLElement.prototype);
    if (legacy) document.addEventListener("focusin", containLegacyFocus, true);
    return () => {
      document.removeEventListener("keydown", keyboard, true);
      if (legacy) document.removeEventListener("focusin", containLegacyFocus, true);
      const wasTop = openLayers.at(-1) === surface;
      openLayers.splice(openLayers.indexOf(surface), 1);
      if (!wasTop) return;

      const previous = openLayers.at(-1);
      setLayerInert(previous, false);
      setLayerInert(root, Boolean(previous));
      queueMicrotask(() => {
        // Wait for the dismissed Sheet and any deleted trigger to leave the DOM.
        if (openLayers.at(-1) !== previous) return;
        if (origin?.isConnected && !origin.closest("[inert], [data-folio-inert]")) {
          origin.focus();
        } else if (previous) {
          const previousDialog =
            previous.querySelector<HTMLElement>('[role="dialog"]');
          (focusableWithin(previousDialog)[0] || previousDialog)?.focus();
        } else {
          const selector =
            fallbackFocus ??
            {
              inspector: '[aria-label="展开参考资料与结果"]',
              navigation: '[aria-label="展开对话列表"]',
              form: "",
              preview: "",
            }[kind];
          if (selector) document.querySelector<HTMLElement>(selector)?.focus();
        }
      });
    };
  }, []);

  return createPortal(
    <div
      ref={layer}
      className={`sheet-layer sheet-${kind}`}
      onPointerDown={(event) => {
        beganOutside.current = event.target === event.currentTarget;
      }}
      onClick={(event) => {
        if (
          beganOutside.current &&
          event.target === event.currentTarget &&
          !pending.current
        )
          dismiss.current();
      }}
    >
      {children}
    </div>,
    document.body,
  );
}

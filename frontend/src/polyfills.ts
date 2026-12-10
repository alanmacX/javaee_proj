function atIndex<T>(items: ArrayLike<T>, index: number): T | undefined {
  const normalized = Math.trunc(index) || 0;
  const target = normalized < 0 ? items.length + normalized : normalized;
  if (target < 0 || target >= items.length) return undefined;
  return items[target];
}

if (!Array.prototype.at) {
  Object.defineProperty(Array.prototype, "at", {
    value: function at<T>(this: ArrayLike<T>, index: number): T | undefined {
      return atIndex(this, index);
    },
    writable: true,
    configurable: true,
  });
}

if (!String.prototype.at) {
  Object.defineProperty(String.prototype, "at", {
    value: function at(this: string, index: number): string | undefined {
      return atIndex(this, index);
    },
    writable: true,
    configurable: true,
  });
}

if (!Object.hasOwn) {
  Object.defineProperty(Object, "hasOwn", {
    value: function hasOwn(target: object, key: PropertyKey): boolean {
      return (
        target != null &&
        Object.prototype.hasOwnProperty.call(Object(target), key)
      );
    },
    writable: true,
    configurable: true,
  });
}

if (typeof AbortSignal !== "undefined" && !("any" in AbortSignal)) {
  Object.defineProperty(AbortSignal, "any", {
    value: function any(signals: Iterable<AbortSignal>): AbortSignal {
      const controller = new AbortController();
      const list = Array.from(signals);
      for (const signal of list) {
        if (signal.aborted) {
          controller.abort((signal as { reason?: unknown }).reason);
          return controller.signal;
        }
      }
      const cleanups: Array<() => void> = [];
      const cleanup = () => {
        for (const fn of cleanups) fn();
        cleanups.length = 0;
      };
      for (const signal of list) {
        const onAbort = () => {
          cleanup();
          controller.abort((signal as { reason?: unknown }).reason);
        };
        signal.addEventListener("abort", onAbort, { once: true });
        cleanups.push(() => signal.removeEventListener("abort", onAbort));
      }
      return controller.signal;
    },
    writable: true,
    configurable: true,
  });
}

if (typeof crypto !== "undefined" && typeof crypto.randomUUID !== "function") {
  Object.defineProperty(crypto, "randomUUID", {
    value: function randomUUID(): `${string}-${string}-${string}-${string}-${string}` {
      const bytes = new Uint8Array(16);
      if (typeof crypto.getRandomValues === "function") {
        crypto.getRandomValues(bytes);
      } else {
        for (let i = 0; i < 16; i += 1) {
          bytes[i] = Math.floor(Math.random() * 256);
        }
      }
      bytes[6] = (bytes[6] & 0x0f) | 0x40;
      bytes[8] = (bytes[8] & 0x3f) | 0x80;
      const hex = Array.from(bytes, (b) => b.toString(16).padStart(2, "0"));
      return `${hex.slice(0, 4).join("")}-${hex.slice(4, 6).join("")}-${hex.slice(6, 8).join("")}-${hex.slice(8, 10).join("")}-${hex.slice(10, 16).join("")}` as `${string}-${string}-${string}-${string}-${string}`;
    },
    writable: true,
    configurable: true,
  });
}

import "./polyfills";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./style.css";

// Older Chromium can report backdrop-filter support while painting an opaque GPU layer.
const chromium = /\b(?:HeadlessChrome|Chrome|Chromium)\/(\d+)/.exec(navigator.userAgent);
const useStaticGlass =
  (chromium && Number(chromium[1]) < 110) ||
  new URLSearchParams(window.location.search).get("glass") === "compat";
if (useStaticGlass) document.documentElement.dataset.glassMode = "compat";

// CSS.supports("gap") also returns true on browsers with grid gap only.
const gapProbe = document.createElement("div");
gapProbe.style.cssText =
  "position:absolute;visibility:hidden;display:flex;flex-direction:column;gap:1px";
gapProbe.append(document.createElement("div"), document.createElement("div"));
document.body.append(gapProbe);
if (gapProbe.scrollHeight !== 1) {
  document.documentElement.dataset.flexGap = "unsupported";
}
gapProbe.remove();

createRoot(document.getElementById("root")!).render(<App />);

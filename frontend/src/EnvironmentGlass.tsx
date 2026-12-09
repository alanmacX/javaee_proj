import { useEffect, useRef, useState } from "react";
import { buildFrostedTexture } from "./frostedBlur";

import { fragment, vertex } from "./environmentGlassShaders";

/** Static environment optics. One shared context; no animation loop or pointer tracking. */
export function EnvironmentGlass({ environment }: { environment: string }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const [generation, setGeneration] = useState(0);
  useEffect(() => {
    const node = canvas.current!;
    const root = document.documentElement;
    const reduced = matchMedia("(prefers-reduced-transparency: reduce)");
    if (reduced.matches) {
      delete root.dataset.optics;
      node.hidden = true;
      const onPreferenceChange = () => {
        if (!reduced.matches) setGeneration((value) => value + 1);
      };
      reduced.addEventListener("change", onPreferenceChange);
      return () => reduced.removeEventListener("change", onPreferenceChange);
    }
    const gl = node.getContext("webgl", {
      alpha: true,
      antialias: false,
      depth: false,
      stencil: false,
      preserveDrawingBuffer: false,
    });
    if (!gl) return;
    let stopped = false,
      ready = false,
      frame = 0;
    const shaders: WebGLShader[] = [];
    const program = gl.createProgram();
    if (!program) return;
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ] as const) {
      const shader = gl.createShader(type);
      if (!shader) {
        gl.deleteProgram(program);
        for (const previous of shaders) gl.deleteShader(previous);
        return;
      }
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
        console.warn("Environment glass shader:", gl.getShaderInfoLog(shader));
        gl.deleteShader(shader);
        gl.deleteProgram(program);
        for (const previous of shaders) gl.deleteShader(previous);
        return;
      }
      shaders.push(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      for (const shader of shaders) gl.deleteShader(shader);
      gl.deleteProgram(program);
      return;
    }
    gl.useProgram(program);
    // Premultiplied source-over also composes the ornament over the window beneath it.
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.ONE, gl.ONE_MINUS_SRC_ALPHA);
    const buffer = gl.createBuffer();
    if (!buffer) {
      for (const shader of shaders) gl.deleteShader(shader);
      gl.deleteProgram(program);
      return;
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 1, -1, -1, 1, -1, 1, 1, -1, 1, 1]),
      gl.STATIC_DRAW,
    );
    const location = gl.getAttribLocation(program, "position");
    gl.enableVertexAttribArray(location);
    gl.vertexAttribPointer(location, 2, gl.FLOAT, false, 0, 0);
    const uniforms = Object.fromEntries(
      [
        "viewport",
        "imageSize",
        "bounds",
        "radius",
        "dark",
        "pixelRatio",
        "frosted",
        "surfaceRole",
      ].map((name) => [name, gl.getUniformLocation(program, name)]),
    );
    const texture = gl.createTexture();
    if (!texture) {
      for (const shader of shaders) gl.deleteShader(shader);
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
      return;
    }
    let imageWidth = 1,
      imageHeight = 1;
    let renderCount = 0;
    function render() {
      frame = 0;
      if (stopped || !ready || gl!.isContextLost()) return;
      if (reduced.matches) {
        delete root.dataset.optics;
        node.hidden = true;
        return;
      }
      node.hidden = false;
      // Static rendering can afford a bounded 2x target for clean rounded edges.
      const width = innerWidth,
        height = innerHeight;
      const ratio = Math.min(devicePixelRatio || 1, 2);
      const renderWidth = Math.round(width * ratio),
        renderHeight = Math.round(height * ratio);
      if (node.width !== renderWidth || node.height !== renderHeight) {
        node.width = renderWidth;
        node.height = renderHeight;
      }
      gl!.viewport(0, 0, renderWidth, renderHeight);
      gl!.uniform1f(uniforms.pixelRatio, ratio);
      gl!.disable(gl!.SCISSOR_TEST);
      gl!.clearColor(0, 0, 0, 0);
      gl!.clear(gl!.COLOR_BUFFER_BIT);
      gl!.uniform2f(uniforms.viewport, width, height);
      gl!.uniform2f(uniforms.imageSize, imageWidth, imageHeight);
      gl!.uniform1f(uniforms.dark, root.dataset.theme === "dark" ? 1 : 0);
      const app = document.querySelector<HTMLElement>(".app");
      if (!app) return;
      const style = getComputedStyle(app);
      const left = parseFloat(style.paddingLeft),
        top = parseFloat(style.paddingTop);
      const windowRect = {
        x: left,
        y: top,
        width: width - left - parseFloat(style.paddingRight),
        height: height - top - parseFloat(style.paddingBottom),
      };
      const padding = parseFloat(
        getComputedStyle(root).getPropertyValue("--optical-surface-outset"),
      );
      const windowRadius = parseFloat(
        getComputedStyle(root).getPropertyValue("--radius-window"),
      );
      const clear = () => {
        gl!.disable(gl!.SCISSOR_TEST);
        gl!.clear(gl!.COLOR_BUFFER_BIT);
      };
      const draw = (
        rect: { x: number; y: number; width: number; height: number },
        radius: number,
        role: number,
      ) => {
        const x = Math.max(0, Math.floor((rect.x - padding) * ratio));
        const y = Math.max(
          0,
          Math.floor((height - rect.y - rect.height - padding) * ratio),
        );
        const right = Math.min(
          renderWidth,
          Math.ceil((rect.x + rect.width + padding) * ratio),
        );
        const top = Math.min(
          renderHeight,
          Math.ceil((height - rect.y + padding) * ratio),
        );
        gl!.enable(gl!.SCISSOR_TEST);
        gl!.scissor(x, y, Math.max(0, right - x), Math.max(0, top - y));
        gl!.uniform4f(uniforms.bounds, rect.x, rect.y, rect.width, rect.height);
        gl!.uniform1f(uniforms.radius, radius);
        gl!.uniform1f(uniforms.surfaceRole, role);
        gl!.drawArrays(gl!.TRIANGLES, 0, 6);
      };
      let surfaceCount = 1;
      // Render each floating surface in isolation. Its transparent padding includes
      // the whole shadow and cannot copy a rectangular patch of the page behind it.
      for (const foreground of document.querySelectorAll<HTMLCanvasElement>(
        ".ornament-glass",
      )) {
        const parent = foreground.parentElement!;
        if (!parent.getClientRects().length) continue;
        const rect = parent.getBoundingClientRect();
        if (!rect.width || !rect.height) continue;
        const parentStyle = getComputedStyle(parent);
        const radius = Math.min(
          parseFloat(parentStyle.borderTopLeftRadius),
          rect.width / 2,
          rect.height / 2,
        );
        clear();
        draw(rect, radius, 1);
        const cssWidth = rect.width + padding * 2,
          cssHeight = rect.height + padding * 2;
        const targetWidth = Math.max(1, Math.round(cssWidth * ratio));
        const targetHeight = Math.max(1, Math.round(cssHeight * ratio));
        foreground.style.left = `${-padding - parseFloat(parentStyle.borderLeftWidth)}px`;
        foreground.style.top = `${-padding - parseFloat(parentStyle.borderTopWidth)}px`;
        foreground.style.width = `${cssWidth}px`;
        foreground.style.height = `${cssHeight}px`;
        if (
          foreground.width !== targetWidth ||
          foreground.height !== targetHeight
        ) {
          foreground.width = targetWidth;
          foreground.height = targetHeight;
        }
        const context = foreground.getContext("2d");
        if (!context) continue;
        context.clearRect(0, 0, targetWidth, targetHeight);
        const rawSx = Math.round((rect.x - padding) * ratio);
        const rawSy = Math.round((rect.y - padding) * ratio);
        const sx = Math.max(0, rawSx);
        const sy = Math.max(0, rawSy);
        const sxEnd = Math.min(node.width, rawSx + targetWidth);
        const syEnd = Math.min(node.height, rawSy + targetHeight);
        const sw = sxEnd - sx;
        const sh = syEnd - sy;
        if (sw > 0 && sh > 0) {
          context.drawImage(
            node,
            sx,
            sy,
            sw,
            sh,
            sx - rawSx,
            sy - rawSy,
            sw,
            sh,
          );
        }
        surfaceCount++;
      }
      // The shared rear canvas retains only the main window, not duplicate ornaments.
      clear();
      draw(windowRect, windowRadius, 0);
      node.dataset.renderCount = String(++renderCount);
      node.dataset.surfaceCount = String(surfaceCount);
      root.dataset.optics = "ready";
    }
    function schedule() {
      if (!frame && !stopped) frame = requestAnimationFrame(render);
    }
    const observed = new Set<Element>();
    const resize = new ResizeObserver(schedule);
    function syncSurfaces(initial = false) {
      const current = new Set(
        document.querySelectorAll(".app, .rail, .compose-row"),
      );
      let changed = initial;
      for (const element of observed)
        if (!current.has(element)) {
          resize.unobserve(element);
          observed.delete(element);
          changed = true;
        }
      for (const element of current)
        if (!observed.has(element)) {
          resize.observe(element);
          observed.add(element);
          changed = true;
        }
      if (changed) schedule();
    }
    const changes = new MutationObserver(() => syncSurfaces(false));
    changes.observe(document.body, { childList: true, subtree: true });
    const appearance = new MutationObserver(schedule);
    appearance.observe(root, {
      attributes: true,
      attributeFilter: ["data-theme"],
    });
    syncSurfaces(true);
    const onTransitionEnd = (event: TransitionEvent) => {
      if (
        event.target instanceof Element &&
        event.target.matches(".app, .rail, .compose-row")
      ) {
        schedule();
      }
    };
    window.addEventListener("resize", schedule);
    window.addEventListener("transitionend", onTransitionEnd);
    reduced.addEventListener("change", schedule);
    const lost = (event: Event) => {
      event.preventDefault();
      delete root.dataset.optics;
      node.hidden = true;
    };
    node.addEventListener("webglcontextlost", lost);
    // Retry setup after context restoration using the same mounted component.
    const restored = () => setGeneration((value) => value + 1);
    node.addEventListener("webglcontextrestored", restored);
    const image = new Image();
    image.onload = () => {
      if (stopped) return;
      imageWidth = image.naturalWidth;
      imageHeight = image.naturalHeight;
      const rough = buildFrostedTexture(image);
      gl.activeTexture(gl.TEXTURE0);
      gl.bindTexture(gl.TEXTURE_2D, texture);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      gl.texImage2D(
        gl.TEXTURE_2D,
        0,
        gl.RGBA,
        gl.RGBA,
        gl.UNSIGNED_BYTE,
        rough,
      );
      gl.uniform1i(uniforms.frosted, 0);
      ready = true;
      schedule();
    };
    image.src =
      environment === "corridor"
        ? "/environments/office-loft.jpg"
        : "/environments/office-lounge.jpg";
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      delete root.dataset.optics;
      image.onload = null;
      changes.disconnect();
      appearance.disconnect();
      resize.disconnect();
      window.removeEventListener("resize", schedule);
      window.removeEventListener("transitionend", onTransitionEnd);
      reduced.removeEventListener("change", schedule);
      node.removeEventListener("webglcontextlost", lost);
      node.removeEventListener("webglcontextrestored", restored);
      gl.deleteTexture(texture);
      for (const shader of shaders) gl.deleteShader(shader);
      gl.deleteBuffer(buffer);
      gl.deleteProgram(program);
    };
  }, [environment, generation]);
  return (
    <canvas ref={canvas} className="environment-glass" aria-hidden="true" />
  );
}

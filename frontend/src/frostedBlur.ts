/** Cross-browser Gaussian-like blur for frosted glass textures (works on Safari without ctx.filter). */

function boxBlurPass(
  src: Uint8ClampedArray,
  dst: Uint8ClampedArray,
  width: number,
  height: number,
  radius: number,
  horizontal: boolean,
) {
  const span = radius * 2 + 1;
  if (horizontal) {
    for (let y = 0; y < height; y++) {
      const row = y * width;
      let r = 0,
        g = 0,
        b = 0;
      for (let k = -radius; k <= radius; k++) {
        const idx = (row + Math.min(width - 1, Math.max(0, k))) * 4;
        r += src[idx];
        g += src[idx + 1];
        b += src[idx + 2];
      }
      for (let x = 0; x < width; x++) {
        const out = (row + x) * 4;
        dst[out] = r / span;
        dst[out + 1] = g / span;
        dst[out + 2] = b / span;
        dst[out + 3] = 255;
        const addIdx = (row + Math.min(width - 1, x + radius + 1)) * 4;
        const subIdx = (row + Math.max(0, x - radius)) * 4;
        r += src[addIdx] - src[subIdx];
        g += src[addIdx + 1] - src[subIdx + 1];
        b += src[addIdx + 2] - src[subIdx + 2];
      }
    }
  } else {
    for (let x = 0; x < width; x++) {
      let r = 0,
        g = 0,
        b = 0;
      for (let k = -radius; k <= radius; k++) {
        const idx = (Math.min(height - 1, Math.max(0, k)) * width + x) * 4;
        r += src[idx];
        g += src[idx + 1];
        b += src[idx + 2];
      }
      for (let y = 0; y < height; y++) {
        const out = (y * width + x) * 4;
        dst[out] = r / span;
        dst[out + 1] = g / span;
        dst[out + 2] = b / span;
        dst[out + 3] = 255;
        const addIdx = (Math.min(height - 1, y + radius + 1) * width + x) * 4;
        const subIdx = (Math.max(0, y - radius) * width + x) * 4;
        r += src[addIdx] - src[subIdx];
        g += src[addIdx + 1] - src[subIdx + 1];
        b += src[addIdx + 2] - src[subIdx + 2];
      }
    }
  }
}

export function buildFrostedTexture(image: HTMLImageElement): HTMLCanvasElement {
  const workWidth = Math.min(260, image.naturalWidth);
  const workHeight = Math.max(
    1,
    Math.round((workWidth * image.naturalHeight) / image.naturalWidth),
  );
  const pad = 20;
  const fullW = workWidth + pad * 2;
  const fullH = workHeight + pad * 2;

  const work = document.createElement("canvas");
  work.width = fullW;
  work.height = fullH;
  const wctx = work.getContext("2d")!;
  wctx.imageSmoothingEnabled = true;
  wctx.imageSmoothingQuality = "high";
  wctx.drawImage(image, pad, pad, workWidth, workHeight);
  // Clamp-extend edges so blur has no dark/transparent border fringe.
  wctx.drawImage(image, 0, 0, 1, image.naturalHeight, 0, pad, pad, workHeight);
  wctx.drawImage(
    image,
    image.naturalWidth - 1,
    0,
    1,
    image.naturalHeight,
    pad + workWidth,
    pad,
    pad,
    workHeight,
  );
  wctx.drawImage(work, 0, pad, fullW, 1, 0, 0, fullW, pad);
  wctx.drawImage(work, 0, pad + workHeight - 1, fullW, 1, 0, pad + workHeight, fullW, pad);

  const imgData = wctx.getImageData(0, 0, fullW, fullH);
  const bufA = new Uint8ClampedArray(imgData.data);
  const bufB = new Uint8ClampedArray(bufA.length);
  for (let pass = 0; pass < 3; pass++) {
    boxBlurPass(bufA, bufB, fullW, fullH, 5, true);
    boxBlurPass(bufB, bufA, fullW, fullH, 5, false);
  }
  imgData.data.set(bufA);
  wctx.putImageData(imgData, 0, 0);

  const out = document.createElement("canvas");
  out.width = workWidth * 2;
  out.height = workHeight * 2;
  const octx = out.getContext("2d")!;
  octx.imageSmoothingEnabled = true;
  octx.imageSmoothingQuality = "high";
  octx.drawImage(work, pad, pad, workWidth, workHeight, 0, 0, out.width, out.height);
  return out;
}

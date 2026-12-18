/* ==========================================================================
   Antigravity Mobile — Image Attachment Shrinking
   Resizes photos on the device so uploads stay small and fit through Ingress.
   ========================================================================== */

(() => {
  "use strict";

  const MAX_EDGE = 1600;
  const MAX_SOURCE_BYTES = 500 * 1024; // small originals (e.g. screenshots) are sent as-is
  // ~900k base64 chars ≈ 660 KB raw, so 4 images stay under Ingress's ~4 MiB frame limit.
  const MAX_DATA_URL_CHARS = 900_000;
  const JPEG_QUALITIES = [0.82, 0.7, 0.55, 0.4];

  // Longest edge is capped at maxEdge; never upscales; never returns 0px.
  function scaledSize(width, height, maxEdge = MAX_EDGE) {
    const w = Math.round(Number(width) || 0);
    const h = Math.round(Number(height) || 0);
    if (w <= 0 || h <= 0) return { width: 1, height: 1 };
    const longest = Math.max(w, h);
    if (longest <= maxEdge) return { width: w, height: h };
    const scale = maxEdge / longest;
    return {
      width: Math.max(1, Math.round(w * scale)),
      height: Math.max(1, Math.round(h * scale)),
    };
  }

  function attachmentFromDataUrl(file, dataUrl, mimeType) {
    const commaIdx = dataUrl.indexOf(",");
    return {
      kind: "image",
      name: (file && file.name) || "image",
      size: file && file.size,
      mimeType: mimeType || "image/jpeg",
      dataUrl,
      base64: commaIdx >= 0 ? dataUrl.slice(commaIdx + 1) : dataUrl,
    };
  }

  function readFileAsDataUrl(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result || ""));
      reader.onerror = () => reject(new Error("Could not read image"));
      reader.readAsDataURL(file);
    });
  }

  function loadBitmap(file) {
    return new Promise((resolve, reject) => {
      if (typeof createImageBitmap === "function") {
        createImageBitmap(file).then(resolve, reject);
        return;
      }
      const url = URL.createObjectURL(file);
      const img = new Image();
      img.onload = () => {
        URL.revokeObjectURL(url);
        resolve(img);
      };
      img.onerror = () => {
        URL.revokeObjectURL(url);
        reject(new Error("Could not decode image"));
      };
      img.src = url;
    });
  }

  function buildAttempts(keepPng) {
    const attempts = [];
    if (keepPng) {
      attempts.push({ maxEdge: MAX_EDGE, mimeType: "image/png", quality: undefined });
      attempts.push({ maxEdge: 1024, mimeType: "image/png", quality: undefined });
    }
    const jpegEdges = keepPng ? [1280, 1024] : [MAX_EDGE];
    jpegEdges.forEach((edge) => {
      JPEG_QUALITIES.forEach((quality) => {
        attempts.push({ maxEdge: edge, mimeType: "image/jpeg", quality });
      });
    });
    return attempts;
  }

  async function shrinkImageFile(file) {
    if (!file) throw new Error("No image selected");
    const type = String(file.type || "");
    const fastPathOk = file.size <= MAX_SOURCE_BYTES && type !== "image/heic" && type !== "image/heif";
    if (fastPathOk) {
      const originalUrl = await readFileAsDataUrl(file);
      if (originalUrl.length <= MAX_DATA_URL_CHARS) {
        return attachmentFromDataUrl(file, originalUrl, type || "image/jpeg");
      }
    }

    let bitmap;
    try {
      bitmap = await loadBitmap(file);
    } catch {
      throw new Error("Could not read image");
    }
    const width = Math.round(Number(bitmap.width || bitmap.naturalWidth) || 0);
    const height = Math.round(Number(bitmap.height || bitmap.naturalHeight) || 0);
    if (!width || !height) {
      if (typeof bitmap.close === "function") bitmap.close();
      throw new Error("Could not read image");
    }

    const attempts = buildAttempts(type === "image/png");
    try {
      for (const attempt of attempts) {
        const target = scaledSize(width, height, attempt.maxEdge);
        const canvas = document.createElement("canvas");
        canvas.width = target.width;
        canvas.height = target.height;
        const ctx = canvas.getContext("2d");
        if (!ctx || typeof ctx.drawImage !== "function") break;
        if (attempt.mimeType === "image/jpeg") {
          // Fill white so transparent PNGs re-encoded as JPEG do not turn black
          ctx.fillStyle = "#ffffff";
          ctx.fillRect(0, 0, target.width, target.height);
        }
        ctx.drawImage(bitmap, 0, 0, target.width, target.height);
        const dataUrl = String(canvas.toDataURL(attempt.mimeType, attempt.quality) || "");
        if (!dataUrl.startsWith("data:image/")) continue;
        if (dataUrl.length <= MAX_DATA_URL_CHARS) {
          return attachmentFromDataUrl(file, dataUrl, attempt.mimeType);
        }
      }
    } finally {
      if (typeof bitmap.close === "function") bitmap.close();
    }
    throw new Error("Image is too large. Try a smaller photo.");
  }

  window.AgImages = {
    MAX_EDGE,
    MAX_DATA_URL_CHARS,
    scaledSize,
    shrinkImageFile,
  };
})();

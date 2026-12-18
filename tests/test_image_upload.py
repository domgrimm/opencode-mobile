"""Tests for client-side image shrinking before upload (static/js/images.js)."""

from __future__ import annotations

import json
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
IMAGES_JS = ROOT / "antigravity-mobile" / "app" / "static" / "js" / "images.js"

NODE_SCRIPT = r"""
const fs = require('fs');
global.window = {};
eval(fs.readFileSync(__IMAGES_JS__, 'utf8'));
const { scaledSize, shrinkImageFile, MAX_EDGE, MAX_DATA_URL_CHARS } = window.AgImages;

let closedCount = 0;
let encodeCalls = [];
let lastCanvas = null;
let encodePlan = () => 200;

global.FileReader = class {
  readAsDataURL(file) {
    this.result = file._dataUrl || '';
    if (this.onload) this.onload();
  }
};
global.createImageBitmap = async (file) => ({
  width: file._w,
  height: file._h,
  close() { closedCount += 1; },
});
global.document = {
  createElement() {
    const canvas = {
      width: 0,
      height: 0,
      getContext() {
        return { fillStyle: '', fillRect() {}, drawImage() {} };
      },
      toDataURL(mime, quality) {
        lastCanvas = { width: canvas.width, height: canvas.height, mime, quality };
        encodeCalls.push(lastCanvas);
        const len = encodePlan(encodeCalls.length - 1, mime, quality);
        const prefix = 'data:' + mime + ';base64,';
        return prefix + 'A'.repeat(Math.max(0, len - prefix.length));
      },
    };
    return canvas;
  },
};

(async () => {
  const out = {};
  out.limits = { maxEdge: MAX_EDGE, maxChars: MAX_DATA_URL_CHARS };
  out.photo = scaledSize(4000, 3000);
  out.portrait = scaledSize(1170, 2532);
  out.small = scaledSize(800, 600);
  out.zero = scaledSize(0, 0);

  // 1. Small originals pass through untouched
  const smallFile = { name: 'shot.png', type: 'image/png', size: 1000, _dataUrl: 'data:image/png;base64,' + 'B'.repeat(100) };
  const att1 = await shrinkImageFile(smallFile);
  out.smallPass = {
    mime: att1.mimeType,
    name: att1.name,
    sameDataUrl: att1.dataUrl === smallFile._dataUrl,
    base64Start: att1.base64.slice(0, 4),
  };

  // 2. Large photo is resized and JPEG encoded
  encodeCalls = []; closedCount = 0; lastCanvas = null; encodePlan = () => 100000;
  const att2 = await shrinkImageFile({ name: 'IMG_1.JPG', type: 'image/jpeg', size: 5000000, _w: 4000, _h: 3000 });
  out.photoAtt = {
    mime: att2.mimeType,
    size: lastCanvas.width + 'x' + lastCanvas.height,
    quality: lastCanvas.quality,
    base64Len: att2.base64.length,
    closed: closedCount,
  };

  // 3. Oversized encodings step down quality until they fit
  encodeCalls = []; closedCount = 0; lastCanvas = null;
  encodePlan = (i) => (i < 2 ? MAX_DATA_URL_CHARS + 50000 : 100000);
  const att3 = await shrinkImageFile({ name: 'noisy.jpg', type: 'image/jpeg', size: 9000000, _w: 3000, _h: 4000 });
  out.ladder = {
    attempts: encodeCalls.map((c) => [c.width, c.mime, c.quality]),
    mime: att3.mimeType,
    closed: closedCount,
  };

  // 4. PNG stays PNG when it fits
  encodeCalls = []; closedCount = 0; lastCanvas = null; encodePlan = () => 100000;
  const att4 = await shrinkImageFile({ name: 'ui.png', type: 'image/png', size: 2000000, _w: 2000, _h: 1000 });
  out.pngKeep = { mime: att4.mimeType, firstMime: encodeCalls[0].mime, firstWidth: encodeCalls[0].width };

  // 5. PNG that stays too large falls back to JPEG
  encodeCalls = []; closedCount = 0; lastCanvas = null;
  encodePlan = (i) => (i < 4 ? MAX_DATA_URL_CHARS + 1000 : 100000);
  const att5 = await shrinkImageFile({ name: 'big.png', type: 'image/png', size: 3000000, _w: 2000, _h: 1000 });
  out.pngFallback = {
    mime: att5.mimeType,
    calls: encodeCalls.map((c) => [c.width, c.mime]),
  };

  // 6. Every attempt too large -> clear error, bitmap closed
  encodeCalls = []; closedCount = 0; encodePlan = () => MAX_DATA_URL_CHARS + 1000;
  let rejectMessage = '';
  try {
    await shrinkImageFile({ name: 'huge.jpg', type: 'image/jpeg', size: 9000000, _w: 4000, _w2: 4000, _h: 3000 });
  } catch (err) {
    rejectMessage = String((err && err.message) || err);
  }
  out.reject = { message: rejectMessage, closed: closedCount, attempts: encodeCalls.length };

  console.log(JSON.stringify(out));
})().catch((err) => { console.error(err); process.exit(1); });
"""


class ImageUploadTests(unittest.TestCase):
    def test_scaled_size_and_shrink_flow(self) -> None:
        script = NODE_SCRIPT.replace("__IMAGES_JS__", json.dumps(str(IMAGES_JS)))
        out = json.loads(subprocess.check_output(["node", "-e", script], text=True, timeout=20))

        self.assertEqual(out["limits"]["maxEdge"], 1600)
        self.assertEqual(out["photo"], {"width": 1600, "height": 1200})
        self.assertEqual(out["portrait"], {"width": 739, "height": 1600})
        self.assertEqual(out["small"], {"width": 800, "height": 600})
        self.assertEqual(out["zero"], {"width": 1, "height": 1})

        self.assertEqual(out["smallPass"]["mime"], "image/png")
        self.assertEqual(out["smallPass"]["name"], "shot.png")
        self.assertTrue(out["smallPass"]["sameDataUrl"])
        self.assertEqual(out["smallPass"]["base64Start"], "BBBB")

        self.assertEqual(out["photoAtt"]["mime"], "image/jpeg")
        self.assertEqual(out["photoAtt"]["size"], "1600x1200")
        self.assertEqual(out["photoAtt"]["quality"], 0.82)
        self.assertEqual(out["photoAtt"]["closed"], 1)
        self.assertGreater(out["photoAtt"]["base64Len"], 99900)

        # Two oversized encodes, then quality 0.55 fits
        self.assertEqual(len(out["ladder"]["attempts"]), 3)
        self.assertEqual(out["ladder"]["attempts"][0], [1200, "image/jpeg", 0.82])
        self.assertEqual(out["ladder"]["attempts"][2], [1200, "image/jpeg", 0.55])
        self.assertEqual(out["ladder"]["mime"], "image/jpeg")
        self.assertEqual(out["ladder"]["closed"], 1)

        self.assertEqual(out["pngKeep"], {"mime": "image/png", "firstMime": "image/png", "firstWidth": 1600})
        self.assertEqual(out["pngFallback"]["mime"], "image/jpeg")
        self.assertEqual(
            out["pngFallback"]["calls"][:3],
            [[1600, "image/png"], [1024, "image/png"], [1280, "image/jpeg"]],
        )

        self.assertIn("too large", out["reject"]["message"].lower())
        self.assertEqual(out["reject"]["closed"], 1)
        self.assertGreater(out["reject"]["attempts"], 0)


if __name__ == "__main__":
    unittest.main()

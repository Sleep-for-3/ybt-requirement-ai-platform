const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright");

const DIR = process.argv[2];

(async () => {
  const files = fs.readdirSync(DIR).filter((f) => f.endsWith(".svg"));
  const browser = await chromium.launch();
  for (const f of files) {
    const p = path.join(DIR, f);
    const svg = fs.readFileSync(p, "utf8");
    const m = svg.match(/width="(\d+)" height="(\d+)"/);
    const w = +m[1], h = +m[2];
    const page = await browser.newPage({ viewport: { width: w, height: h }, deviceScaleFactor: 2 });
    await page.setContent(`<html><body style="margin:0;background:#fff">${svg}</body></html>`, { waitUntil: "load" });
    await page.screenshot({ path: p.replace(/\.svg$/, ".png"), fullPage: false });
    console.log(f, `${w}x${h}`);
    await page.close();
  }
  await browser.close();
})();

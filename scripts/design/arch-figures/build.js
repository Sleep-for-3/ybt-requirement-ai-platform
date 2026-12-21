/**
 * 重新生成 docs/design/架构图/ 下的架构图（PNG + SVG）。
 *
 * 用法（在 ai-platform/ 目录）：
 *   node scripts/design/arch-figures/build.js
 *
 * 依赖 playwright（已在 frontend/node_modules 中），使用其自带的 chromium。
 * 图本身由 gen.js 以显式坐标绘制，dsl.js 提供卡片刻度、正交连线与箭头。
 * 不用 Mermaid：多子图结构的自动布局会把图画成过宽或过高的条状。
 */
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const root = path.resolve(__dirname, "../../..");
const outDir = path.join(root, "docs/design/架构图");
const tmpDir = path.join(outDir, ".build");

fs.rmSync(tmpDir, { recursive: true, force: true });
fs.mkdirSync(tmpDir, { recursive: true });

execFileSync(process.execPath, [path.join(__dirname, "gen.js"), tmpDir], { stdio: "inherit" });

process.env.NODE_PATH = path.join(root, "frontend/node_modules");
execFileSync(process.execPath, [path.join(__dirname, "shot.js"), tmpDir], { stdio: "inherit" });

for (const name of fs.readdirSync(tmpDir)) {
  fs.copyFileSync(path.join(tmpDir, name), path.join(outDir, name));
}
fs.rmSync(tmpDir, { recursive: true, force: true });
console.log("架构图已写入", path.relative(root, outDir));

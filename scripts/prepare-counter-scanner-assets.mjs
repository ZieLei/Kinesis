import { copyFile, mkdir } from "node:fs/promises";
import { join } from "node:path";

// Copies the ONNX Runtime (WebAssembly) files the Counter Scanner worker needs
// into public/counter-scanner/ort so they are served from the app's own origin.
// Run after changing the onnxruntime-web version:
//   node scripts/prepare-counter-scanner-assets.mjs
// The model and reference vectors come from ml/ (see ml/README.md).

const source = join(process.cwd(), "node_modules", "onnxruntime-web", "dist");
const target = join(process.cwd(), "public", "counter-scanner", "ort");

const files = [
  "ort.wasm.min.js",
  "ort-wasm-simd-threaded.mjs",
  "ort-wasm-simd-threaded.wasm",
];

await mkdir(target, { recursive: true });

for (const file of files) {
  await copyFile(join(source, file), join(target, file));
}

console.log(`Copied ${files.length} ONNX Runtime files to ${target}`);

import fs from "node:fs";
import path from "node:path";

const src = path.resolve("frontend/public");
const dest = path.resolve("public");

fs.rmSync(dest, { recursive: true, force: true });
fs.mkdirSync(dest, { recursive: true });
fs.cpSync(src, dest, { recursive: true });
console.log("Copied frontend/public -> public/");

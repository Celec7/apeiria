import { readFile, readdir, stat } from "node:fs/promises";
import path from "node:path";
import process from "node:process";

const root = process.cwd();
const fontRoot = path.join(root, "src/assets/fonts");
const requiredFonts = [
  "roboto-latin-400.woff2",
  "roboto-latin-500.woff2",
  "roboto-latin-600.woff2",
  "roboto-latin-700.woff2",
  "material-symbols-outlined.woff2",
  "material-symbols-rounded.woff2",
];
const sourceRoots = [
  "src/app",
  "src/features",
  "src/shared",
  "src/components/yam3x",
];
const ignoredDirectories = new Set(["node_modules", "dist", ".vite"]);
const errors = [];

async function sourceFiles(directory) {
  const files = [];
  for (const entry of await readdir(directory, { withFileTypes: true })) {
    if (ignoredDirectories.has(entry.name)) continue;
    const target = path.join(directory, entry.name);
    if (entry.isDirectory()) files.push(...(await sourceFiles(target)));
    else if (/\.(vue|ts|css)$/.test(entry.name)) files.push(target);
  }
  return files;
}

for (const file of requiredFonts) {
  try {
    const info = await stat(path.join(fontRoot, file));
    if (info.size === 0) errors.push(`${file}: empty font file`);
  } catch {
    errors.push(`${file}: missing self-hosted font file`);
  }
}

const iconNames = new Set(
  (await readFile(path.join(fontRoot, "icon-names.txt"), "utf8"))
    .split(/\s+/)
    .filter(Boolean),
);
for (const sourceRoot of sourceRoots) {
  for (const file of await sourceFiles(path.join(root, sourceRoot))) {
    const source = await readFile(file, "utf8");
    const relative = path.relative(root, file).split(path.sep).join("/");
    if (/fonts\.(googleapis|gstatic)\.com/.test(source))
      errors.push(`${relative}: external Google Fonts URL`);
    if (!file.endsWith(".vue")) continue;
    for (const match of source.matchAll(/<Icon\b[^>]*?\sname="([^"]+)"/gs)) {
      const name = match[1];
      if (!iconNames.has(name))
        errors.push(`${relative}: icon "${name}" is not in icon-names.txt`);
    }
    if (!/^src\/(app|features)\//.test(relative)) continue;
    for (const match of source.matchAll(
      /<Button\b[^>]*>([\s\S]*?)<\/Button\s*>/g,
    )) {
      const label = match[1]
        .replace(/<template\b[^>]*>[\s\S]*?<\/template>/g, "")
        .trim();
      if (label.includes("{{") || label.includes("<")) continue;
      if ((label.match(/\p{Script=Han}/gu) ?? []).length <= 4) continue;
      const line = source.slice(0, match.index).split("\n").length;
      errors.push(
        `${relative}:${line}: button label exceeds four Chinese characters: ${label}`,
      );
    }
    for (const match of source.matchAll(/<InlineMessage\b[^>]*>/gs)) {
      const tag = match[0];
      if (!/\btone=|:tone=/.test(tag) || /tone="info"/.test(tag)) continue;
      if (/\bannouncement=/.test(tag)) continue;
      const line = source.slice(0, match.index).split("\n").length;
      errors.push(
        `${relative}:${line}: non-info InlineMessage needs an explicit announcement prop`,
      );
    }
  }
}
for (const file of await sourceFiles(path.join(root, "src"))) {
  if (!file.endsWith(".ts") && !file.endsWith(".vue")) continue;
  const source = await readFile(file, "utf8");
  const relative = path.relative(root, file).split(path.sep).join("/");
  for (const match of source.matchAll(/\bicon:\s*["']([^"']+)["']/g)) {
    const name = match[1];
    if (!iconNames.has(name))
      errors.push(`${relative}: icon "${name}" is not in icon-names.txt`);
  }
}

if (errors.length) {
  for (const error of errors) console.error(error);
  process.exitCode = 1;
} else {
  console.log(
    `OK: ${requiredFonts.length} self-hosted font files, ${iconNames.size} icon names checked.`,
  );
}

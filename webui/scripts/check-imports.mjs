#!/usr/bin/env node
/**
 * Enforce the WebUI layer and feature dependency boundaries.
 *
 * Rules:
 * - shared code must not import app or feature code;
 * - production feature code must not import app code;
 * - the feature graph must be acyclic;
 * - once a feature publishes `public.ts`, other features only import that file.
 */

import { existsSync, readFileSync, readdirSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const src = path.join(root, "src");

const violations = [];
const featureEdges = new Map();

function toPosix(value) {
  return value.split(path.sep).join("/");
}

function collect(directory) {
  return readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) return collect(full);
    return /\.(ts|vue)$/.test(entry.name) ? [full] : [];
  });
}

function isVendor(relative) {
  return (
    relative.startsWith("src/components/yam3x/") ||
    relative.startsWith("src/lib/yam3x/")
  );
}

function isTest(relative) {
  return (
    relative.endsWith(".test.ts") ||
    relative.includes("/__tests__/") ||
    relative.startsWith("src/shared/test/")
  );
}

function imports(source) {
  const found = [];
  source.split("\n").forEach((line, index) => {
    const pattern = /(?:from\s+|import\s*\(\s*)["']([^"']+)["']/g;
    for (const match of line.matchAll(pattern)) {
      found.push({ specifier: match[1], line: index + 1 });
    }
  });
  return found;
}

function resolveImport(relative, specifier) {
  let target;
  if (specifier.startsWith("@/")) target = path.posix.join("src", specifier.slice(2));
  else if (specifier.startsWith("."))
    target = path.posix.normalize(
      path.posix.join(path.posix.dirname(relative), specifier),
    );
  else return undefined;
  return target.replace(/\.(ts|vue)$/, "");
}

function featureOf(relative) {
  const parts = relative.split("/");
  return parts[0] === "src" && parts[1] === "features" ? parts[2] : undefined;
}

function layerOf(relative) {
  if (relative.startsWith("src/shared/")) return "shared";
  if (relative.startsWith("src/app/")) return "app";
  const feature = featureOf(relative);
  return feature ? `features/${feature}` : undefined;
}

function report(key, location, message) {
  violations.push({ key, location, message });
}

function checkLayers(source, target, line) {
  const sourceLayer = layerOf(source);
  const targetLayer = layerOf(target);
  if (sourceLayer === "shared" && (targetLayer === "app" || targetLayer?.startsWith("features/"))) {
    report(
      `shared->${targetLayer.startsWith("app") ? "app" : "feature"}:${source}`,
      `${source}:${line}`,
      `shared code must not import ${targetLayer}`,
    );
  }
  if (sourceLayer?.startsWith("features/") && targetLayer === "app") {
    report(
      `feature->app:${source}`,
      `${source}:${line}`,
      "feature code must not import app code",
    );
  }
}

function recordFeatureEdge(source, target, line) {
  const from = featureOf(source);
  const to = featureOf(target);
  if (!from || !to || from === to) return;
  if (!featureEdges.has(from)) featureEdges.set(from, new Set());
  featureEdges.get(from).add(to);

  const publicEntry = path.posix.join("src/features", to, "public.ts");
  if (
    existsSync(path.join(root, publicEntry)) &&
    target !== publicEntry.replace(/\.ts$/, "") &&
    !target.startsWith(publicEntry.replace(/\.ts$/, "") + "/")
  ) {
    report(
      `deep:${source}->${to}`,
      `${source}:${line}`,
      `import @/features/${to}/public instead of ${target}`,
    );
  }
}

function detectCycles() {
  let nextIndex = 0;
  const indices = new Map();
  const lowLinks = new Map();
  const stack = [];
  const onStack = new Set();
  const components = [];

  function connect(node) {
    indices.set(node, nextIndex);
    lowLinks.set(node, nextIndex);
    nextIndex += 1;
    stack.push(node);
    onStack.add(node);

    for (const next of [...(featureEdges.get(node) ?? [])].sort()) {
      if (!indices.has(next)) {
        connect(next);
        lowLinks.set(node, Math.min(lowLinks.get(node), lowLinks.get(next)));
      } else if (onStack.has(next)) {
        lowLinks.set(node, Math.min(lowLinks.get(node), indices.get(next)));
      }
    }

    if (lowLinks.get(node) !== indices.get(node)) return;
    const component = [];
    let current;
    do {
      current = stack.pop();
      onStack.delete(current);
      component.push(current);
    } while (current !== node);
    components.push(component);
  }

  for (const node of [...featureEdges.keys()].sort()) {
    if (!indices.has(node)) connect(node);
  }

  for (const component of components) {
    if (component.length < 2) continue;
    const cycle = [...component].sort();
    report(
      `cycle:${cycle.join(",")}`,
      cycle.join(" -> "),
      `feature cycle: ${cycle.join(" -> ")}`,
    );
  }
}

for (const file of collect(src)) {
  const relative = toPosix(path.relative(root, file));
  if (isVendor(relative) || isTest(relative)) continue;
  for (const { specifier, line } of imports(readFileSync(file, "utf8"))) {
    const target = resolveImport(relative, specifier);
    if (!target || !target.startsWith("src/")) continue;
    checkLayers(relative, target, line);
    recordFeatureEdge(relative, target, line);
  }
}

detectCycles();

if (violations.length) {
  for (const violation of violations) {
    console.error(`${violation.location}: ${violation.message}`);
  }
  console.error(`\n${violations.length} import boundary violation(s)`);
  process.exit(1);
}

console.log("Import boundaries are valid.");

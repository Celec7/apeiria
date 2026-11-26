// Vue preserves empty strings only when String precedes Boolean in inferred prop types.
export type Value =
  string | number | boolean | null | Value[] | { [key: string]: Value };
export interface Schema {
  $ref?: string;
  type?: string | string[];
  title?: string;
  description?: string;
  default?: Value;
  enum?: Value[];
  const?: Value;
  properties?: Record<string, Schema>;
  additionalProperties?: Schema | boolean;
  items?: Schema;
  anyOf?: Schema[];
  oneOf?: Schema[];
  allOf?: Schema[];
  $defs?: Record<string, Schema>;
  format?: string;
  writeOnly?: boolean;
  [key: string]: unknown;
}
export function object(
  value: Value | undefined,
): value is Record<string, Value> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
/** Resolve only local references, retaining native schema rather than inventing field rules. */
export function resolve(schema: Schema, root: Schema): Schema {
  let result = schema;
  const seen = new Set<string>();
  while (result.$ref?.startsWith("#/") && !seen.has(result.$ref)) {
    seen.add(result.$ref);
    let target: unknown = root;
    for (const key of result.$ref
      .slice(2)
      .split("/")
      .map((part) => part.replace(/~1/g, "/").replace(/~0/g, "~"))) {
      target =
        target && typeof target === "object" && Object.hasOwn(target, key)
          ? (target as Record<string, unknown>)[key]
          : undefined;
    }
    if (!target || typeof target !== "object") break;
    const { $ref: _reference, ...rest } = result;
    result = { ...target, ...rest };
  }
  return result;
}
/** Narrow one nullable shape for its editor without choosing among competing types. */
export function inputSchema(schema: Schema, root: Schema): Schema {
  const native = resolve(schema, root);
  const branches = native.anyOf || native.oneOf;
  const options = branches?.filter(
    (branch) => resolve(branch, root).type !== "null",
  );
  const types = Array.isArray(native.type)
    ? native.type.filter((type) => type !== "null")
    : [];
  if (types.length === 1) return { ...native, type: types[0] };
  return options?.length === 1
    ? {
        ...native,
        ...resolve(options[0]!, root),
        anyOf: undefined,
        oneOf: undefined,
      }
    : native;
}

/** Keep primitive list entries inline; composite and ambiguous shapes need disclosure. */
export function scalar(schema: Schema, root: Schema): boolean {
  const input = inputSchema(schema, root);
  return (
    !input.anyOf &&
    !input.oneOf &&
    !input.allOf &&
    !Array.isArray(input.type) &&
    !input.$ref &&
    ["string", "integer", "number", "boolean"].includes(kind(input))
  );
}

export function kind(schema: Schema, value?: Value): string {
  if (typeof schema.type === "string") return schema.type;
  if (schema.properties || schema.additionalProperties) return "object";
  if (Array.isArray(value)) return "array";
  if (object(value)) return "object";
  return value === null || value === undefined
    ? "unknown"
    : typeof value === "number"
      ? "number"
      : typeof value;
}
export function blank(schema: Schema): Value {
  if (Object.hasOwn(schema, "default"))
    return JSON.parse(JSON.stringify(schema.default));
  switch (kind(schema)) {
    case "object":
      return {};
    case "array":
      return [];
    case "boolean":
      return false;
    case "number":
    case "integer":
      return 0;
    case "string":
      return "";
    default:
      return null;
  }
}
/** Refuse numbers that JSON cannot round-trip without losing a saved configuration value. */
export function safe(value: unknown): boolean {
  if (typeof value === "number")
    return (
      Number.isFinite(value) &&
      (!Number.isInteger(value) || Number.isSafeInteger(value))
    );
  if (Array.isArray(value)) return value.every(safe);
  if (value && typeof value === "object")
    return Object.values(value).every(safe);
  return true;
}

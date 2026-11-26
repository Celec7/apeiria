import { equal } from "@/shared/lib/equal";
import { describe, expect, it } from "vitest";
import { blank, inputSchema, resolve, safe } from "./schema";
describe("native configuration values", () => {
  it("resolves local references without dropping annotations and terminates cycles", () => {
    const root = {
      $defs: {
        item: { type: "integer", default: 2 },
        loop: { $ref: "#/$defs/loop" },
      },
    };
    expect(
      resolve({ $ref: "#/$defs/item", description: "preserved" }, root),
    ).toEqual({ type: "integer", default: 2, description: "preserved" });
    expect(resolve({ $ref: "#/$defs/loop" }, root).$ref).toBe("#/$defs/loop");
  });
  it("distinguishes omitted fields, null, and empty containers without key-order conflicts", () => {
    expect(equal({}, { value: null })).toBe(false);
    expect(equal({ value: null }, { value: [] })).toBe(false);
    expect(equal({ a: 1, b: 2 }, { b: 2, a: 1 })).toBe(true);
    expect(equal(JSON.parse('{"__proto__":1}'), {})).toBe(false);
    expect(safe({ value: 9007199254740992 })).toBe(false);
    expect(safe({ value: 1.25 })).toBe(true);
  });
  it("copies user-requested item defaults independently", () => {
    const schema = { default: { value: [1] } };
    const first = blank(schema) as { value: number[] };
    first.value.push(2);
    expect(blank(schema)).toEqual({ value: [1] });
  });
});

it("narrows one nullable editor branch without choosing between competing types", () => {
  const root = {
    $defs: { text: { type: "string", description: "native" } },
  };
  expect(
    inputSchema({ anyOf: [{ type: "null" }, { $ref: "#/$defs/text" }] }, root),
  ).toMatchObject({ type: "string", description: "native" });
  expect(inputSchema({ type: ["string", "null"] }, root)).toMatchObject({
    type: "string",
  });
  expect(
    inputSchema({ anyOf: [{ type: "number" }, { type: "string" }] }, root)
      .anyOf,
  ).toHaveLength(2);
});

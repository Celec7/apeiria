import { describe, expect, it } from "vitest";
import {
  copyRules,
  describeScope,
  emptyScope,
  equalRules,
  scopeError,
  selectRules,
  subjectScope,
  type Rule,
} from "./types";
describe("native access identities", () => {
  it("replaces a candidate scope with its complete platform and Bot namespace", () => {
    expect(
      subjectScope({
        type: "channel",
        platform: "satori.discord",
        bot: "discord:100",
        kind: "channel",
        parent: "",
        id: "000123",
        name: null,
      }),
    ).toEqual({
      ...emptyScope(),
      platform: "satori.discord",
      bot: "discord:100",
      kind: "channel",
      parent: "",
      channel: "000123",
    });
    expect(
      subjectScope({
        type: "user",
        platform: "qq",
        bot: "app-2",
        kind: null,
        parent: null,
        id: "same-id",
        name: "User",
      }),
    ).toEqual({
      ...emptyScope(),
      platform: "qq",
      bot: "app-2",
      user: "same-id",
    });
  });
  it("requires a platform even for an explicit absent parent and keeps it distinct from an unrestricted parent", () => {
    expect(scopeError({ ...emptyScope(), parent: "" })).not.toBe("");
    expect(
      scopeError({ ...emptyScope(), platform: "webchat", parent: "" }),
    ).toBe("");
    const rule: Rule = {
      id: "rule",
      plugin: null,
      action: "deny",
      scope: { ...emptyScope(), platform: "webchat", parent: "" },
    };
    expect(
      equalRules([rule], [{ ...rule, scope: { ...rule.scope, parent: null } }]),
    ).toBe(false);
    expect(
      equalRules(
        [rule, { ...rule, id: "other" }],
        [{ ...rule, id: "other" }, rule],
      ),
    ).toBe(true);
  });
});

it("selects, copies and describes rules without mutating the saved scope", () => {
  const scope = { ...emptyScope(), platform: "webchat", bot: "bot" };
  const rules: Rule[] = [
    { id: "b", plugin: "plugin", action: "deny", scope },
    { id: "a", plugin: "plugin", action: "allow", scope },
    { id: "c", plugin: "other", action: "deny", scope },
  ];
  const policy = { revision: 1, paused: [], rules };
  expect(selectRules(policy, "plugin").map((rule) => rule.id)).toEqual([
    "b",
    "a",
  ]);
  const copied = copyRules(rules);
  copied[0]!.scope.user = "changed";
  expect(rules[0]!.scope.user).toBeNull();
  expect(rules[0]!.scope.user).toBeNull();
  expect(describeScope({ ...scope, parent: "", channel: "room" })).toContain(
    "明确无父场景",
  );
  expect(describeScope(emptyScope())).toBe("不限作用域");
});

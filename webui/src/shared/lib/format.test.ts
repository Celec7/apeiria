import { expect, it } from "vitest";
import {
  formatDateTime,
  formatNumber,
  formatRelativeTime,
  formatTime,
} from "./format";

it("formats displayed values with the management UI locale", () => {
  expect(formatNumber(1234)).toBe("1,234");
  expect(formatNumber(1536.78, { maximumFractionDigits: 1 })).toBe("1,536.8");
  expect(formatDateTime(Date.UTC(2026, 0, 2, 12))).toMatch(/^2026年1月/);
  expect(formatTime(Date.UTC(2026, 0, 2, 12))).toMatch(/^\d{2}:\d{2}:\d{2}$/);
});

it("formats recent update checks relative to the current time", () => {
  const now = Date.UTC(2026, 0, 2, 12);
  expect(formatRelativeTime(now - 30_000, now)).toBe("刚刚");
  expect(formatRelativeTime(now - 2 * 60_000, now)).toBe("2分钟前");
  expect(formatRelativeTime(now - 3 * 3600_000, now)).toBe("3小时前");
  expect(formatRelativeTime(now - 2 * 86400_000, now)).toBe("前天");
  expect(formatRelativeTime(now - 30 * 86400_000, now)).toMatch(/^2025年12月/);
});

it("keeps future and distant past values readable", () => {
  const now = Date.UTC(2026, 0, 2, 12);
  expect(formatRelativeTime(now + 2 * 60_000, now)).toBe("2分钟后");
  expect(formatRelativeTime(now - 8 * 86400_000, now)).toMatch(/^2025年/);
  expect(formatRelativeTime(new Date(now), now)).toBe("刚刚");
});

/** Display formatters pinned to the management UI language. */
const dateTime = new Intl.DateTimeFormat("zh-CN", {
  dateStyle: "medium",
  timeStyle: "medium",
});
const time = new Intl.DateTimeFormat("zh-CN", { timeStyle: "medium" });
const number = new Intl.NumberFormat("zh-CN");
const relative = new Intl.RelativeTimeFormat("zh-CN", { numeric: "auto" });

/** Format a database or API timestamp for display. */
export function formatDateTime(value: number | string | Date): string {
  return dateTime.format(typeof value === "string" ? new Date(value) : value);
}

/** Format a time-of-day value for display. */
export function formatTime(value: number | string | Date): string {
  return time.format(typeof value === "string" ? new Date(value) : value);
}

/** Format a count or measurement with the UI locale. */
export function formatNumber(
  value: number,
  options?: Intl.NumberFormatOptions,
): string {
  return options
    ? new Intl.NumberFormat("zh-CN", options).format(value)
    : number.format(value);
}

/** Format a past timestamp as a compact relative time with an exact fallback. */
export function formatRelativeTime(
  value: number | string | Date,
  now = Date.now(),
): string {
  const timestamp = (
    typeof value === "string"
      ? new Date(value)
      : value instanceof Date
        ? value
        : new Date(value)
  ).getTime();
  const seconds = Math.round((timestamp - now) / 1000);
  const distance = Math.abs(seconds);
  if (distance < 60) return "刚刚";
  if (distance < 3600)
    return relative.format(Math.round(seconds / 60), "minute");
  if (distance < 86400)
    return relative.format(Math.round(seconds / 3600), "hour");
  if (distance < 7 * 86400)
    return relative.format(Math.round(seconds / 86400), "day");
  return formatDateTime(value);
}

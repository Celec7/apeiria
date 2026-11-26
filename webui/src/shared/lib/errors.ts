/** Return a user-visible message without exposing a non-Error value. */
export function messageOf(failure: unknown, fallback: string): string {
  return failure instanceof Error && failure.message
    ? failure.message
    : fallback;
}

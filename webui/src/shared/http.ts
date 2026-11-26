/** A failed response, with safe server detail and no automatic write retries. */
export class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
    readonly detail?: unknown,
  ) {
    super(message);
  }
}

/** Shared message for a draft whose expected revision is no longer current. */
export const REVISION_CONFLICT_MESSAGE =
  "配置已被其他操作修改。重新读取前，当前草稿不会再次提交。";

/** Identify a revision conflict without treating it as an unconfirmed effect. */
export function isRevisionConflict(failure: unknown): failure is HttpError {
  return failure instanceof HttpError && failure.status === 409;
}

/** Identify a write whose outcome is unknown, not a rejected validation. */
export function isUnconfirmedWrite(failure: unknown): boolean {
  return (
    !(failure instanceof HttpError) ||
    failure.status === 0 ||
    failure.status >= 500
  );
}

/** Read one same-origin response; cancellation belongs to the calling page. */
export async function request<T>(
  path: string,
  options: RequestInit = {},
): Promise<T> {
  let response: Response;
  const headers = new Headers(options.headers);
  if (typeof options.body === "string" && !headers.has("Content-Type"))
    headers.set("Content-Type", "application/json");
  try {
    response = await fetch(`/api${path}`, {
      credentials: "same-origin",
      cache: "no-store",
      ...options,
      headers,
    });
  } catch (error) {
    if (options.signal?.aborted) throw error;
    throw new HttpError(0, "无法连接应用，请检查连接后重试");
  }
  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    throw new HttpError(
      response.status,
      typeof detail === "string"
        ? detail
        : typeof detail?.message === "string"
          ? detail.message
          : `请求未完成（${response.status}）`,
      detail,
    );
  }
  return response.status === 204 ? (undefined as T) : response.json();
}

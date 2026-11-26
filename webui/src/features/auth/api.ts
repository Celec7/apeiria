import type { Application } from "@/shared/application";

/** Create the HTTP boundary for administrator credential changes. */
export function createAuthApi(application: Pick<Application, "request">) {
  return {
    /** Change the current password without changing session handling policy. */
    changePassword(
      currentPassword: string,
      newPassword: string,
      signal?: AbortSignal,
    ): Promise<void> {
      return application.request("/auth/password", {
        method: "POST",
        body: JSON.stringify({
          old_password: currentPassword,
          new_password: newPassword,
        }),
        signal,
      });
    },
  };
}

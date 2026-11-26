import type { Application } from "@/shared/application";

/** Describe editable persona text. */
export interface PersonaDraft {
  title: string;
  body: string;
}

/** Describe a saved persona and its optimistic-concurrency revision. */
export interface Persona extends PersonaDraft {
  id: string;
  revision: number;
}

/** Describe one page of saved personas. */
export interface PersonaPage {
  items: Persona[];
  next_after: string | null;
}

/** Describe the persona currently selected as the global default. */
export interface PersonaSelection {
  persona: Persona;
  revision: number;
}

/** Create the HTTP boundary for Agent personas. */
export function createAgentPersonasApi(
  application: Pick<Application, "request">,
) {
  return {
    /** Read one page of personas, optionally continuing from a cursor. */
    readDirectory(after?: string, signal?: AbortSignal): Promise<PersonaPage> {
      const query = new URLSearchParams({ limit: "50" });
      if (after) query.set("after", after);
      return application.request<PersonaPage>(
        `/agent/personas?${query}`,
        { signal },
      );
    },

    /** Read the global default persona and its revision. */
    readDefault(signal?: AbortSignal): Promise<PersonaSelection> {
      return application.request<PersonaSelection>(
        "/agent/personas/default",
        { signal },
      );
    },

    /** Read one persona by its stable identifier. */
    read(id: string, signal?: AbortSignal): Promise<Persona> {
      return application.request<Persona>(
        `/agent/personas/${encodeURIComponent(id)}`,
        { signal },
      );
    },

    /** Read the saved result associated with a safe create retry. */
    readByOperation(
      operationId: string,
      signal?: AbortSignal,
    ): Promise<Persona> {
      return application.request<Persona>(
        `/agent/personas/by-operation/${encodeURIComponent(operationId)}`,
        { signal },
      );
    },

    /** Create a persona using the caller's persistent idempotency key. */
    create(
      draft: PersonaDraft,
      operationId: string,
      signal?: AbortSignal,
    ): Promise<Persona> {
      return application.request<Persona>("/agent/personas", {
        method: "POST",
        headers: { "Idempotency-Key": operationId },
        body: JSON.stringify(draft),
        signal,
      });
    },

    /** Update a persona only if its saved revision still matches. */
    update(
      id: string,
      draft: PersonaDraft,
      revision: number,
      signal?: AbortSignal,
    ): Promise<Persona> {
      return application.request<Persona>(
        `/agent/personas/${encodeURIComponent(id)}`,
        {
          method: "PUT",
          headers: { "If-Match": String(revision) },
          body: JSON.stringify(draft),
          signal,
        },
      );
    },

    /** Set the global default against the revision previously read. */
    setDefault(
      personaId: string,
      revision: number,
      signal?: AbortSignal,
    ): Promise<PersonaSelection> {
      return application.request<PersonaSelection>(
        "/agent/personas/default",
        {
          method: "PUT",
          body: JSON.stringify({
            persona_id: personaId,
            expected_revision: revision,
          }),
          signal,
        },
      );
    },
  };
}

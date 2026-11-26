import type { ModelChoice, ModelRef } from "@/features/agent/types";

/** Return a configured display label for a model reference. */
export function agentModelLabel(
  model: ModelRef,
  choices: ModelChoice[],
): string {
  return (
    choices.find(
      (choice) =>
        choice.value === JSON.stringify([model.supplier, model.model]),
    )?.label ?? `${model.supplier} · ${model.model}`
  );
}

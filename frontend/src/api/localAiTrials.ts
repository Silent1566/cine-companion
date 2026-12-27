import { api } from "./client";

export const trialSlots = ["chat", "memory"] as const;
export type TrialSlot = typeof trialSlots[number];
export type Rollbacks = Partial<Record<TrialSlot, string>>;
export type TrialResult = { model_id: string; slot: TrialSlot; duration_ms: number } & (
  | { ok: true; trial_id: string }
  | { ok: false; reason: string }
);

// Separate endpoints: an older backend must never mistake a probe for activation.
export const localAiTrials = {
  trial: (model_id: string, slot: TrialSlot) =>
    api.post<TrialResult>("/api/v1/local-ai/trial", { model_id, slot }),
  confirm: (model_id: string, slot: TrialSlot, trial_id: string) =>
    api.post<{ activated: boolean }>("/api/v1/local-ai/confirm", { model_id, slot, trial_id }),
  rollback: (slot: TrialSlot, rollback_id: string) =>
    api.post<{ restored: boolean }>("/api/v1/local-ai/rollback", { slot, rollback_id }),
};

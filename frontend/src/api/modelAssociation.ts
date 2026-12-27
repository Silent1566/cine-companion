import type { ProviderConfig } from "./client";
import { normalizeModelBaseUrlSafe } from "./configHelpers";

export const linkSlots = ["vision", "memory", "embedding", "tts", "stt"] as const;
export type LinkSlot = typeof linkSlots[number];
export type CapabilityCatalog = Record<string, string[]>;
export interface ModelTarget { provider: string; base_url: string; model: string }
export interface ModelAssociation { slots: LinkSlot[]; vision_consent?: ModelTarget }

// Project just the target. A chat draft or save payload can also contain an API key.
export function modelTarget({ provider, base_url, model }: ModelTarget): ModelTarget {
  return { provider: provider.trim() || "openai", base_url: normalizeModelBaseUrlSafe(base_url), model: model.trim() };
}

function sameTarget(a: ModelTarget, b: ModelTarget): boolean {
  return a.provider === b.provider && a.model === b.model && a.base_url === b.base_url;
}

export function isLoopbackGateway(baseUrl: string): boolean {
  const normalized = normalizeModelBaseUrlSafe(baseUrl);
  if (!normalized) return false;
  const host = new URL(normalized).hostname;
  return host === "localhost" || host === "[::1]" || /^127(?:[.]\d{1,3}){3}$/.test(host);
}

export function associationFor(chat?: ProviderConfig): ModelAssociation {
  // Before associations existed, memory alone inherited an existing chat model.
  return chat?.association ?? { slots: chat ? ["memory"] : [] };
}

export function changeTarget(value: ModelAssociation, before: ModelTarget, after: ModelTarget): ModelAssociation {
  return sameTarget(modelTarget(before), modelTarget(after)) ? value : { slots: [] };
}

export function toggleSlot(value: ModelAssociation, slot: LinkSlot): ModelAssociation {
  if (!value.slots.includes(slot)) return { ...value, slots: [...value.slots, slot] };
  const slots = value.slots.filter(item => item !== slot);
  return slot === "vision" ? { slots } : { ...value, slots };
}

export function setVisionConsent<T extends ModelTarget>(value: ModelAssociation, target: T, allow: boolean): ModelAssociation {
  const current = modelTarget(target);
  if (!allow || !value.slots.includes("vision") || !current.base_url || !current.model || isLoopbackGateway(current.base_url)) {
    return { slots: value.slots };
  }
  return { slots: value.slots, vision_consent: current };
}

export function canSaveAssociation(value: ModelAssociation, target: ModelTarget): boolean {
  const current = modelTarget(target);
  if (value.slots.length && (!current.base_url || !current.model)) return false;
  if (current.provider !== "openai" && value.slots.some(s => s === "tts" || s === "stt")) return false;
  if (value.slots.includes("vision") && !isLoopbackGateway(current.base_url)) {
    return !!value.vision_consent && sameTarget(current, value.vision_consent);
  }
  return !value.vision_consent;
}

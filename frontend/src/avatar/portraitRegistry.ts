import type { AvatarAsset } from "../api/client";

export type BuiltinPortraitId = "ying" | "che" | "chestnut";

export interface BuiltinPortraitMeta {
  portrait: BuiltinPortraitId;
  assetId: string;
  defaultPersonaId: string;
  defaultName: string;
  roleTag: string;
  stageTitle: string;
  subtitle: string;
  accent: string;
  ariaLabel: string;
}

export const BUILTIN_PORTRAIT_ORDER: readonly BuiltinPortraitMeta[] = [
  {
    portrait: "ying",
    assetId: "builtin-default-3d",
    defaultPersonaId: "persona-default",
    defaultName: "小影",
    roleTag: "女主",
    stageTitle: "小影 · 原创半身立绘",
    subtitle: "暖栗长发 · 影院星饰",
    accent: "#d5ad70",
    ariaLabel: "小影日系动画半身立绘",
  },
  {
    portrait: "che",
    assetId: "builtin-male",
    defaultPersonaId: "persona-male",
    defaultName: "阿澈",
    roleTag: "男主",
    stageTitle: "阿澈 · 原创半身立绘",
    subtitle: "冷调短发 · 沉稳搭档",
    accent: "#88a7c7",
    ariaLabel: "阿澈日系动画半身立绘",
  },
  {
    portrait: "chestnut",
    assetId: "builtin-pet",
    defaultPersonaId: "persona-pet",
    defaultName: "栗子",
    roleTag: "萌宠",
    stageTitle: "栗子 · 原创萌宠立绘",
    subtitle: "橘白小猫 · 温暖陪伴",
    accent: "#e39a58",
    ariaLabel: "栗子橘白猫原创立绘",
  },
] as const;

const BY_ASSET_ID: Record<string, BuiltinPortraitMeta> = Object.fromEntries(
  BUILTIN_PORTRAIT_ORDER.map(item => [item.assetId, item]),
);

export function resolveBuiltinPortrait(assetId?: string | null): BuiltinPortraitId {
  if (!assetId) return "ying";
  return BY_ASSET_ID[assetId]?.portrait ?? "ying";
}

export function getBuiltinMetaByAssetId(assetId?: string | null): BuiltinPortraitMeta {
  if (!assetId) return BUILTIN_PORTRAIT_ORDER[0];
  return BY_ASSET_ID[assetId] ?? BUILTIN_PORTRAIT_ORDER[0];
}

export function isBuiltinProceduralAsset(asset?: AvatarAsset | null): boolean {
  if (!asset) return true;
  return asset.format === "builtin_procedural";
}

export function getStageAssetTitle(asset?: AvatarAsset | null, fallbackAssetId?: string | null): string {
  if (asset && !isBuiltinProceduralAsset(asset)) {
    return asset.name;
  }
  const effectiveId = asset?.id ?? fallbackAssetId;
  const meta = getBuiltinMetaByAssetId(effectiveId);
  const rawName = asset?.name?.trim() ?? "";
  if (!rawName || /3d/i.test(rawName) || rawName === "内置 3D 形象" || rawName === `${meta.defaultName}·程序化形象`) {
    return meta.stageTitle;
  }
  return rawName.replace(/\s*3d\s*/gi, "").trim() || meta.stageTitle;
}

export function formatAssetOptionLabel(asset: AvatarAsset): string {
  if (asset.format === "builtin_procedural") {
    const meta = BY_ASSET_ID[asset.id];
    if (meta) return `${meta.defaultName}（内置 · ${meta.roleTag}）`;
    const clean = asset.name.replace(/\s*3d\s*/gi, "").trim();
    return `${clean || "内置立绘"}（内置）`;
  }
  if (asset.format === "vrm") return `${asset.name}（VRM 3D）`;
  if (asset.format === "live2d") return `${asset.name}（Live2D）`;
  return asset.name;
}

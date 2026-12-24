import { useEffect, useId, useMemo, useState, type CSSProperties } from "react";
import type { AvatarCommand } from "../api/client";
import { portraitPose } from "./ProceduralCompanion";
import { getBuiltinMetaByAssetId, resolveBuiltinPortrait } from "./portraitRegistry";
import { ChePortrait } from "./portraits/ChePortrait";
import { ChestnutPortrait } from "./portraits/ChestnutPortrait";
import { YingPortrait } from "./portraits/YingPortrait";

const RESTING_COMMAND: AvatarCommand = {
  emotion: "neutral",
  intensity: 0.45,
  gesture: "none",
  look_at: "user",
  speaking: false,
};

export interface BuiltinPortraitStageProps {
  assetId?: string | null;
  command?: AvatarCommand;
  mouthOpen?: number;
  mode?: "stage" | "thumb";
  className?: string;
}

function sanitizeId(raw: string): string {
  return raw.replace(/[^a-zA-Z0-9_-]/g, "");
}

export function BuiltinPortraitStage({
  assetId,
  command = RESTING_COMMAND,
  mouthOpen = 0,
  mode = "stage",
  className,
}: BuiltinPortraitStageProps) {
  const reactId = useId();
  const uid = useMemo(() => `cp-${sanitizeId(reactId)}`, [reactId]);
  const portrait = resolveBuiltinPortrait(assetId);
  const meta = getBuiltinMetaByAssetId(assetId);
  const compact = mode === "thumb";
  const [blink, setBlink] = useState(0);
  const [reducedMotion, setReducedMotion] = useState(false);

  useEffect(() => {
    if (typeof window === "undefined" || typeof window.matchMedia !== "function") return;
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const sync = () => setReducedMotion(media.matches);
    sync();
    if (typeof media.addEventListener === "function") {
      media.addEventListener("change", sync);
      return () => media.removeEventListener("change", sync);
    }
    media.addListener(sync);
    return () => media.removeListener(sync);
  }, []);

  useEffect(() => {
    if (compact || reducedMotion || typeof window === "undefined") {
      setBlink(0);
      return;
    }
    let cancelled = false;
    let waitTimer = 0;
    let openTimer = 0;
    const schedule = () => {
      const delay = 3100 + Math.floor(Math.random() * 2300);
      waitTimer = window.setTimeout(() => {
        if (cancelled) return;
        setBlink(1);
        openTimer = window.setTimeout(() => {
          if (cancelled) return;
          setBlink(0);
          schedule();
        }, 150);
      }, delay);
    };
    schedule();
    return () => {
      cancelled = true;
      window.clearTimeout(waitTimer);
      window.clearTimeout(openTimer);
    };
  }, [compact, reducedMotion, portrait]);

  const pose = useMemo(
    () => portraitPose(command, mouthOpen, { blink: compact ? 0 : blink, reducedMotion }),
    [command, mouthOpen, blink, compact, reducedMotion],
  );

  const rootClass = [
    "builtin-portrait-layer",
    compact ? "is-thumb" : "is-stage",
    `is-${portrait}`,
    command.speaking ? "is-speaking" : "",
    reducedMotion ? "is-reduced-motion" : "",
    className ?? "",
  ].filter(Boolean).join(" ");

  return (
    <div
      className={rootClass}
      data-portrait={portrait}
      data-emotion={command.emotion}
      data-gesture={command.gesture}
      data-speaking={String(Boolean(command.speaking))}
      style={pose as unknown as CSSProperties}
      role={compact ? undefined : "img"}
      aria-label={compact ? undefined : meta.ariaLabel}
      aria-hidden={compact ? true : undefined}
    >
      {portrait === "che" ? (
        <ChePortrait uid={uid} command={command} pose={pose} compact={compact} />
      ) : portrait === "chestnut" ? (
        <ChestnutPortrait uid={uid} command={command} pose={pose} compact={compact} />
      ) : (
        <YingPortrait uid={uid} command={command} pose={pose} compact={compact} />
      )}
    </div>
  );
}

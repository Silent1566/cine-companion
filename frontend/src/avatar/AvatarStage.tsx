import { useEffect, useRef, useState } from "react";
import { AudioLines, Sparkles } from "lucide-react";
import { buildAvatarFileUrl, type AvatarAsset, type AvatarCommand } from "../api/client";
import { BuiltinPortraitStage } from "./BuiltinPortraitStage";
import { Live2DRenderer } from "./Live2DRenderer";
import { getStageAssetTitle, isBuiltinProceduralAsset } from "./portraitRegistry";
import { VrmRenderer } from "./VrmRenderer";
import "./companionStage.css";

interface Renderer { setCommand(command: AvatarCommand): void; setMouthOpen(value: number): void; dispose(): void }

interface AvatarStageProps {
  asset?: AvatarAsset | null;
  fallbackAssetId?: string | null;
  baseUrl: string;
  token: string;
  command: AvatarCommand;
  mouthOpen: number;
  onError?: (message: string) => void;
}

const emotionLabel: Record<AvatarCommand["emotion"], string> = {
  neutral: "平静",
  happy: "开心",
  amused: "忍俊不禁",
  surprised: "惊讶",
  thinking: "思考",
  touched: "感动",
  annoyed: "小小不满",
  sleepy: "困倦",
};

export function AvatarStage({ asset, fallbackAssetId, baseUrl, token, command, mouthOpen, onError }: AvatarStageProps) {
  const hostRef = useRef<HTMLDivElement>(null);
  const rendererRef = useRef<Renderer | null>(null);
  const [rendererIssue, setRendererIssue] = useState<string | null>(null);
  const [externalFallback, setExternalFallback] = useState(false);

  const isExternal = Boolean(asset && !isBuiltinProceduralAsset(asset));
  const useBuiltinPortrait = !isExternal || externalFallback;
  const builtinAssetId = asset?.format === "builtin_procedural" ? asset.id : fallbackAssetId ?? null;

  useEffect(() => {
    setExternalFallback(false);
    setRendererIssue(null);
    const host = hostRef.current;
    if (!host) return;
    host.replaceChildren();
    if (!isExternal || !asset) {
      rendererRef.current = null;
      return;
    }

    let current: Renderer | null = null;
    let alive = true;
    const triggerFallback = (message?: string): void => {
      if (!alive) return;
      current?.dispose();
      current = null;
      rendererRef.current = null;
      host.replaceChildren();
      setExternalFallback(true);
      if (message) {
        setRendererIssue(message);
        onError?.(message);
      }
    };
    const handleError = (error: Error): void => {
      setRendererIssue(error.message);
      onError?.(error.message);
    };

    try {
      if (asset.format === "vrm") {
        current = new VrmRenderer({
          container: host,
          fileUrl: buildAvatarFileUrl(baseUrl, asset.id, asset.entry_path.split("/").slice(1).join("/"), token),
          token,
          onError: error => triggerFallback(error.message),
        });
      } else if (asset.format === "live2d") {
        current = new Live2DRenderer({
          container: host,
          assetId: asset.id,
          entryPath: asset.entry_path,
          baseUrl,
          token,
          expressionMap: asset.expression_map,
          onError: handleError,
        });
      }
      rendererRef.current = current;
      current?.setCommand(command);
      current?.setMouthOpen(mouthOpen);
    } catch (error) {
      triggerFallback(error instanceof Error ? error.message : "形象无法启动，已切换内置立绘");
    }

    return () => {
      alive = false;
      current?.dispose();
      if (rendererRef.current === current) rendererRef.current = null;
    };
  }, [isExternal, asset?.id, asset?.format, asset?.entry_path, baseUrl, token]);

  useEffect(() => {
    rendererRef.current?.setCommand(command);
  }, [command]);

  useEffect(() => {
    rendererRef.current?.setMouthOpen(mouthOpen);
  }, [mouthOpen]);

  const stageTitle = getStageAssetTitle(asset, fallbackAssetId);

  return (
    <section className="avatar-stage portrait-stage-shell" aria-label="虚拟影伴舞台">
      <div className="stage-topline">
        <span className="stage-asset-title"><Sparkles size={15} />{stageTitle}</span>
        <span className={command.speaking ? "voice-state speaking" : "voice-state"}>
          <AudioLines size={15} />{command.speaking ? "正在说话" : emotionLabel[command.emotion]}
        </span>
      </div>
      <div className={`avatar-canvas-wrap portrait-canvas-wrap${useBuiltinPortrait ? " has-builtin-portrait" : ""}`}>
        <div className="stage-cinema-backdrop" aria-hidden="true" />
        {useBuiltinPortrait && (
          <BuiltinPortraitStage assetId={builtinAssetId} command={command} mouthOpen={mouthOpen} mode="stage" />
        )}
        <div ref={hostRef} className={useBuiltinPortrait ? "avatar-canvas-host is-hidden-host" : "avatar-canvas-host"} />
        <div className="stage-surface-mark">影伴 · CINEMA COMPANION</div>
      </div>
      <div className="mouth-visualizer" aria-label={`口型振幅 ${Math.round(mouthOpen * 100)}%`}>
        <span>口型</span>
        <div className="mouth-track"><i style={{ width: `${Math.round(mouthOpen * 100)}%` }} /></div>
        <span className="tabular">{Math.round(mouthOpen * 100)}%</span>
      </div>
      {rendererIssue && <p className="stage-note" role="status">{rendererIssue} · 已保留舞台控制</p>}
    </section>
  );
}

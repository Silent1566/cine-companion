import { useEffect, useRef, useState } from "react";
import { AudioLines, Sparkles } from "lucide-react";
import { buildAvatarFileUrl, type AvatarAsset, type AvatarCommand } from "../api/client";
import { ProceduralCompanion } from "./ProceduralCompanion";
import { VrmRenderer } from "./VrmRenderer";
import { Live2DRenderer } from "./Live2DRenderer";

interface Renderer { setCommand(command: AvatarCommand): void; setMouthOpen(value: number): void; dispose(): void }
interface AvatarStageProps { asset?: AvatarAsset | null; baseUrl: string; token: string; command: AvatarCommand; mouthOpen: number; onError?: (message: string) => void }

export function AvatarStage({ asset, baseUrl, token, command, mouthOpen, onError }: AvatarStageProps) {
  const hostRef = useRef<HTMLDivElement>(null); const rendererRef = useRef<Renderer | null>(null);
  const [rendererIssue, setRendererIssue] = useState<string | null>(null);
  useEffect(() => {
    const host = hostRef.current; if (!host) return; let current: Renderer | null = null; let alive = true;
    setRendererIssue(null); host.replaceChildren();
    const startFallback = (message?: string): void => {
      if (!alive) return; current?.dispose(); host.replaceChildren(); current = new ProceduralCompanion(host); current.setCommand(command); current.setMouthOpen(mouthOpen); rendererRef.current = current;
      if (message) { setRendererIssue(message); onError?.(message); }
    };
    const handleError = (error: Error): void => { setRendererIssue(error.message); onError?.(error.message); };
    try {
      if (asset?.format === "vrm") current = new VrmRenderer({ container: host, fileUrl: buildAvatarFileUrl(baseUrl, asset.id, asset.entry_path.split("/").slice(1).join("/"), token), token, onError: error => startFallback(error.message) });
      else if (asset?.format === "live2d") current = new Live2DRenderer({ container: host, assetId: asset.id, entryPath: asset.entry_path, baseUrl, token, expressionMap: asset.expression_map, onError: handleError });
      else current = new ProceduralCompanion(host);
      rendererRef.current = current; current.setCommand(command); current.setMouthOpen(mouthOpen);
    } catch (error) { startFallback(error instanceof Error ? error.message : "形象无法启动，已切换内置舞台"); }
    return () => { alive = false; current?.dispose(); if (rendererRef.current === current) rendererRef.current = null; };
  }, [asset?.id, asset?.format, asset?.entry_path, baseUrl, token]);
  useEffect(() => { rendererRef.current?.setCommand(command); }, [command]);
  useEffect(() => { rendererRef.current?.setMouthOpen(mouthOpen); }, [mouthOpen]);
  const emotionLabel: Record<AvatarCommand["emotion"], string> = { neutral: "平静", happy: "开心", amused: "忍俊不禁", surprised: "惊讶", thinking: "思考", touched: "感动", annoyed: "小小不满", sleepy: "困倦" };
  return <section className="avatar-stage" aria-label="虚拟影伴舞台">
    <div className="stage-topline"><span><Sparkles size={15} />{asset?.name ?? "星幕 · 程序化影伴"}</span><span className={command.speaking ? "voice-state speaking" : "voice-state"}><AudioLines size={15} />{command.speaking ? "正在说话" : emotionLabel[command.emotion]}</span></div>
    <div className="avatar-canvas-wrap"><div ref={hostRef} className="avatar-canvas-host" /><div className="stage-surface-mark">影伴 · CINEMA COMPANION</div></div>
    <div className="mouth-visualizer" aria-label={`口型振幅 ${Math.round(mouthOpen * 100)}%`}><span>口型</span><div className="mouth-track"><i style={{ width: `${Math.round(mouthOpen * 100)}%` }} /></div><span className="tabular">{Math.round(mouthOpen * 100)}%</span></div>
    {rendererIssue && <p className="stage-note" role="status">{rendererIssue} · 已保留舞台控制</p>}
  </section>;
}

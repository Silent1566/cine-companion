import { CircleHelp, Copy, ExternalLink, RefreshCw, Server, ShieldCheck } from "lucide-react";
import { useEffect, useRef, useState } from "react";

interface WebHTVTestResult { authRequired: boolean; personaNames: string[] }
interface Props {
  serviceBaseUrl: string;
  serviceConnected: boolean;
  authRequired?: boolean;
  onTestConnection?: () => Promise<WebHTVTestResult>;
}

export function webHtvLoopbackUrl(serviceBaseUrl: string, currentOrigin = typeof window === "undefined" ? "" : window.location.origin): string | null {
  const candidate = serviceBaseUrl.trim() || currentOrigin.trim();
  if (!candidate) return null;
  try {
    const url = new URL(candidate);
    const isNumericLoopback = url.hostname === "127.0.0.1";
    if (url.protocol !== "http:" || !isNumericLoopback || url.username || url.password || url.pathname !== "/" || url.search || url.hash) return null;
    return url.origin;
  } catch { return null; }
}

export function webHtvSafeError(): string {
  return "连接检查失败，请检查影伴服务状态与鉴权配置后重试。";
}

export function webHtvAddressHint(serviceBaseUrl: string, currentOrigin = typeof window === "undefined" ? "" : window.location.origin): string {
  const candidate = serviceBaseUrl.trim() || currentOrigin.trim();
  if (!candidate) return "同源页面地址暂不可读取；不会猜测或硬编码影伴端口。";
  try {
    const url = new URL(candidate);
    if (url.hostname === "localhost") return "当前使用 localhost；为让 WebHTV PC 明确连接本机，请将影伴服务地址改为 http://127.0.0.1:<端口> 后再复制。";
    if (url.username || url.password || url.pathname !== "/" || url.search || url.hash) {
      return "当前地址不是可复制的纯 origin（仅支持 http 数字环回且不含路径、查询或片段）；不会生成可能误连的地址。";
    }
    if (url.protocol !== "http:") return "当前地址不是 http 数字环回地址；不会生成可能误连的地址。";
    return "当前连接的是远端影伴服务；不提供本机环回地址，也不提示 WebHTV PC 可直接连接。";
  } catch {
    return "当前影伴服务地址格式不正确；不会生成可能误连的地址。";
  }
}

export function WebHTVIntegration({ serviceBaseUrl, serviceConnected, authRequired = false, onTestConnection }: Props) {
  const [feedback, setFeedback] = useState("");
  const [personaNames, setPersonaNames] = useState<string[]>([]);
  const [testedAuthRequired, setTestedAuthRequired] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const operationRef = useRef(0);
  const currentOrigin = typeof window === "undefined" ? "" : window.location.origin;
  const loopbackUrl = webHtvLoopbackUrl(serviceBaseUrl, currentOrigin);

  useEffect(() => {
    operationRef.current += 1;
    setFeedback("");
    setPersonaNames([]);
    setTestedAuthRequired(null);
    setBusy(false);
  }, [serviceBaseUrl, serviceConnected]);

  async function testConnection() {
    if (!serviceConnected || !onTestConnection || busy) return;
    const operation = ++operationRef.current;
    setBusy(true); setFeedback(""); setPersonaNames([]); setTestedAuthRequired(null);
    try {
      const result = await onTestConnection();
      if (operation !== operationRef.current || !serviceConnected) return;
      setTestedAuthRequired(result.authRequired); setPersonaNames(result.personaNames);
      setFeedback(`连接与鉴权检查通过，读取到 ${result.personaNames.length} 位可用角色。`);
    } catch {
      if (operation !== operationRef.current || !serviceConnected) return;
      setFeedback(webHtvSafeError());
    } finally { setBusy(false); }
  }

  async function copyLoopbackUrl() {
    if (!loopbackUrl || typeof navigator === "undefined" || !navigator.clipboard?.writeText) { setFeedback("此环境不支持安全复制，请手动复制数字环回地址。"); return; }
    try { await navigator.clipboard.writeText(loopbackUrl); setFeedback("数字环回地址已复制；未复制或显示任何令牌。"); }
    catch { setFeedback("无法访问剪贴板，请手动复制数字环回地址。"); }
  }

  const authIsRequired = testedAuthRequired ?? authRequired;
  return <details className="settings-section panel webhtv-integration" open>
    <summary className="webhtv-summary">
      <div><h2 id="webhtv-integration-heading"><Server size={18} />WebHTV PC 联动</h2><p>无需先打开影片：在此检查影伴服务、查看可用角色并取得 PC 本机环回地址。</p></div>
      <span className={`status-pill ${serviceConnected ? "ok" : "warn"}`}>{serviceConnected ? `影伴服务已连接${authIsRequired ? " · 需要影伴 Token" : " · 本机免密"}` : "尚未连接"}</span>
    </summary>
    <div className="webhtv-content">
    <p className="webhtv-service-note" role="note">此状态仅表示影伴服务连接，不表示 WebHTV PC 在线。</p>
    {!serviceConnected && <p className="webhtv-not-connected" role="status">未连接影伴服务；自检会失败，不能代表在线。请先在下方「影伴服务与鉴权」配置并验证。</p>}
    {serviceConnected && (authIsRequired
      ? <p className="webhtv-auth"><ShieldCheck size={15} />影伴服务要求 Token 鉴权。WebHTV 使用配置影伴时填写的服务令牌；影伴不会显示或复制该令牌。</p>
      : <p className="webhtv-auth"><ShieldCheck size={15} />当前影伴服务为免密；这是实际检查结果，不代表远端服务应开放免密。</p>)}
    {!loopbackUrl && <p className="webhtv-remote" role="note">{webHtvAddressHint(serviceBaseUrl, currentOrigin)}</p>}
    {loopbackUrl && <div className="webhtv-address"><label htmlFor="webhtv-loopback-url">提供给 WebHTV PC 的影伴本机数字环回地址</label><div><code id="webhtv-loopback-url">{loopbackUrl}</code><button type="button" className="button button-secondary" onClick={() => void copyLoopbackUrl()}><Copy size={14} />复制地址</button></div><small>127.0.0.1 是 WebHTV PC 所在电脑自己的回环地址；仅适用于 PC 与影伴在同一电脑。远端服务需由 PC 直接配置其可达地址。</small></div>}
    <div className="webhtv-actions"><button type="button" className="button button-secondary" onClick={() => void testConnection()} disabled={!serviceConnected || busy || !onTestConnection}><RefreshCw size={14} />{busy ? "正在检查…" : "测试连接并读取角色"}</button><span>只验证当前已配置的影伴服务，不保存、不切换服务，也不转发旧地址的 Token。</span></div>
    {feedback && <p className="webhtv-feedback" role="status">{feedback}</p>}
    {personaNames.length > 0 && <div className="webhtv-roles"><strong>可用角色</strong><ul>{personaNames.map((name, index) => <li key={`${name}-${index}`}>{name}</li>)}</ul></div>}
    <div className="webhtv-paths"><strong><ExternalLink size={15} /> WebHTV PC 操作路径</strong><p>① WebHTV 设置 → 偏好 → 影伴陪看</p><p>② 播放器右键 → AI 陪看 → 影伴陪看</p><p>在 WebHTV 中填入你确认可达的影伴服务地址；如果服务要求鉴权，再由你在 WebHTV 中单独配置影伴令牌，不要配置大模型 API Key。</p></div>
    <p className="webhtv-mcp"><CircleHelp size={15} />只读 MCP 为可选工具扩展（资料／只读），与 WebHTV 原生「影伴陪看」联动独立；不配置 MCP 也能进行原生联动。</p>
    </div>
  </details>;
}

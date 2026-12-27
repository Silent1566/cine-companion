import { useCallback, useEffect, useRef, useState } from "react";
import { AudioLines, Bot, Cpu, Download, RefreshCw, Trash2 } from "lucide-react";
import { api, type HardwareProfile, type LocalAiDiagnostics, type LocalAiStatusResponse, type LocalInstallJob, type LocalModelItem } from "../api/client";
import { localAiTrials, trialSlots, type TrialResult, type TrialSlot, type Rollbacks } from "../api/localAiTrials";
import { FilmKnowledge } from "./FilmKnowledge";
import "./LocalAiPanel.css";

const tierOrder = { ultra_light: 0, best_value: 1, balanced: 2, flagship: 3 };
const labels: Record<string, string> = {
  chat: "对话", memory: "轻任务", vision: "视觉", tools: "工具调用", thinking: "深度思考",
  tts: "语音播报", stt: "听写", offline: "离线", multi_speaker: "多音色", cpu: "CPU",
  "zh-CN": "中文", "en-US": "英文", yue: "粤语", ja: "日语", ko: "韩语", punctuation: "自动标点",
};

export function formatModelSize(sizeMb: number): string {
  if (!Number.isFinite(sizeMb) || sizeMb <= 0) return "—";
  return sizeMb < 1024 ? `${Math.round(sizeMb)} MB` : `${(sizeMb / 1024).toFixed(1)} GB`;
}

export function downloadDiagnostics(report: LocalAiDiagnostics): void {
  const date = new Date(report.generated_at).toISOString().replace(/[:]/g, "-").replace(/\.\d{3}Z$/, "Z");
  const content = JSON.stringify(report, null, 2);
  const blob = new Blob([content], { type: "application/json;charset=utf-8" });
  const anchor = document.createElement("a");
  const url = URL.createObjectURL(blob);
  anchor.href = url;
  anchor.download = `cine-companion-diagnostics-${date}.json`;
  try {
    anchor.click();
  } finally {
    // Let the browser start the download before releasing the object URL.
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
}

export function selectRecommendedModel(models: readonly LocalModelItem[]): LocalModelItem | undefined {
  const llms = models.filter(model => model.kind === "llm");
  return llms.find(model => model.recommended_for_device) ?? llms.find(model => model.recommended_default);
}

function pending(job: LocalInstallJob) {
  return job.status === "queued" || job.status === "downloading" || job.status === "extracting";
}

export function getJobForModel(jobs: readonly LocalInstallJob[], modelId: string): LocalInstallJob | undefined {
  const matches = jobs.filter(job => job.model_id === modelId);
  return matches.find(pending) ?? matches[0];
}

export function watchInstallJobs(
  jobs: readonly LocalInstallJob[], onProgress: (job: LocalInstallJob) => void,
  refresh: () => void, onError: (error: unknown) => void,
) {
  let stopped = false;
  const timers = jobs.filter(pending).map(({ job_id }) => {
    let checking = false;
    const timer = setInterval(async () => {
      if (checking) return;
      checking = true;
      try {
        const job = await api.getLocalInstallJob(job_id);
        if (stopped) return;
        onProgress(job);
        if (!pending(job)) {
          clearInterval(timer);
          refresh();
        }
      } catch (issue) {
        if (!stopped) onError(issue);
      } finally {
        checking = false;
      }
    }, 1200);
    return timer;
  });
  return () => {
    stopped = true;
    timers.forEach(timer => clearInterval(timer));
  };
}

function HardwareStrip({ hardware: hw }: { hardware: HardwareProfile }) {
  return <div className="local-ai-probe">
    <dl>
      <div><dt>CPU</dt><dd>{hw.cpu || "未识别"}</dd></div>
      <div><dt>内存 RAM</dt><dd>{hw.ram_gb > 0 ? `${hw.ram_gb} GB` : "未识别"}</dd></div>
      <div><dt>GPU / 显存 VRAM</dt><dd>{hw.gpu_name || "未检测到独显"}{hw.vram_gb > 0 && ` · ${hw.vram_gb} GB`}</dd></div>
    </dl>
    <div className="local-ai-tags">
      <span className={`status-pill ${hw.ollama_running ? "ok" : "warn"}`}>Ollama {hw.ollama_running ? "在线" : "离线"}</span>
      <span className={`status-pill ${hw.lmstudio_running ? "ok" : ""}`}>LM Studio {hw.lmstudio_running ? "在线" : "离线"}</span>
      <span className={`status-pill ${hw.sherpa_onnx_available ? "ok" : "warn"}`}>sherpa-onnx 离线语音{hw.sherpa_onnx_available ? "可用" : "不可用"}</span>
    </div>
    {!hw.ollama_running && <p className="local-ai-hint">
      请在影伴后端主机上操作。
      {hw.ollama_installed ? "启动 Ollama 后重新检测硬件。如需重新安装，" : "安装并启动 Ollama 后重新检测硬件。安装时，"}
      可在终端运行 <code>winget install Ollama.Ollama</code> 或从 <a href="https://ollama.com/download" target="_blank" rel="noreferrer">官网下载 Ollama</a>。
    </p>}
  </div>;
}

function InstallProgress({ job, name }: { job: LocalInstallJob; name: string }) {
  const percent = Math.max(0, Math.min(100, Math.round(job.progress)));
  const phase = job.status === "queued" ? "排队中" : job.status === "extracting" ? "解压中" : "下载中";
  return <div className="local-ai-progress">
    <div><span>{job.message || phase}</span><strong>{percent}%</strong></div>
    <progress aria-label={`${name} ${phase}`} max={100} value={percent} />
  </div>;
}

type ModelAction = "install" | "delete" | "tts" | "stt" | "cancel"
  | { type: "trial"; slot: TrialSlot }
  | { type: "confirm" | "rollback"; slot: TrialSlot; id: string };
const trialErrors: Record<string, string> = {
  ollama_unavailable: "无法连接 Ollama，请启动后重新检测。",
  model_not_found: "未找到该模型，请重新检测安装状态。",
  model_changed: "模型已变化，请重新检测后再试。",
  empty_response: "没有收到有效回复，请重新试跑。",
  timeout: "试跑超时，请稍后再试。",
};
interface Actions {
  trial?: TrialResult;
  rollback?: Rollbacks;
  pendingLabel?: string;
  busy?: string;
  setupModelId?: string;
  onAction: (modelId: string, action: ModelAction, voiceId?: string) => void;
}

function ModelCard({ model, job, recommended, hardware, busy, setupModelId, onAction, trial, pendingLabel }: Actions & {
  model: LocalModelItem; job?: LocalInstallJob; recommended: boolean; hardware: HardwareProfile;
}) {
  const [voiceId, setVoiceId] = useState(model.default_voice || model.voices?.[0]?.id);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const llm = model.kind === "llm";
  const bestValue = llm && model.recommended_default;
  const downloading = job && pending(job);
  const engineOnline = model.engine === "ollama" ? hardware.ollama_running : hardware.sherpa_onnx_available;
  const needsOllama = model.engine === "ollama" && !engineOnline && !model.installed;
  const showSetup = needsOllama && model.id === setupModelId && !downloading;
  const failed = job?.status === "failed" ? job.error || job.message || "下载失败，请重试。" : model.error;
  const disabled = Boolean(busy) || !engineOnline;
  const primary = recommended ? "button button-primary" : "button button-secondary";
  const result = llm && model.installed && model.id === trial?.model_id ? trial : undefined;

  function controls() {
    if (busy === model.id) return <span role="status">{pendingLabel ?? (needsOllama ? "正在检测 Ollama…" : "处理中…")}</span>;
    if (!model.installed) return <button type="button" className={primary} disabled={Boolean(busy)} onClick={() => onAction(model.id, "install")}>
      <Download size={14} aria-hidden />{needsOllama ? (showSetup ? "检测并继续下载" : "检测并下载") : llm ? "一键下载安装" : "一键下载"}
    </button>;
    if (result?.ok && result.trial_id) return <>
      <button type="button" className="button button-primary" disabled={disabled || model.active_slots.includes(result.slot)}
        onClick={() => onAction(model.id, { type: "confirm", slot: result.slot, id: result.trial_id })}>
        确认切换为{labels[result.slot]}模型
      </button>
      <button type="button" className="text-button" disabled={Boolean(busy)} onClick={() => onAction(model.id, "cancel")}>取消</button>
    </>;
    if (confirmDelete) return <>
      <span>删除本地模型文件？</span>
      <button type="button" className="text-button local-ai-delete" disabled={Boolean(busy)} onClick={() => { setConfirmDelete(false); onAction(model.id, "delete"); }}>确认删除</button>
      <button type="button" className="text-button" onClick={() => setConfirmDelete(false)}>取消</button>
    </>;
    return <>
      {llm && trialSlots.map(slot => <button key={slot} type="button" className={slot === "chat" ? primary : "button button-secondary"}
        disabled={disabled || model.active_slots.includes(slot)} onClick={() => onAction(model.id, { type: "trial", slot })}>
        试跑{labels[slot]}模型
      </button>)}
      {model.kind === "tts" && <button type="button" className={primary} disabled={disabled} onClick={() => onAction(model.id, "tts", voiceId)}>设为本地语音</button>}
      {model.kind === "stt" && <button type="button" className={primary} disabled={disabled || model.active_slots.includes("stt")} onClick={() => onAction(model.id, "stt")}>设为本地听写</button>}
      <button type="button" className="text-button local-ai-delete" aria-label={`删除 ${model.name}`} disabled={Boolean(busy)} onClick={() => setConfirmDelete(true)}><Trash2 size={13} aria-hidden />删除</button>
    </>;
  }

  return <article className={`local-ai-model${recommended || bestValue ? " recommended" : ""}`} aria-label={model.name}>
    <div className="local-ai-meta">
      <span>{!llm && (model.kind === "tts" ? "TTS · 播报 · " : "STT · 听写 · ")}{model.tier_label}</span>
      <span>{formatModelSize(model.size_mb)}</span>
    </div>
    <div className="local-ai-title">
      <h4>{model.name}</h4>
      {bestValue && <span className="local-ai-pick">性价比推荐</span>}
      {llm && model.recommended_for_device && !bestValue && <span className="local-ai-pick">本机推荐</span>}
    </div>
    <div className="local-ai-tags">
      {model.active_slots.length > 0 && <span className="status-pill ok">使用中 · {model.active_slots.map(slot => labels[slot] ?? slot).join("、")}</span>}
      {model.installed && !model.active_slots.length && <span className="status-pill ok">已安装</span>}
      {model.capabilities.map(cap => <span className="role-tag neutral" key={cap}>{labels[cap] ?? cap}</span>)}
    </div>
    {model.hardware_note && <p>{model.hardware_note}</p>}
    {!!model.voices?.length && <label className="local-ai-voice">音色
      <select aria-label={`${model.name} 音色`} value={voiceId} disabled={Boolean(busy)} onChange={event => setVoiceId(event.target.value)}>
        {model.voices.map(voice => <option key={voice.id} value={voice.id}>{voice.label}</option>)}
      </select>
    </label>}
    {result && !downloading && (result.ok
      ? <p role="status">限时无历史试跑通过，用时 {result.duration_ms} 毫秒。请在 3 分钟内确认。</p>
      : <p className="local-ai-error" role="alert">未切换。{trialErrors[result.reason] ?? "试跑失败，请检查 Ollama 后重试。"}</p>)}
    {!downloading && failed && <p className="local-ai-error" role="alert">{failed}</p>}
    {showSetup && <p className="local-ai-hint" role="status">
      {hardware.ollama_installed ? "Ollama 已安装但未启动。请在影伴后端主机上打开 Ollama 应用，或在终端运行 ollama serve。如需重装，"
        : "Ollama 未安装。请在影伴后端主机上"}
      <a href="https://ollama.com/download" target="_blank" rel="noreferrer">从官网下载 Ollama</a>
      {hardware.ollama_installed ? "。" : "，安装并启动应用。"}启动后点击下方按钮继续下载。
    </p>}
    {downloading ? <InstallProgress job={job} name={model.name} /> : <div className="local-ai-actions">{controls()}</div>}
  </article>;
}

export function LocalAiCatalog({ status, rollback, ...actions }: Actions & { status: LocalAiStatusResponse }) {
  const { hardware, models, jobs } = status;
  const llms = models.filter(m => m.kind === "llm").sort((a, b) => tierOrder[a.tier] - tierOrder[b.tier]);
  const voices = models.filter(m => m.kind === "tts" || m.kind === "stt");
  const recommended = selectRecommendedModel(llms);
  function card(model: LocalModelItem) {
    return <ModelCard key={model.id} model={model} job={getJobForModel(jobs, model.id)} {...actions}
      recommended={model.id === recommended?.id} hardware={hardware} />;
  }
  return <>
    <HardwareStrip hardware={hardware} />
    <section className="local-ai-section">
      <h3><Bot size={16} aria-hidden />本地对话模型（分层性能档位）</h3>
      <p>试跑只发送一条固定测试消息，不读取聊天记录。确认后才切换，服务重启前可回退一次。</p>
      <p>只切换轻任务模型，可让本机整理记忆，保留当前对话模型。</p>
      {trialSlots.map(slot => {
        const id = rollback?.[slot];
        return id && <div key={slot} className="local-ai-actions">
          <span>{labels[slot]} · {status.active_routing[`${slot}_model`]}</span>
          <button type="button" className="button button-secondary" disabled={Boolean(actions.busy)}
            aria-label={`${labels[slot]}模型回退上一配置`} onClick={() => actions.onAction(slot, { type: "rollback", slot, id })}>
            {actions.busy === slot ? "回退中…" : "回退上一配置"}
          </button>
        </div>;
      })}
      <div className="local-ai-grid">{llms.length ? llms.map(card) : <p>暂无可用的对话模型。</p>}</div>
    </section>
    <section className="local-ai-section">
      <h3><AudioLines size={16} aria-hidden />离线本地语音（TTS 播报 + STT 听写）</h3>
      {!hardware.sherpa_onnx_available && <p className="local-ai-hint">可先下载模型。请在影伴服务中安装 sherpa-onnx 后重新检测，再启用本地语音。</p>}
      <div className="local-ai-grid local-ai-voices">{voices.length ? voices.map(card) : <p>暂无可用的语音模型。</p>}</div>
    </section>
  </>;
}

function describeIssue(issue: unknown) {
  return issue instanceof Error ? issue.message : "本地 AI 服务暂不可用，请重新检测硬件。";
}

export async function startModelDownload(
  modelId: string, status: LocalAiStatusResponse, acceptDetection: (result: LocalAiStatusResponse) => boolean,
) {
  const model = status.models.find(item => item.id === modelId);
  if (!model || model.installed) return;
  if (model.engine === "ollama" && !status.hardware.ollama_running) {
    const result = await api.detectLocalAi();
    if (!acceptDetection(result) || !result.hardware.ollama_running) return;
    const latest = result.models.find(item => item.id === modelId && item.engine === model.engine);
    if (!latest || latest.installed || latest.status === "downloading" || result.jobs.some(job => job.model_id === modelId && pending(job))) return;
  }
  return api.installLocalModel(modelId);
}

export function LocalAiPanel({ serviceConnected = true, onActivated }: { serviceConnected?: boolean; onActivated?: () => void }) {
  const [status, setStatus] = useState<LocalAiStatusResponse & { rollback?: Rollbacks }>();
  const [trial, setTrial] = useState<TrialResult>();
  const [pendingLabel, setPendingLabel] = useState<string>();
  // Keep progress separate from the job list so one update never restarts other timers.
  const [updates, setUpdates] = useState<Record<string, LocalInstallJob>>({});
  const [busy, setBusy] = useState<string>();
  const [setupModelId, setSetupModelId] = useState<string>();
  const inFlight = useRef(false);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [diagnosticsBusy, setDiagnosticsBusy] = useState(false);
  const session = useRef(0);
  const request = useRef(0);

  const applyStatus = useCallback((result: LocalAiStatusResponse) => {
    setStatus(result);
    setUpdates({});
    setPollError("");
    if (result.hardware.ollama_running) setSetupModelId(undefined);
  }, []);

  const refresh = useCallback(async (detect = false) => {
    const current = ++request.current;
    try {
      const result = await (detect ? api.detectLocalAi() : api.getLocalAiStatus());
      if (current === request.current) applyStatus(result);
    } catch (issue) {
      if (current === request.current) setError(describeIssue(issue));
    }
  }, [applyStatus]);

  useEffect(() => {
    setStatus(undefined);
    setTrial(undefined);
    setPendingLabel(undefined);
    inFlight.current = false;
    setSetupModelId(undefined);
    setBusy(undefined);
    setDiagnosticsBusy(false);
    setError("");
    setPollError("");
    if (serviceConnected) void refresh();
    return () => { session.current++; request.current++; };
  }, [serviceConnected, refresh]);

  const jobs = status?.jobs;
  useEffect(() => {
    if (!serviceConnected || !jobs) return;
    return watchInstallJobs(jobs, job => {
      setUpdates(current => ({ ...current, [job.job_id]: job }));
      setPollError("");
    }, () => void refresh(), issue => setPollError(`无法更新下载进度，正在重试。${describeIssue(issue)}`));
  }, [jobs, serviceConnected, refresh]);

  async function run(modelId: string, action: ModelAction | "detect", voiceId?: string) {
    if (!serviceConnected || inFlight.current) return;
    setTrial(undefined);
    if (action === "cancel") return;
    inFlight.current = true;
    const current = session.current;
    setBusy(modelId);
    setError("");
    try {
      if (action === "detect") return await refresh(true);
      if (typeof action === "object") {
        const { slot } = action;
        if (action.type === "trial") {
          setPendingLabel(`正在试跑${labels[slot]}模型，最多 15 秒…`);
          const result = await localAiTrials.trial(modelId, slot);
          if (current !== session.current) return;
          if (result.model_id !== modelId || result.slot !== slot || (result.ok && !result.trial_id)) throw new Error();
          setTrial(result);
          return;
        }
        setPendingLabel("切换中…");
        const success = action.type === "rollback"
          ? (await localAiTrials.rollback(slot, action.id)).restored
          : (await localAiTrials.confirm(modelId, slot, action.id)).activated;
        if (!success) throw new Error();
        if (current === session.current) onActivated?.();
      } else if (action === "install") {
        if (!status) return;
        const job = await startModelDownload(modelId, status, result => {
          if (current !== session.current) return false;
          request.current++; // Ignore cached snapshots taken before this detection.
          applyStatus(result);
          if (!result.hardware.ollama_running) setSetupModelId(modelId);
          return true;
        });
        if (!job || current !== session.current) return;
        request.current++; // Ignore snapshots taken before this installation started.
        setStatus(previous => previous && { ...previous, jobs: [job, ...previous.jobs.filter(item => item.model_id !== modelId)] });
        if (pending(job)) return;
      } else if (action === "delete") {
        const result = await api.deleteLocalModel(modelId);
        if (!result.deleted) throw new Error("删除失败，请重新检测硬件后重试。");
      } else {
        const result = await api.activateLocalModel({ model_id: modelId, slots: [action], ...(voiceId ? { voice_id: voiceId } : {}) });
        if (!result.activated) throw new Error("模型未启用，请检查本地服务状态。");
        if (current === session.current) onActivated?.();
      }
      if (current === session.current) await refresh();
    } catch (issue) {
      if (current !== session.current) return;
      if (typeof action === "object") {
        setError(action.type === "rollback" ? "无法确认回退结果，请核对当前配置。" : "请检查服务和模型状态，重新试跑后再确认。");
        await refresh();
      } else setError(describeIssue(issue));
    } finally {
      if (current === session.current) {
        inFlight.current = false;
        setPendingLabel(undefined);
        setBusy(undefined);
      }
    }
  }

  async function exportDiagnostics() {
    if (!serviceConnected || diagnosticsBusy) return;
    const current = session.current;
    setDiagnosticsBusy(true);
    setError("");
    try {
      const report = await api.getLocalAiDiagnostics();
      if (current === session.current) downloadDiagnostics(report);
    } catch (issue) {
      if (current === session.current) setError(describeIssue(issue));
    } finally {
      if (current === session.current) setDiagnosticsBusy(false);
    }
  }

  return <section className="settings-section panel local-ai-panel" aria-labelledby="local-ai-heading">
    <div className="section-title-row">
      <h2 id="local-ai-heading"><Cpu size={18} aria-hidden />本地 AI 中心</h2>
      <button className="button button-secondary" type="button" disabled={!serviceConnected || Boolean(busy)} onClick={() => void run("detect", "detect")}>
        <RefreshCw size={14} aria-hidden />{busy === "detect" ? "检测中…" : "重新检测硬件"}
      </button>
      <button className="button button-secondary" type="button" disabled={!serviceConnected || diagnosticsBusy} onClick={() => void exportDiagnostics()}
        title="保存硬件、下载状态和最近 100 条脱敏事件到本机，不含聊天正文、画面或密钥">
        <Download size={14} aria-hidden />{diagnosticsBusy ? "生成中…" : "下载诊断报告"}
      </button>
    </div>
    {!serviceConnected ? <p role="note">影伴服务尚未连接。请先在「影伴服务与鉴权」中连接服务。</p> : <>
      {(error || pollError) && <p className="local-ai-error" role="alert">{error || pollError}</p>}
      {status ? <LocalAiCatalog status={{ ...status, jobs: status.jobs.map(job => updates[job.job_id] ?? job) }}
        trial={trial} rollback={status.rollback} pendingLabel={pendingLabel} busy={busy} setupModelId={setupModelId} onAction={run} />
        : !error && <p role="status">正在读取硬件与本地模型…</p>}
      <FilmKnowledge />
    </>}
  </section>;
}

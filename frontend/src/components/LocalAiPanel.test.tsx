import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it, vi } from "vitest";
import { api, type LocalAiStatusResponse, type LocalInstallJob, type LocalModelItem } from "../api/client";
import { downloadDiagnostics, formatModelSize, getJobForModel, LocalAiCatalog, LocalAiPanel, selectRecommendedModel, startModelDownload, watchInstallJobs } from "./LocalAiPanel";

const base: LocalModelItem = {
  id: "q4", name: "Qwen3.5-4B", kind: "llm", tier: "best_value", tier_label: "高性价比", engine: "ollama",
  model_tag: "qwen3.5:4b", size_mb: 3072, min_ram_gb: 8, min_vram_gb: 4, recommended_default: true,
  recommended_for_device: false, capabilities: ["中文对话"], summary: "日常对话", hardware_note: "建议 8 GB 内存",
  installed: false, active_slots: [], status: "not_installed",
};
const light: LocalModelItem = {
  ...base, id: "q2", name: "Qwen3.5-2B", tier: "ultra_light", tier_label: "轻量", recommended_default: false,
  recommended_for_device: true, installed: true, status: "installed", active_slots: ["memory"],
};
const voice: LocalModelItem = {
  ...base, id: "kokoro", name: "Kokoro v1.1", kind: "tts", engine: "sherpa_onnx", tier_label: "中文播报",
  size_mb: 480, installed: true, status: "installed", capabilities: ["多音色"], default_voice: "2",
  voices: [{ id: "1", label: "女声" }, { id: "2", label: "男声" }],
};
const job: LocalInstallJob = {
  job_id: "j4", model_id: "q4", kind: "llm", status: "queued", progress: 0, message: "等待下载",
};
const status: LocalAiStatusResponse = {
  hardware: {
    cpu: "Ryzen", ram_gb: 16, gpu_name: "RTX", vram_gb: 6, recommended_llm_id: "q2", ollama_installed: true,
    ollama_running: true, ollama_base_url: "http://localhost:11434", ollama_models: ["qwen3.5:2b"],
    lmstudio_running: false, lmstudio_models: [], sherpa_onnx_available: true,
  },
  models: [
    { ...base, id: "q35", name: "Qwen4-35B-A3B", tier: "flagship", recommended_default: false },
    voice, base, { ...base, id: "q9", name: "Qwen3.5-9B", tier: "balanced", recommended_default: false }, light,
    { ...voice, id: "melo", name: "MeloTTS", installed: false, status: "not_installed" },
    { ...voice, id: "sense", name: "SenseVoice", kind: "stt", voices: undefined, default_voice: undefined },
  ],
  jobs: [],
  active_routing: { chat_model: "", chat_provider: "", memory_model: "qwen3.5:2b", tts_provider: "", stt_provider: "" },
};
const offline = { ...status, hardware: { ...status.hardware, ollama_running: false } };

function catalog(changes: Partial<LocalAiStatusResponse> = {}) {
  return renderToStaticMarkup(<LocalAiCatalog status={{ ...status, ...changes }} onAction={() => undefined} />);
}

describe("local AI catalog", () => {
  afterEach(() => { vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

  it("downloads the privacy-safe report as JSON without sending it elsewhere", async () => {
    vi.useFakeTimers();
    const create = vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:test");
    const revoke = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => undefined);
    const anchor = { href: "", download: "", click: vi.fn() };
    vi.stubGlobal("document", { createElement: () => anchor });
    const report = {
      schema_version: 1 as const, version: "0.1.0", generated_at: "2026-01-01T00:00:00.000Z",
      hardware: { cpu: "CPU", ram_gb: 16, gpu_name: "GPU", vram_gb: 6, recommended_llm_id: "q4", ollama_installed: false, ollama_running: false, lmstudio_running: false, sherpa_onnx_available: false },
      models: [], jobs: [], recent_events: [{ at: "2026-01-01T00:00:00Z", event: "tool.call", status: "done" }], privacy: "safe",
    };
    downloadDiagnostics(report);
    expect(create).toHaveBeenCalledOnce();
    expect(anchor.click).toHaveBeenCalledOnce();
    expect(anchor.download).toBe("cine-companion-diagnostics-2026-01-01T00-00-00Z.json");
    expect(JSON.parse(await (create.mock.calls[0][0] as Blob).text())).toEqual(report);
    expect(revoke).not.toHaveBeenCalled();
    vi.runAllTimers();
    expect(revoke).toHaveBeenCalledWith("blob:test");
  });

  it("formats model sizes without rounding small speech packs down to zero", () => {
    expect(formatModelSize(2560)).toBe("2.5 GB");
    expect(formatModelSize(480)).toBe("480 MB");
    expect(formatModelSize(0)).toBe("—");
  });

  it("prioritizes the device-specific LLM over the default and ignores voice recommendations", () => {
    expect(selectRecommendedModel([voice, base, light])?.id).toBe("q2");
    expect(selectRecommendedModel([voice, base])?.id).toBe("q4");
    expect(selectRecommendedModel([voice])).toBeUndefined();
  });

  it("prefers a pending retry to old failures and never mixes models", () => {
    const failed = { ...job, job_id: "old", status: "failed" as const };
    expect(getJobForModel([failed, job], "q4")?.job_id).toBe("j4");
    expect(getJobForModel([failed], "q4")?.status).toBe("failed");
    expect(getJobForModel([job], "q2")).toBeUndefined();
  });

  it("renders disconnected settings safely before a service or browser exists", () => {
    const html = renderToStaticMarkup(<LocalAiPanel serviceConnected={false} />);
    expect(html).toContain("影伴服务与鉴权");
    expect(html).toContain("重新检测硬件");
    expect(html).toContain("disabled");
    expect(html).not.toContain("一键下载");
  });

  it("presents hardware and actionable Ollama setup without obscuring offline voice support", () => {
    const html = catalog({ hardware: { ...status.hardware, ollama_installed: false, ollama_running: false } });
    for (const label of ["Ryzen", "16 GB", "RTX", "6 GB", "winget install", "ollama.com/download", "LM Studio", "sherpa-onnx"]) {
      expect(html).toContain(label);
    }
    expect(html).toContain("设为本地语音");
    const stopped = catalog({ hardware: { ...status.hardware, ollama_running: false } });
    expect(stopped).toContain("启动 Ollama 后重新检测硬件");
    expect(stopped).toContain("ollama.com/download");
  });

  it("keeps offline model downloads actionable without enabling activation", () => {
    const html = catalog({ ...offline, models: [base] });
    const button = html.match(/<button[^>]*>/)?.[0];
    expect(button).toBeDefined();
    expect(button).not.toContain("disabled");
    expect(html).toContain("检测并下载");
    const installed = catalog({ ...offline, models: [light] });
    expect(installed).toMatch(/<button[^>]*disabled[^>]*>试跑对话模型/);
  });

  it.each([true, false])("guides only the selected card when ollama_installed is %s", installed => {
    const latest = { ...offline, hardware: { ...offline.hardware, ollama_installed: installed } };
    const html = renderToStaticMarkup(<LocalAiCatalog status={latest} setupModelId="q4" onAction={() => undefined} />);
    const card = html.split(`aria-label="${base.name}"`)[1].split("</article>")[0];
    expect(card).toContain("影伴后端主机");
    expect(card).toContain(installed ? "已安装但未启动" : "未安装");
    expect(card).toContain('href="https://ollama.com/download"');
    expect(card).toContain("检测并继续下载");
    expect(html.match(/检测并继续下载/g)).toHaveLength(1);
  });

  it("orders all tiers, distinguishes best value from device fit and exposes both routing actions", () => {
    const html = catalog();
    const names = ["Qwen3.5-2B", "Qwen3.5-4B", "Qwen3.5-9B", "Qwen4-35B-A3B", "Kokoro v1.1"];
    const offsets = names.map(name => html.indexOf(name));
    expect(offsets[0]).toBeGreaterThan(-1);
    expect(offsets).toEqual([...offsets].sort((a, b) => a - b));
    expect(html.match(/性价比推荐/g)).toHaveLength(1);
    for (const label of ["本机推荐", "中文对话", "建议 8 GB 内存", "一键下载安装", "试跑对话模型", "试跑轻任务模型", "删除"]) {
      expect(html).toContain(label);
    }
  });

  it("requires explicit confirmation after a passing trial and offers a safe rollback", () => {
    const trial = { ok: true, model_id: "q2", slot: "chat", trial_id: "ticket-1", duration_ms: 120 } as const;
    const html = renderToStaticMarkup(<LocalAiCatalog status={{ ...status, models: [light] }} onAction={() => undefined}
      trial={trial} rollback={{ memory: "switch-1" }} />);
    expect(html).toContain("确认切换为对话模型");
    expect(html).toContain("回退上一配置");
    expect(html).toContain("限时无历史试跑通过");
  });

  it("never offers confirmation on another card or after a failed probe", () => {
    for (const trial of [
      { ok: true, model_id: "q4", slot: "chat", trial_id: "private-ticket", duration_ms: 1 },
      { ok: false, model_id: "q2", slot: "chat", reason: "probe_failed", duration_ms: 1 },
    ] as const) {
      const html = renderToStaticMarkup(<LocalAiCatalog status={{ ...status, models: [light] }}
        onAction={() => undefined} trial={trial} />);
      expect(html).not.toContain("确认切换");
      expect(html).not.toContain("private-ticket");
      if (!trial.ok) expect(html).toContain("未切换");
    }
  });

  it("selects the default voice, offers TTS download and separates dictation", () => {
    const html = catalog();
    expect(html).toContain("MeloTTS");
    expect(html).toContain("SenseVoice");
    expect(html).toMatch(/selected="">男声/);
    expect(html).toContain("一键下载<");
    expect(html).toContain("设为本地语音");
    expect(html).toContain("设为本地听写");
  });

  it("shows percent progress instead of a duplicate install and allows retry after failure", () => {
    const html = catalog({ models: [base], jobs: [{ ...job, status: "downloading", progress: 36 }] });
    expect(html).toContain("<progress");
    expect(html).toContain("36%");
    expect(html).not.toContain("一键下载安装");
    const failure = catalog({ models: [base], jobs: [{ ...job, status: "failed", error: "磁盘空间不足" }] });
    expect(failure).toContain("磁盘空间不足");
    expect(failure).toContain("一键下载安装");
  });
});

describe("local model switching API", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("sends only model, slot and matching receipts, never the legacy activation request", async () => {
    const post = vi.spyOn(api, "post").mockResolvedValue({});
    const { localAiTrials } = await import("../api/localAiTrials");
    await localAiTrials.trial("q2", "memory");
    await localAiTrials.confirm("q2", "memory", "ticket");
    await localAiTrials.rollback("memory", "revision");
    expect(post.mock.calls).toEqual([
      ["/api/v1/local-ai/trial", { model_id: "q2", slot: "memory" }],
      ["/api/v1/local-ai/confirm", { model_id: "q2", slot: "memory", trial_id: "ticket" }],
      ["/api/v1/local-ai/rollback", { slot: "memory", rollback_id: "revision" }],
    ]);
  });
});

describe("local model download", () => {
  afterEach(() => { vi.restoreAllMocks(); });

  it("installs directly when Ollama is online", async () => {
    const detect = vi.spyOn(api, "detectLocalAi").mockResolvedValue(status);
    const install = vi.spyOn(api, "installLocalModel").mockResolvedValue(job);
    await startModelDownload("q4", status, () => true);
    expect(detect).not.toHaveBeenCalled();
    expect(install).toHaveBeenCalledExactlyOnceWith("q4");
  });

  it("detects once per click and only installs the selected model after recovery", async () => {
    const detect = vi.spyOn(api, "detectLocalAi").mockResolvedValueOnce(offline).mockResolvedValue(status);
    const install = vi.spyOn(api, "installLocalModel").mockResolvedValue(job);
    const apply = vi.fn(() => true);
    await startModelDownload("q4", offline, apply);
    expect(detect).toHaveBeenCalledTimes(1);
    expect(apply).toHaveBeenCalledWith(offline);
    expect(install).not.toHaveBeenCalled();
    await startModelDownload("q4", offline, apply);
    expect(detect).toHaveBeenCalledTimes(2);
    expect(apply).toHaveBeenLastCalledWith(status);
    expect(install).toHaveBeenCalledExactlyOnceWith("q4");
  });

  it("never submits to a changed service or duplicates an existing download", async () => {
    const detect = vi.spyOn(api, "detectLocalAi").mockResolvedValue(status);
    const install = vi.spyOn(api, "installLocalModel").mockResolvedValue(job);
    await startModelDownload("q4", offline, () => false);
    detect.mockResolvedValueOnce({ ...status, jobs: [job] });
    await startModelDownload("q4", offline, () => true);
    detect.mockResolvedValueOnce({ ...status, models: [{ ...base, installed: true }] });
    await startModelDownload("q4", offline, () => true);
    expect(install).not.toHaveBeenCalled();
  });

  it("allows another attempt after a failed detection or install", async () => {
    vi.spyOn(api, "detectLocalAi").mockRejectedValueOnce(new Error("检测失败")).mockResolvedValue(status);
    const install = vi.spyOn(api, "installLocalModel").mockRejectedValueOnce(new Error("下载失败")).mockResolvedValue(job);
    await expect(startModelDownload("q4", offline, () => true)).rejects.toThrow("检测失败");
    expect(install).not.toHaveBeenCalled();
    await expect(startModelDownload("q4", offline, () => true)).rejects.toThrow("下载失败");
    await expect(startModelDownload("q4", status, () => true)).resolves.toEqual(job);
  });
});

describe("local installation polling", () => {
  afterEach(() => { vi.restoreAllMocks(); vi.useRealTimers(); });

  it("polls pending jobs every 1200 ms, reports progress, and requests a refresh at completion", async () => {
    vi.useFakeTimers();
    const check = vi.spyOn(api, "getLocalInstallJob")
      .mockResolvedValueOnce({ ...job, status: "downloading", progress: 40 })
      .mockResolvedValueOnce({ ...job, status: "extracting", progress: 95 })
      .mockResolvedValueOnce({ ...job, status: "ready", progress: 100 });
    const progress = vi.fn(), refresh = vi.fn();
    const stop = watchInstallJobs([job, { ...job, job_id: "past", status: "failed" }], progress, refresh, vi.fn());
    await vi.advanceTimersByTimeAsync(1199);
    expect(check).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(check).toHaveBeenCalledWith("j4");
    expect(progress).toHaveBeenCalledWith(expect.objectContaining({ progress: 40 }));
    await vi.advanceTimersByTimeAsync(1200);
    expect(refresh).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(2400);
    expect(refresh).toHaveBeenCalledTimes(1);
    expect(check).toHaveBeenCalledTimes(3);
    stop();
    expect(vi.getTimerCount()).toBe(0);
  });

  it("ignores in-flight responses after cleanup and does not overlap slow requests", async () => {
    vi.useFakeTimers();
    let resolve!: (value: LocalInstallJob) => void;
    const pending = new Promise<LocalInstallJob>(done => { resolve = done; });
    const check = vi.spyOn(api, "getLocalInstallJob").mockReturnValue(pending);
    const progress = vi.fn(), refresh = vi.fn();
    const stop = watchInstallJobs([{ ...job, status: "extracting" }], progress, refresh, vi.fn());
    await vi.advanceTimersByTimeAsync(2400);
    stop();
    resolve({ ...job, status: "failed" });
    await vi.advanceTimersByTimeAsync(2400);
    expect(check).toHaveBeenCalledTimes(1);
    expect(progress).not.toHaveBeenCalled();
    expect(refresh).not.toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });
});

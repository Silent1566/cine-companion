export type LocalModelKind = "llm" | "tts" | "stt";
export type LocalTierLevel = "ultra_light" | "best_value" | "balanced" | "flagship";

export interface HardwareProfile {
  cpu: string;
  ram_gb: number;
  gpu_name: string;
  vram_gb: number;
  recommended_llm_id: string;
  ollama_installed: boolean;
  ollama_running: boolean;
  ollama_base_url: string;
  ollama_models: string[];
  lmstudio_running: boolean;
  lmstudio_models: string[];
  sherpa_onnx_available: boolean;
}

export interface LocalModelItem {
  id: string;
  name: string;
  kind: LocalModelKind;
  tier: LocalTierLevel;
  tier_label: string;
  engine: "ollama" | "sherpa_onnx";
  model_tag: string;
  size_mb: number;
  min_ram_gb: number;
  min_vram_gb: number;
  recommended_default: boolean;
  recommended_for_device: boolean;
  capabilities: string[];
  summary: string;
  hardware_note: string;
  installed: boolean;
  active_slots: string[];
  status: "not_installed" | "downloading" | "installed" | "error";
  local_path?: string;
  error?: string;
  default_voice?: string;
  voices?: Array<{ id: string; label: string }>;
}

export interface LocalInstallJob {
  job_id: string;
  model_id: string;
  kind: LocalModelKind;
  status: "queued" | "downloading" | "extracting" | "ready" | "failed";
  progress: number;
  message: string;
  error?: string;
}

export interface LocalAiStatusResponse {
  hardware: HardwareProfile;
  models: LocalModelItem[];
  jobs: LocalInstallJob[];
  active_routing: {
    chat_model: string;
    chat_provider: string;
    memory_model: string;
    tts_provider: string;
    stt_provider: string;
  };
}

export interface LocalAiDiagnostics {
  schema_version: 1;
  version: string;
  generated_at: string;
  hardware: Pick<HardwareProfile,
    "cpu" | "ram_gb" | "gpu_name" | "vram_gb" | "recommended_llm_id" |
    "ollama_installed" | "ollama_running" | "lmstudio_running" | "sherpa_onnx_available">;
  models: Array<Pick<LocalModelItem, "id" | "kind" | "status" | "installed" | "active_slots">>;
  jobs: Array<{ model_id: string; kind: LocalModelKind; status: LocalInstallJob["status"];
    progress: number; phase: string; error_type: string }>;
  recent_events: Array<{ at: string; event: string; status: string; duration_ms?: number; kind?: string }>;
  privacy: string;
}

export interface PluginSettingField {
  key: string;
  label: string;
  type: "string" | "number" | "boolean" | "secret";
  default: unknown;
  description: string;
  required: boolean;
}

export interface PluginManifest {
  id: string;
  name: string;
  version: string;
  description: string;
  author: string;
  homepage: string;
  api_version: string;
  entrypoint: string;
  icon: string;
  tags: string[];
  permissions: string[];
  settings_schema: PluginSettingField[];
  contribution_kinds: string[];
  tools: Array<{ name: string; description: string; input_schema: Record<string, unknown>; handler: string }>;
  personas: Array<{ id: string; name: string; tagline: string; voice_id: string; avatar_id: string }>;
  watch_hooks: Array<{ event: string; handler: string; description: string }>;
  media_sources: string[];
  voice_providers: string[];
}

export interface InstalledPlugin {
  id: string;
  name: string;
  version: string;
  source_type: "builtin" | "catalog" | "local_dir" | "zip_upload";
  source_ref: string;
  enabled: boolean;
  settings: Record<string, unknown>;
  manifest: PluginManifest;
  installed_at: string;
  updated_at: string;
  load_error: string;
}

export interface PluginCatalogItem {
  id: string;
  name: string;
  version: string;
  author: string;
  description: string;
  icon: string;
  tags: string[];
  permissions: string[];
  contribution_kinds: string[];
  installed: boolean;
  enabled: boolean;
  official: boolean;
}

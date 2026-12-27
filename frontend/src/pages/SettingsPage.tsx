import { ChangeEvent, FormEvent, useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  Bot,
  Check,
  CheckCircle2,
  Cloud,
  FlaskConical,
  KeyRound,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  ShieldCheck,
  Sparkles,
  Trash2,
  Upload,
  UserRound,
  WandSparkles,
  X,
} from "lucide-react";
import { api, normalizeModelBaseUrl, type AvatarAsset, type ChatProviderUpdate, type Persona, type ProviderConfig } from "../api/client";
import {
  applyChatDraftChange,
  areChatPayloadsEqual,
  buildChatSlotPayload,
  canSubmitChatActions,
  describeAvatarAsset,
  isPayloadMatchingSavedConfig,
  isSameModelTarget,
  matchesSavedVerification,
  normalizeModelBaseUrlSafe,
  normalizeServiceBaseUrl,
  verifyCineCompanionService,
  type ChatSlotDraft,
  type SavedChatConfig,
} from "../api/configHelpers";
import { useAppStore } from "../stores/appStore";
import { associationFor, canSaveAssociation, changeTarget, type CapabilityCatalog, type ModelAssociation } from "../api/modelAssociation";
import { ModelCapabilities } from "../components/ModelCapabilities";
import { LocalAiPanel } from "../components/LocalAiPanel";
import { McpSettingsPanel } from "../components/McpSettingsPanel";
import { WebHTVIntegration } from "../components/WebHTVIntegration";
import "./SettingsPage.css";

const otherSlots = ["vision", "memory", "embedding", "tts", "stt", "tmdb", "douban"] as const;
type OtherSlot = typeof otherSlots[number];

interface ProviderDraft {
  slot: OtherSlot;
  provider: string;
  base_url: string;
  model: string;
  api_key: string;
  api_key_masked: string;
  has_api_key: boolean;
}

type ServiceStatus = "checking" | "connected" | "disconnected";
type ChatVerifyStatus = "idle" | "testing" | "verified" | "error";

const makeOtherSlot = (slot: OtherSlot): ProviderDraft => ({
  slot,
  provider: "",
  base_url: "",
  model: "",
  api_key: "",
  api_key_masked: "",
  has_api_key: false,
});

const otherSlotNames: Record<OtherSlot, string> = {
  vision: "视觉",
  memory: "记忆",
  embedding: "向量",
  tts: "语音合成",
  stt: "语音识别",
  tmdb: "TMDB",
  douban: "豆瓣",
};

const emptyChatDraft: ChatSlotDraft = {
  provider: "openai",
  base_url: "",
  model: "",
  api_key: "",
  clear_api_key: false,
};

const emptySavedChat: SavedChatConfig = {
  provider: "openai",
  base_url: "",
  model: "",
  api_key_masked: "",
  has_api_key: false,
  configured: false,
};

const starterMap = {
  happy: "smile",
  amused: "smile",
  surprised: "surprised",
  thinking: "thinking",
  touched: "touched",
  annoyed: "angry",
  sleepy: "relaxed",
  neutral: "neutral",
};

function normalizeServiceDraftSafe(value: string): string {
  try {
    return normalizeServiceBaseUrl(value);
  } catch {
    return value.trim().replace(/\/+$/, "");
  }
}

export function SettingsPage() {
  const storedBaseUrl = useAppStore(state => state.baseUrl);
  const storedToken = useAppStore(state => state.token);
  const serviceInfo = useAppStore(state => state.serviceInfo);
  const chatModelVerified = useAppStore(state => state.chatModelVerified);
  const setApiSettings = useAppStore(state => state.setApiSettings);
  const setAuthenticated = useAppStore(state => state.setAuthenticated);
  const setServiceInfo = useAppStore(state => state.setServiceInfo);
  const setChatModelVerified = useAppStore(state => state.setChatModelVerified);
  const personas = useAppStore(state => state.personas);
  const activePersonaId = useAppStore(state => state.activePersonaId);
  const setPersonas = useAppStore(state => state.setPersonas);
  const selectPersona = useAppStore(state => state.selectPersona);

  // CineCompanion service draft state (never mixed with model gateway settings)
  const [serviceBaseInput, setServiceBaseInput] = useState(storedBaseUrl);
  const [serviceTokenInput, setServiceTokenInput] = useState(storedToken);
  const [serviceTokenEdited, setServiceTokenEdited] = useState(false);
  const [serviceStatus, setServiceStatus] = useState<ServiceStatus>("checking");
  const [serviceConfigLoaded, setServiceConfigLoaded] = useState(false);
  const [serviceBusy, setServiceBusy] = useState(false);
  const [serviceFeedback, setServiceFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  // Dedicated chat model state (API key stays in memory only, never localStorage/URL/logs)
  const [chatDraft, setChatDraft] = useState<ChatSlotDraft>(emptyChatDraft);
  const [catalog, setCatalog] = useState<CapabilityCatalog | null>(null);
  const [association, setAssociation] = useState<ModelAssociation>({ slots: [] });
  const [dedicated, setDedicated] = useState<string[]>([]);
  const [keyBoundBaseUrl, setKeyBoundBaseUrl] = useState("");
  const [savedChat, setSavedChat] = useState<SavedChatConfig>(emptySavedChat);
  const [chatVerifyStatus, setChatVerifyStatus] = useState<ChatVerifyStatus>("idle");
  const [testedDraftPayload, setTestedDraftPayload] = useState<ChatProviderUpdate | null>(null);
  const [savedConfigVerified, setSavedConfigVerified] = useState(false);
  const [verifiedModelLabel, setVerifiedModelLabel] = useState<string>("");
  const [chatSaving, setChatSaving] = useState(false);
  const [chatFeedback, setChatFeedback] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  const mountedRef = useRef(true);
  const serviceEpochRef = useRef(0);
  const chatOpEpochRef = useRef(0);

  // Other provider slots (never includes chat)
  const [otherProviders, setOtherProviders] = useState<ProviderDraft[]>(otherSlots.map(makeOtherSlot));
  const [otherBusy, setOtherBusy] = useState(false);

  // Avatar management
  const [avatars, setAvatars] = useState<AvatarAsset[]>([]);
  const [avatarName, setAvatarName] = useState("");
  const [expressionText, setExpressionText] = useState(JSON.stringify(starterMap, null, 2));
  const [editingAssetId, setEditingAssetId] = useState<string | null>(null);
  const [message, setMessage] = useState<{ kind: "success" | "error"; text: string } | null>(null);

  const activePersona = useMemo(() => personas.find(persona => persona.id === activePersonaId), [personas, activePersonaId]);
  const editableAvatar = useMemo(() => avatars.find(asset => asset.id === editingAssetId), [avatars, editingAssetId]);

  const currentDraftPayload = useMemo(() => {
    try {
      return buildChatSlotPayload(chatDraft, savedChat);
    } catch {
      return null;
    }
  }, [chatDraft, savedChat]);

  const isSavedConfigVerified = Boolean(
    savedConfigVerified && currentDraftPayload && isPayloadMatchingSavedConfig(currentDraftPayload, savedChat)
  );
  const isDraftTestedOnly = Boolean(
    !isSavedConfigVerified &&
      chatVerifyStatus === "verified" &&
      testedDraftPayload &&
      currentDraftPayload &&
      areChatPayloadsEqual(testedDraftPayload, currentDraftPayload)
  );

  const normalizedPreview = useMemo(() => {
    if (!chatDraft.base_url.trim()) return { ok: true as const, value: "" };
    try {
      return { ok: true as const, value: normalizeModelBaseUrl(chatDraft.base_url) };
    } catch (issue) {
      return { ok: false as const, error: issue instanceof Error ? issue.message : "模型地址格式不正确。" };
    }
  }, [chatDraft.base_url]);

  const targetChangedWithSavedKey = useMemo(() => {
    if (!savedChat.has_api_key || !chatDraft.base_url.trim()) return false;
    if (!normalizedPreview.ok || !normalizedPreview.value) return false;
    return !isSameModelTarget(chatDraft.base_url, savedChat.base_url);
  }, [savedChat.has_api_key, savedChat.base_url, chatDraft.base_url, normalizedPreview]);

  const serviceDraftChangedHost = useMemo(() => {
    return normalizeServiceDraftSafe(serviceBaseInput) !== normalizeServiceDraftSafe(storedBaseUrl);
  }, [serviceBaseInput, storedBaseUrl]);

  const applyChatFromServer = useCallback((chatItem: ProviderConfig | undefined, activeServiceBaseUrl: string) => {
    const nextSaved: SavedChatConfig = {
      provider: chatItem?.provider?.trim() || "openai",
      base_url: chatItem?.base_url?.trim() || "",
      model: chatItem?.model?.trim() || "",
      api_key_masked: chatItem?.api_key_masked ?? "",
      has_api_key: Boolean(chatItem?.has_api_key),
      configured: Boolean(chatItem?.provider?.trim() && chatItem?.model?.trim()),
    };
    setSavedChat(nextSaved);
    const nextDraft: ChatSlotDraft = {
      provider: nextSaved.provider,
      base_url: nextSaved.base_url,
      model: nextSaved.model,
      api_key: "",
      clear_api_key: false,
    };
    setChatDraft(nextDraft);
    setAssociation(associationFor(chatItem));
    setKeyBoundBaseUrl("");
    setTestedDraftPayload(null);
    const verified = useAppStore.getState().chatModelVerified;
    if (matchesSavedVerification(verified, nextSaved, activeServiceBaseUrl)) {
      setSavedConfigVerified(true);
      setChatVerifyStatus("verified");
      setVerifiedModelLabel(verified?.model || nextSaved.model);
    } else {
      setSavedConfigVerified(false);
      setChatVerifyStatus("idle");
      setVerifiedModelLabel("");
      if (verified && verified.serviceBaseUrl === activeServiceBaseUrl) {
        setChatModelVerified(null);
      }
    }
  }, [setChatModelVerified]);

  const resetLoadedServiceData = useCallback(() => {
    setServiceConfigLoaded(false);
    setSavedChat(emptySavedChat);
    setChatDraft(emptyChatDraft);
    setAssociation({ slots: [] });
    setCatalog(null);
    setDedicated([]);
    setKeyBoundBaseUrl("");
    setTestedDraftPayload(null);
    setSavedConfigVerified(false);
    setChatVerifyStatus("idle");
    setVerifiedModelLabel("");
    setChatFeedback(null);
    setOtherProviders(otherSlots.map(makeOtherSlot));
    setAvatars([]);
    setEditingAssetId(null);
  }, []);

  const applyOtherSlotsFromServer = useCallback((allSlots: ProviderConfig[]) => {
    const configured = new Map(allSlots.map(item => [item.slot, item]));
    setDedicated(allSlots.filter(item => item.slot !== "chat").map(item => item.slot));
    setOtherProviders(
      otherSlots.map(slot => {
        const item = configured.get(slot);
        return {
          ...makeOtherSlot(slot),
          provider: item?.provider ?? "",
          base_url: item?.base_url ?? "",
          model: item?.model ?? "",
          api_key_masked: item?.api_key_masked ?? "",
          has_api_key: Boolean(item?.has_api_key),
        };
      })
    );
  }, []);

  const loadSettingsData = useCallback(async (expectedServiceEpoch: number, activeServiceBaseUrl: string): Promise<boolean> => {
    try {
      const [providerResult, avatarResult, personaResult] = await Promise.all([
        api.get<{ slots: ProviderConfig[]; capability_catalog?: CapabilityCatalog }>("/api/v1/config/providers?include_catalog=true"),
        api.get<{ avatars: AvatarAsset[] }>("/api/v1/avatars"),
        api.get<Persona[]>("/api/v1/personas"),
      ]);
      if (!mountedRef.current || expectedServiceEpoch !== serviceEpochRef.current) return false;
      const allSlots = providerResult.slots ?? [];
      setCatalog(providerResult.capability_catalog ?? null);
      applyChatFromServer(allSlots.find(item => item.slot === "chat"), activeServiceBaseUrl);
      applyOtherSlotsFromServer(allSlots);
      setAvatars(avatarResult.avatars ?? []);
      setPersonas(personaResult);
      setServiceStatus("connected");
      setServiceConfigLoaded(true);
      return true;
    } catch (issue) {
      if (!mountedRef.current || expectedServiceEpoch !== serviceEpochRef.current) return false;
      setServiceConfigLoaded(false);
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "设置数据暂时无法载入" });
      return false;
    }
  }, [applyChatFromServer, applyOtherSlotsFromServer, setPersonas]);

  // On mount, silently check the currently active CineCompanion service (same-origin by default).
  // Never contacts any external LLM gateway.
  useEffect(() => {
    mountedRef.current = true;
    const mountEpoch = ++serviceEpochRef.current;
    const current = useAppStore.getState();
    setServiceStatus("checking");
    setServiceConfigLoaded(false);
    void verifyCineCompanionService({
      draftBaseUrl: current.baseUrl,
      draftToken: current.token,
      currentBaseUrl: current.baseUrl,
      currentToken: current.token,
      tokenChanged: false,
    })
      .then(async result => {
        if (!mountedRef.current || mountEpoch !== serviceEpochRef.current) return;
        setAuthenticated(true);
        setServiceInfo({
          version: result.health.version,
          authRequired: result.health.auth_required,
          chatConfigured: Boolean(result.health.capabilities.chat_configured),
        });
        setServiceStatus("connected");
        await loadSettingsData(mountEpoch, result.baseUrl);
      })
      .catch(issue => {
        if (!mountedRef.current || mountEpoch !== serviceEpochRef.current) return;
        setAuthenticated(false);
        setServiceStatus("disconnected");
        setServiceConfigLoaded(false);
        setServiceFeedback({
          kind: "error",
          text: issue instanceof Error ? issue.message : "影伴服务暂不可达，请检查服务状态或恢复同源。",
        });
      });
    return () => { mountedRef.current = false; };
  }, [loadSettingsData, setAuthenticated, setServiceInfo]);

  useEffect(() => {
    if (editableAvatar) setExpressionText(JSON.stringify(editableAvatar.expression_map ?? starterMap, null, 2));
  }, [editableAvatar]);

  function handleServiceBaseUrlChange(nextValue: string): void {
    const changedFromSaved = normalizeServiceDraftSafe(nextValue) !== normalizeServiceDraftSafe(storedBaseUrl);
    if (changedFromSaved && !serviceTokenEdited && serviceTokenInput && serviceTokenInput === storedToken) {
      // Clear stored token from draft when user switches to a different service host
      setServiceTokenInput("");
    }
    setServiceBaseInput(nextValue);
    setServiceFeedback(null);
  }

  function handleServiceTokenChange(nextValue: string): void {
    setServiceTokenInput(nextValue);
    setServiceTokenEdited(true);
    setServiceFeedback(null);
  }

  async function verifyAndSaveService(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (serviceBusy || chatSaving || chatVerifyStatus === "testing") return;
    setServiceBusy(true);
    setServiceFeedback(null);
    const current = useAppStore.getState();
    try {
      const result = await verifyCineCompanionService({
        draftBaseUrl: serviceBaseInput,
        draftToken: serviceTokenInput,
        currentBaseUrl: current.baseUrl,
        currentToken: current.token,
        tokenChanged: serviceTokenEdited,
      });
      if (!mountedRef.current) return;
      const switchedHost = result.baseUrl !== current.baseUrl;
      const nextEpoch = ++serviceEpochRef.current;
      chatOpEpochRef.current += 1;
      setApiSettings(result.baseUrl, result.token);
      setAuthenticated(true);
      setServiceInfo({
        version: result.health.version,
        authRequired: result.health.auth_required,
        chatConfigured: Boolean(result.health.capabilities.chat_configured),
      });
      setServiceBaseInput(result.baseUrl);
      setServiceTokenInput(result.token);
      setServiceTokenEdited(false);
      if (switchedHost) {
        resetLoadedServiceData();
      } else {
        setServiceConfigLoaded(false);
      }
      setServiceStatus("connected");
      const loaded = await loadSettingsData(nextEpoch, result.baseUrl);
      if (!mountedRef.current || nextEpoch !== serviceEpochRef.current) return;
      setServiceFeedback({
        kind: loaded ? "success" : "error",
        text: loaded
          ? `影伴服务已连接 · ${result.baseUrl ? result.baseUrl : "同源服务"}（v${result.health.version}${result.health.auth_required ? " · Token 已验证" : " · 本机免密"}）`
          : "影伴服务已切换，但新服务配置尚未载入成功；请先点击刷新配置后再编辑或保存。",
      });
    } catch (issue) {
      if (!mountedRef.current) return;
      const detail = issue instanceof Error ? issue.message : "无法验证影伴服务地址。";
      const keepNote = serviceStatus === "connected" ? " 当前仍保持原有可用连接，未写入无效地址。" : "";
      setServiceFeedback({ kind: "error", text: `${detail}${keepNote}` });
    } finally {
      if (mountedRef.current) setServiceBusy(false);
    }
  }

  async function restoreSameOrigin(): Promise<void> {
    if (serviceBusy || chatSaving || chatVerifyStatus === "testing") return;
    setServiceBusy(true);
    setServiceFeedback(null);
    const current = useAppStore.getState();
    const alreadySameOrigin = !current.baseUrl;
    // Never forward a remote server token when switching back to same-origin
    const draftToken = alreadySameOrigin ? current.token : "";
    setServiceBaseInput("");
    setServiceTokenInput(draftToken);
    setServiceTokenEdited(false);
    try {
      const result = await verifyCineCompanionService({
        draftBaseUrl: "",
        draftToken,
        currentBaseUrl: current.baseUrl,
        currentToken: current.token,
        tokenChanged: false,
      });
      if (!mountedRef.current) return;
      const switchedHost = current.baseUrl !== "";
      const nextEpoch = ++serviceEpochRef.current;
      chatOpEpochRef.current += 1;
      setApiSettings("", result.token);
      setAuthenticated(true);
      setServiceInfo({
        version: result.health.version,
        authRequired: result.health.auth_required,
        chatConfigured: Boolean(result.health.capabilities.chat_configured),
      });
      if (switchedHost) {
        resetLoadedServiceData();
      } else {
        setServiceConfigLoaded(false);
      }
      setServiceStatus("connected");
      const loaded = await loadSettingsData(nextEpoch, "");
      if (!mountedRef.current || nextEpoch !== serviceEpochRef.current) return;
      setServiceFeedback({
        kind: loaded ? "success" : "error",
        text: loaded
          ? `已恢复同源影伴服务（v${result.health.version}${result.health.auth_required ? " · Token 已验证" : " · 本机免密"}）。`
          : "已切回同源影伴服务，但配置暂未载入成功；请先刷新配置后再提交更改。",
      });
    } catch (issue) {
      if (!mountedRef.current) return;
      const detail = issue instanceof Error ? issue.message : "同源影伴服务暂未通过校验。";
      setServiceFeedback({ kind: "error", text: detail });
    } finally {
      if (mountedRef.current) setServiceBusy(false);
    }
  }

  function updateChatDraft(patch: Partial<ChatSlotDraft>): void {
    if (chatSaving || chatVerifyStatus === "testing" || serviceBusy || !serviceConfigLoaded) return;
    chatOpEpochRef.current += 1;
    const nextState = applyChatDraftChange({ draft: chatDraft, keyBoundBaseUrl }, patch);
    setChatDraft(nextState.draft);
    setAssociation(current => changeTarget(current, chatDraft, nextState.draft));
    setKeyBoundBaseUrl(nextState.keyBoundBaseUrl);
    setTestedDraftPayload(null);
    if (nextState.clearedDraftKey) {
      setChatFeedback({
        kind: "error",
        text: "检测到模型接口地址已变更，已自动清空之前为其他地址输入的草稿 API Key，防止误发凭据。",
      });
    } else {
      setChatFeedback(null);
    }
    if (chatVerifyStatus === "verified" || chatVerifyStatus === "error") {
      setChatVerifyStatus("idle");
    }
  }

  async function testChatModel(): Promise<void> {
    if (!canSubmitChatActions({ serviceStatus, configLoaded: serviceConfigLoaded, serviceBusy, chatBusy: chatSaving || chatVerifyStatus === "testing" })) {
      return;
    }
    setChatFeedback(null);
    let payload;
    try {
      payload = buildChatSlotPayload(chatDraft, savedChat);
    } catch (issue) {
      setChatVerifyStatus("error");
      setTestedDraftPayload(null);
      setChatFeedback({ kind: "error", text: issue instanceof Error ? issue.message : "请检查对话模型表单内容。" });
      return;
    }
    const opEpoch = ++chatOpEpochRef.current;
    const svcEpoch = serviceEpochRef.current;
    const activeServiceBase = useAppStore.getState().baseUrl;
    const savedSnapshot: SavedChatConfig = { ...savedChat };
    const testingSavedConfig = isPayloadMatchingSavedConfig(payload, savedSnapshot);
    setChatVerifyStatus("testing");
    try {
      const result = await api.testChatProvider(payload);
      if (!mountedRef.current || opEpoch !== chatOpEpochRef.current || svcEpoch !== serviceEpochRef.current) return;
      setChatVerifyStatus("verified");
      setTestedDraftPayload(payload);
      setVerifiedModelLabel(result.model);
      if (testingSavedConfig) {
        setSavedConfigVerified(true);
        setChatModelVerified({
          serviceBaseUrl: activeServiceBase,
          provider: savedSnapshot.provider.trim() || "openai",
          baseUrl: normalizeModelBaseUrlSafe(savedSnapshot.base_url),
          model: savedSnapshot.model.trim(),
          hasApiKey: savedSnapshot.has_api_key,
          apiKeyMasked: savedSnapshot.api_key_masked,
        });
        setChatFeedback({
          kind: "success",
          text: `已验证当前已保存的对话模型（${result.model} · ${payload.base_url}）。`,
        });
      } else {
        setSavedConfigVerified(false);
        setChatFeedback({
          kind: "success",
          text: `草稿连接测试通过（${result.model} · ${payload.base_url}）。测试仅验证当前未保存草稿，如需生效请保持当前配置并点击「保存对话模型」。`,
        });
      }
    } catch (issue) {
      if (!mountedRef.current || opEpoch !== chatOpEpochRef.current || svcEpoch !== serviceEpochRef.current) return;
      setChatVerifyStatus("error");
      setTestedDraftPayload(null);
      if (testingSavedConfig) {
        setSavedConfigVerified(false);
        setChatModelVerified(null);
      }
      setChatFeedback({
        kind: "error",
        text: issue instanceof Error ? issue.message : "对话模型测试失败，请检查地址、模型 ID 与 API Key。",
      });
    }
  }

  async function saveChatModel(event: FormEvent): Promise<void> {
    event.preventDefault();
    if (!canSubmitChatActions({ serviceStatus, configLoaded: serviceConfigLoaded, serviceBusy, chatBusy: chatSaving || chatVerifyStatus === "testing" })) {
      return;
    }
    setChatFeedback(null);
    let payload;
    try {
      payload = buildChatSlotPayload(chatDraft, savedChat);
    } catch (issue) {
      setChatFeedback({ kind: "error", text: issue instanceof Error ? issue.message : "请检查对话模型表单内容。" });
      return;
    }
    if (catalog && !canSaveAssociation(association, payload)) {
      setChatFeedback({ kind: "error", text: "请检查所选能力，并确认影片帧的发送目标。" });
      return;
    }
    const exactPayloadVerified =
      (chatVerifyStatus === "verified" && areChatPayloadsEqual(testedDraftPayload, payload)) ||
      (savedConfigVerified && isPayloadMatchingSavedConfig(payload, savedChat));
    const opEpoch = ++chatOpEpochRef.current;
    const svcEpoch = serviceEpochRef.current;
    const activeServiceBase = useAppStore.getState().baseUrl;
    setChatSaving(true);
    try {
      const result = await api.put<{ slots: ProviderConfig[] }>("/api/v1/config/providers", {
        slots: [catalog ? { ...payload, association } : payload],
      });
      if (!mountedRef.current || opEpoch !== chatOpEpochRef.current || svcEpoch !== serviceEpochRef.current) return;
      const updatedChat = (result.slots ?? []).find(item => item.slot === "chat");
      const savedProvider = updatedChat?.provider?.trim() || payload.provider;
      const savedBase = normalizeModelBaseUrlSafe(updatedChat?.base_url?.trim() || payload.base_url);
      const savedModel = updatedChat?.model?.trim() || payload.model;
      const savedHasKey = Boolean(updatedChat?.has_api_key);
      const serverMatchesPayload =
        savedProvider === payload.provider &&
        savedBase === payload.base_url &&
        savedModel === payload.model &&
        (payload.api_key === "" ? !savedHasKey : payload.api_key ? savedHasKey : true);
      const verifiedSaved = exactPayloadVerified && serverMatchesPayload;
      if (verifiedSaved) {
        setChatModelVerified({
          serviceBaseUrl: activeServiceBase,
          provider: savedProvider,
          baseUrl: savedBase,
          model: savedModel,
          hasApiKey: savedHasKey,
          apiKeyMasked: updatedChat?.api_key_masked ?? "",
        });
      } else {
        setChatModelVerified(null);
      }
      applyChatFromServer(updatedChat, activeServiceBase);
      setDedicated(result.slots.filter(item => item.slot !== "chat").map(item => item.slot));
      const prevInfo = useAppStore.getState().serviceInfo;
      setServiceInfo({
        version: prevInfo?.version ?? "",
        authRequired: prevInfo?.authRequired ?? false,
        chatConfigured: true,
      });
      setChatFeedback({
        kind: "success",
        text: (
          payload.api_key === ""
            ? `对话模型已保存（${payload.model} · 无密钥模式）。`
            : payload.api_key
              ? `对话模型与新密钥已保存（${payload.model}），密钥仅存于本机后端。`
              : `对话模型已保存（${payload.model}），继续保留该地址下已存密钥。`
        ) + (catalog ? " 能力关联已保存。" : "") + (verifiedSaved ? " 文字连接已验证。" : " 尚未验证文字连接。"),
      });
    } catch (issue) {
      if (!mountedRef.current || opEpoch !== chatOpEpochRef.current || svcEpoch !== serviceEpochRef.current) return;
      setChatFeedback({ kind: "error", text: issue instanceof Error ? issue.message : "对话模型配置保存失败。" });
    } finally {
      if (mountedRef.current) setChatSaving(false);
    }
  }

  function updateOtherProvider(
    slot: OtherSlot,
    field: keyof Omit<ProviderDraft, "slot" | "api_key_masked" | "has_api_key">,
    value: string
  ): void {
    setOtherProviders(current => current.map(row => row.slot === slot ? { ...row, [field]: value } : row));
  }

  async function saveOtherProviders(): Promise<void> {
    if (chatDisabled || otherBusy) return;
    const configured = otherProviders.filter(row => row.provider.trim());
    if (!configured.length) {
      setMessage({ kind: "error", text: "请至少填写一个其他能力槽位的服务商，再保存。" });
      return;
    }
    const svcEpoch = serviceEpochRef.current;
    setOtherBusy(true);
    setMessage(null);
    try {
      const result = await api.put<{ slots: ProviderConfig[] }>("/api/v1/config/providers", {
        slots: configured.map(row => ({
          slot: row.slot,
          provider: row.provider.trim(),
          base_url: row.base_url.trim(),
          model: row.model.trim(),
          ...(row.api_key.trim() ? { api_key: row.api_key.trim() } : {}),
        })),
      });
      if (!mountedRef.current || svcEpoch !== serviceEpochRef.current) return;
      applyOtherSlotsFromServer(result.slots ?? []);
      setMessage({ kind: "success", text: "其他能力槽位已保存，对话模型配置未受影响。" });
    } catch (issue) {
      if (!mountedRef.current || svcEpoch !== serviceEpochRef.current) return;
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "其他能力槽位未能保存" });
    } finally {
      if (mountedRef.current) setOtherBusy(false);
    }
  }

  async function uploadAvatar(event: ChangeEvent<HTMLInputElement>): Promise<void> {
    const file = event.target.files?.[0];
    if (!file) return;
    const name = avatarName.trim() || file.name.replace(/\.(vrm|zip)$/i, "");
    setMessage(null);
    try {
      const asset = await api.uploadAvatar(file, name);
      setAvatars(current => [...current, asset]);
      setEditingAssetId(asset.id);
      setAvatarName("");
      setMessage({ kind: "success", text: `${asset.name} 已加入形象库。` });
    } catch (issue) {
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "形象导入失败，请检查 VRM 或 Live2D ZIP 文件。" });
    } finally {
      event.target.value = "";
    }
  }

  async function assignAvatar(asset: AvatarAsset): Promise<void> {
    if (!activePersona) {
      setMessage({ kind: "error", text: "请先选择一位影伴，再分配形象。" });
      return;
    }
    try {
      const updated = await api.patch<Persona>(`/api/v1/personas/${encodeURIComponent(activePersona.id)}`, {
        avatar_asset_id: asset.id,
      });
      setPersonas(personas.map(persona => persona.id === updated.id ? updated : persona));
      selectPersona(updated.id);
      setMessage({ kind: "success", text: `${asset.name} 已分配给 ${updated.name}。` });
    } catch (issue) {
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "形象分配失败" });
    }
  }

  async function saveExpressionMap(): Promise<void> {
    if (!editableAvatar) return;
    try {
      const expressionMap = JSON.parse(expressionText) as Record<string, string>;
      await api.patch<AvatarAsset>(`/api/v1/avatars/${encodeURIComponent(editableAvatar.id)}`, {
        expression_map: expressionMap,
      });
      setAvatars(current => current.map(asset => asset.id === editableAvatar.id ? { ...asset, expression_map: expressionMap } : asset));
      setMessage({ kind: "success", text: "表情映射已保存。" });
    } catch (issue) {
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "表情映射必须是有效 JSON" });
    }
  }

  async function deleteAvatar(asset: AvatarAsset): Promise<void> {
    if (asset.is_builtin) return;
    try {
      await api.delete(`/api/v1/avatars/${encodeURIComponent(asset.id)}`);
      setAvatars(current => current.filter(item => item.id !== asset.id));
      if (editingAssetId === asset.id) setEditingAssetId(null);
      const result = await api.get<Persona[]>("/api/v1/personas");
      setPersonas(result);
      setMessage({ kind: "success", text: `${asset.name} 已删除。使用它的影伴已恢复内置形象。` });
    } catch (issue) {
      setMessage({ kind: "error", text: issue instanceof Error ? issue.message : "自定义形象未能删除" });
    }
  }

  const servicePill = serviceStatus === "connected"
    ? { cls: "ok", text: storedBaseUrl ? "服务已连接 · 自定义" : "服务已连接 · 同源" }
    : serviceStatus === "checking"
      ? { cls: "warn", text: "检查影伴服务…" }
      : { cls: "error", text: "影伴服务未连接" };

  const modelPill = chatVerifyStatus === "testing"
    ? { cls: "warn", text: "模型测试中…" }
    : isSavedConfigVerified
      ? { cls: "ok", text: "模型已验证" }
      : isDraftTestedOnly
        ? { cls: "warn", text: "草稿已测试（未保存）" }
        : chatVerifyStatus === "error"
          ? { cls: "error", text: "模型测试未通过" }
          : savedChat.configured
            ? { cls: "warn", text: "已保存 · 未验证" }
            : { cls: "", text: "未配置对话模型" };

  const chatBusy = chatVerifyStatus === "testing" || chatSaving;
  const chatDisabled = !canSubmitChatActions({
    serviceStatus,
    configLoaded: serviceConfigLoaded,
    serviceBusy,
    chatBusy,
  });
  const serviceControlsDisabled = serviceBusy || chatBusy;

  return (
    <div className="page-content settings-page">
      <header className="page-heading">
        <div>
          <h1>把影伴，调成你习惯的样子</h1>
          <p>先配置对话模型接口，再按需调整本机影伴服务、其他能力槽位与内置形象。</p>
        </div>
        <div className="page-heading-mark">
          <WandSparkles size={20} />
          <span>配置中心</span>
        </div>
      </header>

      {message && (
        <div className={message.kind === "error" ? "notice notice-error" : "notice notice-success"} role={message.kind === "error" ? "alert" : "status"}>
          <span>{message.text}</span>
          <button onClick={() => setMessage(null)} aria-label="关闭提示"><X size={14} /></button>
        </div>
      )}

      <div className="settings-layout">
        <main className="settings-main">
          {/* Status overview: clearly separates CineCompanion service vs Chat Model verification */}
          <div className="settings-status-strip" aria-label="连接与模型状态总览">
            <div className="status-card">
              <div className="status-card-main">
                <span className="status-card-icon"><Server size={16} /></span>
                <div className="status-card-copy">
                  <small>影伴后端服务（非模型地址）</small>
                  <strong>{storedBaseUrl ? storedBaseUrl : "当前同源服务"}</strong>
                </div>
              </div>
              <span className={`status-pill ${servicePill.cls}`}>{servicePill.text}</span>
            </div>

            <div className="status-card">
              <div className="status-card-main">
                <span className="status-card-icon"><Bot size={16} /></span>
                <div className="status-card-copy">
                  <small>对话模型网关</small>
                  <strong>
                    {isSavedConfigVerified
                      ? (verifiedModelLabel || chatModelVerified?.model || chatDraft.model)
                      : isDraftTestedOnly
                        ? `${verifiedModelLabel || chatDraft.model}（未保存）`
                        : savedChat.configured
                          ? savedChat.model
                          : "尚未配置对话模型"}
                  </strong>
                </div>
              </div>
              <span className={`status-pill ${modelPill.cls}`}>{modelPill.text}</span>
            </div>
          </div>
          <WebHTVIntegration
            serviceBaseUrl={storedBaseUrl}
            serviceConnected={serviceStatus === "connected" && !serviceBusy}
            authRequired={serviceInfo?.authRequired ?? false}
            onTestConnection={async () => {
              const result = await api.get<{ auth_required: boolean }>("/api/v1/health");
              const roles = await api.get<Persona[]>("/api/v1/personas");
              return { authRequired: result.auth_required, personaNames: roles.map(role => role.name) };
            }}
          />

          {/* 1. Primary Dedicated Chat Model Card */}
          <section className="settings-section panel chat-model-card" aria-labelledby="chat-model-heading">
            <div className="section-title-row">
              <div>
                <h2 id="chat-model-heading"><Bot size={18} />对话模型（OpenAI 兼容）</h2>
                <p>填写大模型网关地址、模型 ID 与模型 API Key；大模型配置只填在这里，与影伴服务地址完全分开。</p>
              </div>
              <div className="section-badges">
                <span className="role-tag">默认 OpenAI 兼容</span>
                <span className={`status-pill ${modelPill.cls}`}>{modelPill.text}</span>
              </div>
            </div>

            <form className="chat-model-form" onSubmit={event => void saveChatModel(event)}>
              <div className="chat-model-grid">
                <label>
                  接口协议 / 服务商
                  <input
                    list="chat-provider-presets"
                    value={chatDraft.provider}
                    onChange={event => updateChatDraft({ provider: event.target.value })}
                    placeholder="openai（OpenAI 兼容）"
                    disabled={chatDisabled}
                  />
                  <datalist id="chat-provider-presets">
                    <option value="openai">openai（OpenAI 兼容协议 · 推荐）</option>
                  </datalist>
                  <span className="field-hint">默认使用 openai（OpenAI 兼容 /v1/chat/completions 协议），请勿填写非 OpenAI 原生接口地址。</span>
                </label>

                <label>
                  模型 ID
                  <input
                    value={chatDraft.model}
                    onChange={event => updateChatDraft({ model: event.target.value })}
                    placeholder="例如 gpt-4o-mini、qwen2.5 或网关模型名"
                    disabled={chatDisabled}
                  />
                </label>

                <label className="field-wide">
                  模型接口地址（Base URL）
                  <input
                    value={chatDraft.base_url}
                    onChange={event => updateChatDraft({ base_url: event.target.value })}
                    placeholder="例如 http://127.0.0.1:8080/v1 或 https://api.openai.com/v1"
                    disabled={chatDisabled}
                  />
                  {chatDraft.base_url.trim() ? (
                    normalizedPreview.ok ? (
                      <span className="field-hint preview">规范化提交地址：{normalizedPreview.value}</span>
                    ) : (
                      <span className="field-hint error">{normalizedPreview.error}</span>
                    )
                  ) : (
                    <span className="field-hint">
                      支持仅填主机+端口（自动补 /v1）、已含 /v1、末尾斜杠或完整 /chat/completions；自定义路径前缀原样保留；禁止含账号、查询参数或 # 片段。
                    </span>
                  )}
                </label>

                <label className="field-wide">
                  模型 API Key（只用于大模型网关，不写入浏览器本地存储）
                  <input
                    type="password"
                    value={chatDraft.api_key}
                    onChange={event => updateChatDraft({ api_key: event.target.value, clear_api_key: false })}
                    placeholder={
                      chatDraft.clear_api_key
                        ? "已选择无密钥 / 清空已存密钥"
                        : targetChangedWithSavedKey
                          ? "地址已更换：请输入新地址的 API Key，或勾选下方无密钥"
                          : savedChat.has_api_key
                            ? `已保存密钥（${savedChat.api_key_masked || "已脱敏"}），留空则继续保留`
                            : "可选；若本机或内网网关无需密钥可直接留空"
                    }
                    autoComplete="new-password"
                    disabled={chatDisabled || chatDraft.clear_api_key}
                  />
                  <div className="key-options-row">
                    <label className="checkbox-inline">
                      <input
                        type="checkbox"
                        checked={chatDraft.clear_api_key}
                        onChange={event =>
                          updateChatDraft({
                            clear_api_key: event.target.checked,
                            api_key: event.target.checked ? "" : chatDraft.api_key,
                          })
                        }
                        disabled={chatDisabled}
                      />
                      <span>此地址无需密钥（清空已存密钥）</span>
                    </label>
                    {savedChat.has_api_key && (
                      <span className="key-saved-chip">
                        <KeyRound size={12} />
                        已存密钥：{savedChat.api_key_masked || "已配置"}
                      </span>
                    )}
                  </div>
                </label>
              </div>

              {targetChangedWithSavedKey && !chatDraft.api_key.trim() && !chatDraft.clear_api_key && (
                <div className="inline-callout" role="note">
                  <AlertTriangle size={15} />
                  <span>
                    检测到模型接口地址已更换。为防止密钥泄露到其他网关，测试与保存都不会自动沿用旧密钥；请重新输入新地址的 API Key，或勾选「此地址无需密钥（清空已存密钥）」。
                  </span>
                </div>
              )}

              {serviceConfigLoaded && !catalog ? (
                <p className="field-hint">当前影伴服务版本不支持模型关联，请升级服务或使用下方独立槽位。</p>
              ) : (
                <ModelCapabilities
                  target={chatDraft} catalog={catalog ?? {}} value={association} dedicated={dedicated}
                  disabled={chatDisabled || otherBusy}
                  onChange={next => { setAssociation(next); setChatFeedback(null); }}
                />
              )}

              {chatFeedback && (
                <div
                  className={`inline-callout ${chatFeedback.kind === "success" ? "success" : "error"}`}
                  role={chatFeedback.kind === "error" ? "alert" : "status"}
                >
                  {chatFeedback.kind === "success" ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}
                  <span>{chatFeedback.text}</span>
                </div>
              )}

              <div className="chat-model-actions">
                <span className="field-hint">
                  「测试连接」仅发送极短无隐私的文字请求，不发送图片、录音或聊天历史，也不保存关联。
                </span>
                <div className="action-buttons">
                  <button
                    type="button"
                    className="button button-secondary"
                    onClick={() => void testChatModel()}
                    disabled={chatDisabled || chatVerifyStatus === "testing" || chatSaving}
                  >
                    <FlaskConical size={15} />
                    {chatVerifyStatus === "testing" ? "测试中…" : "测试连接"}
                  </button>
                  <button
                    type="submit"
                    className="button button-primary"
                    disabled={chatDisabled || otherBusy || (!!catalog && !canSaveAssociation(association, chatDraft))}
                  >
                    <Save size={15} />
                    {chatSaving ? "保存中…" : "保存对话模型"}
                  </button>
                </div>
              </div>
            </form>
          </section>

          {/* 2. Separate CineCompanion Service & Auth Card */}
          <section className="settings-section panel service-card" aria-labelledby="service-gate-heading">
            <div className="section-title-row">
              <div>
                <h2 id="service-gate-heading"><ShieldCheck size={18} />影伴服务与鉴权</h2>
                <p>连接影伴后端本身（默认同源，一般无需修改）。大模型接口地址与 API Key 请填在上方「对话模型」，不要填在这里。</p>
              </div>
              <div className="section-badges">
                <span className="role-tag neutral">非模型地址</span>
                <span className={`status-pill ${servicePill.cls}`}>{servicePill.text}</span>
              </div>
            </div>

            <div className="service-active-bar">
              <span>
                当前生效：<code>{storedBaseUrl || "同源服务（推荐）"}</code>
                {serviceStatus === "connected" && serviceInfo ? ` · v${serviceInfo.version} · ${serviceInfo.authRequired ? "Token 鉴权" : "本机免密"}` : ""}
              </span>
              <button
                type="button"
                className="text-button"
                onClick={() => void restoreSameOrigin()}
                disabled={serviceControlsDisabled}
              >
                恢复同源
              </button>
            </div>

            <form onSubmit={event => void verifyAndSaveService(event)}>
              <div className="service-form-grid">
                <label>
                  影伴服务地址（留空 = 同源，非模型地址）
                  <input
                    value={serviceBaseInput}
                    onChange={event => handleServiceBaseUrlChange(event.target.value)}
                    placeholder="留空使用同源（推荐），不要填写大模型地址"
                    disabled={serviceControlsDisabled}
                  />
                </label>
                <label>
                  影伴访问 Token（非模型 API Key）
                  <input
                    type="password"
                    value={serviceTokenInput}
                    onChange={event => handleServiceTokenChange(event.target.value)}
                    placeholder="仅影伴后端开启鉴权时填写，不是大模型 API Key"
                    autoComplete="off"
                    disabled={serviceControlsDisabled}
                  />
                </label>
              </div>

              {serviceDraftChangedHost && (
                <div className="inline-callout info" role="note">
                  <AlertTriangle size={15} />
                  <span>
                    已修改影伴服务地址：验证时会先匿名确认目标确为影伴服务，不会自动转发旧 Token；验证失败不会影响当前已保存的可用连接。
                  </span>
                </div>
              )}

              {serviceFeedback && (
                <div
                  className={`inline-callout ${serviceFeedback.kind === "success" ? "success" : "error"}`}
                  role={serviceFeedback.kind === "error" ? "alert" : "status"}
                >
                  {serviceFeedback.kind === "success" ? <CheckCircle2 size={15} /> : <AlertTriangle size={15} />}
                  <span>{serviceFeedback.text}</span>
                </div>
              )}

              <div className="service-form-actions">
                <button
                  type="button"
                  className="button button-secondary"
                  onClick={() => void restoreSameOrigin()}
                  disabled={serviceControlsDisabled}
                >
                  <RotateCcw size={14} />
                  恢复同源
                </button>
                <button type="submit" className="button button-secondary" disabled={serviceControlsDisabled}>
                  <Check size={15} />
                  {serviceBusy ? "正在验证…" : "验证并保存服务"}
                </button>
              </div>
            </form>
          </section>

          {/* 3. Other Capability Slots (chat excluded to avoid duplicate forms) */}
          <section className="settings-section panel providers-section" aria-labelledby="other-slots-heading">
            <div className="section-title-row">
              <div>
                <h2 id="other-slots-heading"><Cloud size={18} />其他能力槽位</h2>
                <p>仅在需要单独的服务时填写。独立配置优先于上方的模型关联，留空密钥会保留已有值。TMDB、豆瓣不参与关联。</p>
              </div>
              <button
                type="button"
                className="icon-button"
                onClick={() => void loadSettingsData(serviceEpochRef.current, useAppStore.getState().baseUrl)}
                aria-label="刷新服务配置"
                disabled={serviceStatus !== "connected" || serviceBusy || chatBusy}
              >
                <RefreshCw size={15} />
              </button>
            </div>
            <div className="provider-table-wrap">
              <table className="provider-table">
                <thead>
                  <tr>
                    <th>能力</th>
                    <th>服务商</th>
                    <th>Base URL</th>
                    <th>模型</th>
                    <th>API Key</th>
                  </tr>
                </thead>
                <tbody>
                  {otherProviders.map(row => (
                    <tr key={row.slot}>
                      <th scope="row"><span className="slot-dot" />{otherSlotNames[row.slot]}</th>
                      <td>
                        <input
                          value={row.provider}
                          onChange={event => updateOtherProvider(row.slot, "provider", event.target.value)}
                          placeholder="provider id"
                        />
                      </td>
                      <td>
                        <input
                          value={row.base_url}
                          onChange={event => updateOtherProvider(row.slot, "base_url", event.target.value)}
                          placeholder="默认端点"
                        />
                      </td>
                      <td>
                        <input
                          value={row.model}
                          onChange={event => updateOtherProvider(row.slot, "model", event.target.value)}
                          placeholder="模型名称"
                        />
                      </td>
                      <td>
                        <input
                          type="password"
                          value={row.api_key}
                          onChange={event => updateOtherProvider(row.slot, "api_key", event.target.value)}
                          placeholder={row.has_api_key ? row.api_key_masked : "可选"}
                          autoComplete="new-password"
                        />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="table-footer">
              <span><KeyRound size={14} />服务端只返回脱敏后的密钥提示；保存此处不会覆盖对话模型。</span>
              <button
                type="button"
                className="button button-secondary"
                onClick={() => void saveOtherProviders()}
                disabled={otherBusy || chatDisabled}
              >
                <Save size={15} />
                {otherBusy ? "保存中…" : "保存其他槽位"}
              </button>
            </div>
          </section>
          <LocalAiPanel
            serviceConnected={serviceStatus === "connected" && !serviceBusy}
            onActivated={() => void loadSettingsData(serviceEpochRef.current, storedBaseUrl)}
          />
          <McpSettingsPanel serviceConnected={serviceStatus === "connected" && !serviceBusy} />
        </main>

        <aside className="settings-side">
          <section className="settings-section panel avatar-manager">
            <div className="section-title-row">
              <div>
                <h2><UserRound size={18} />形象管理</h2>
                <p>{activePersona ? `当前影伴：${activePersona.name}` : "连接后选择一位影伴分配形象"}</p>
              </div>
            </div>

            {personas.length > 0 && (
              <div className="persona-assign-picker">
                <label>
                  为哪位影伴分配形象
                  <select
                    value={activePersonaId ?? ""}
                    onChange={event => selectPersona(event.target.value)}
                    aria-label="选择要分配形象的影伴"
                  >
                    {personas.map(persona => (
                      <option key={persona.id} value={persona.id}>
                        {persona.name}{persona.tagline ? ` · ${persona.tagline}` : ""}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            )}

            <label className="upload-drop">
              <input type="file" accept=".vrm,.zip" onChange={event => void uploadAvatar(event)} />
              <span className="upload-icon"><Upload size={18} /></span>
              <strong>导入自定义形象</strong>
              <small>VRM 文件或 Live2D ZIP · 存储在本机服务</small>
              <span className="upload-meta">选择文件</span>
            </label>

            <label className="avatar-name-input">
              形象名称
              <input value={avatarName} onChange={event => setAvatarName(event.target.value)} placeholder="留空时使用文件名" />
            </label>

            <div className="avatar-list">
              {avatars.length ? (
                avatars.map(asset => {
                  const meta = describeAvatarAsset(asset);
                  const usedBy = personas.filter(persona => persona.avatar_asset_id === asset.id);
                  const isAssignedToActive = activePersona?.avatar_asset_id === asset.id;
                  return (
                    <article className={`avatar-row ${isAssignedToActive ? "assigned" : ""}`} key={asset.id}>
                      <div className="avatar-icon">
                        {asset.is_builtin ? meta.shortTag : asset.format === "vrm" ? "3D" : asset.format === "live2d" ? "2D" : <Sparkles size={14} />}
                      </div>
                      <div className="avatar-meta">
                        <div className="avatar-title-row">
                          <strong>{asset.name}</strong>
                          <span className={`avatar-badge ${asset.is_builtin ? "builtin" : "custom"}`}>{meta.badge}</span>
                        </div>
                        <small>{meta.subtitle}</small>
                        {usedBy.length > 0 && (
                          <span className="avatar-usage">正在使用：{usedBy.map(item => item.name).join("、")}</span>
                        )}
                      </div>
                      <button
                        type="button"
                        className="text-button"
                        onClick={() => void assignAvatar(asset)}
                        disabled={chatDisabled || !activePersona}
                      >
                        {isAssignedToActive ? "已使用" : "分配"}
                      </button>
                      {!asset.is_builtin && (
                        <button
                          type="button"
                          className="icon-button danger"
                          onClick={() => void deleteAvatar(asset)}
                          aria-label={`删除 ${asset.name}`}
                        >
                          <Trash2 size={14} />
                        </button>
                      )}
                    </article>
                  );
                })
              ) : (
                <div className="empty-state mini-empty">
                  <UserRound size={18} />
                  <p>连接影伴服务后载入内置与自定义形象库。</p>
                </div>
              )}
            </div>
          </section>

          <section className="settings-section panel expression-editor">
            <div className="section-title-row">
              <div>
                <h2>表情映射</h2>
                <p>{editableAvatar ? editableAvatar.name : "选择一个自定义形象来编辑"}</p>
              </div>
            </div>
            <select
              value={editingAssetId ?? ""}
              onChange={event => setEditingAssetId(event.target.value || null)}
              aria-label="选择形象"
            >
              <option value="">选择形象</option>
              {avatars.filter(asset => !asset.is_builtin).map(asset => (
                <option key={asset.id} value={asset.id}>{asset.name}</option>
              ))}
            </select>
            <textarea
              value={expressionText}
              onChange={event => setExpressionText(event.target.value)}
              rows={7}
              spellCheck={false}
              aria-label="表情映射 JSON"
              disabled={!editableAvatar}
            />
            <div className="expression-footer">
              <span>标准情绪对应模型表情名称</span>
              <button type="button" className="button button-secondary" onClick={() => void saveExpressionMap()} disabled={!editableAvatar}>
                <Save size={14} />
                保存映射
              </button>
            </div>
          </section>
        </aside>
      </div>

      <footer className="settings-footnote">
        <span>接口均由本地 CineCompanion 服务处理</span>
        <span>模型密钥仅保存在本机后端 · 不加载远程形象或字体资源</span>
      </footer>
    </div>
  );
}

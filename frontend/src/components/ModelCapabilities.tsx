import {
  canSaveAssociation, isLoopbackGateway, linkSlots, modelTarget, setVisionConsent, toggleSlot,
  type CapabilityCatalog, type LinkSlot, type ModelAssociation, type ModelTarget,
} from "../api/modelAssociation";

const labels = {
  vision: "视觉", memory: "记忆", embedding: "向量", tts: "语音合成", stt: "语音识别",
  chat: "对话", tools: "工具调用", thinking: "思考",
};
const uses: Record<LinkSlot, string> = {
  vision: "读取影片画面和硬字幕",
  memory: "整理聊天和观影记忆",
  embedding: "将文本转为检索向量",
  tts: "将回复合成为语音",
  stt: "将录音转为文字",
};

interface Props {
  target: ModelTarget;
  catalog: CapabilityCatalog;
  value: ModelAssociation;
  dedicated: string[];
  disabled: boolean;
  onChange: (value: ModelAssociation) => void;
}

export function ModelCapabilities({ target, catalog, value, dedicated, disabled, onChange }: Props) {
  const current = modelTarget(target);
  const hints = Object.hasOwn(catalog, current.model) ? catalog[current.model] : undefined;
  const local = isLoopbackGateway(current.base_url);
  const vision = value.slots.includes("vision");
  const audio = value.slots.includes("stt") || value.slots.includes("tts");
  const ready = Boolean(current.model && current.base_url);

  return (
    <fieldset className="model-capabilities" disabled={disabled}>
      <legend>模型能力与关联</legend>
      <div className="cap-summary" aria-live="polite">
        {hints ? (
          <>
            <span>目录参考</span>
            {Object.entries(labels).filter(([id]) => hints.includes(id)).map(([id, label]) => (
              <span key={id} className="role-tag">{label}</span>
            ))}
          </>
        ) : current.model ? "能力未验证，请按服务商说明手动选择。" : "填写模型 ID 后显示目录中的能力。"}
      </div>
      <p className="field-hint">仅勾选当前接口支持的能力。保存后共用对话模型和密钥，更换服务商、地址或模型需重新选择。</p>
      <div className="cap-choices">
        {linkSlots.map(slot => {
          const selected = value.slots.includes(slot);
          const separate = dedicated.includes(slot);
          const incompatible = (slot === "tts" || slot === "stt") && current.provider !== "openai";
          return (
            <label key={slot} className="cap-choice">
              <input type="checkbox" checked={selected} disabled={!selected && (!ready || separate || incompatible)}
                onChange={() => onChange(toggleSlot(value, slot))} />
              <span>同时用于{labels[slot]}
                <small>{separate ? (selected ? "独立配置优先，取消勾选可移除备用关联" : "独立配置优先")
                  : incompatible ? "需要 openai 兼容音频接口" : uses[slot]}</small>
              </span>
            </label>
          );
        })}
      </div>
      {ready && (vision || audio) && (
        <div className={`cap-destination${local ? "" : " remote"}`}>
          <div>{local ? "本机环回接口" : vision ? "陪看时，影片帧会发送到" : "语音服务地址"} <bdi>{current.base_url}</bdi></div>
          {audio && <div>请确认同一模型支持所选音频接口。{value.slots.includes("stt") && "语音识别会发送录音。"}{value.slots.includes("tts") && "语音合成会发送回复文本。"}</div>}
          {vision && !local && (
            <label className="checkbox-inline">
              <input type="checkbox" required checked={canSaveAssociation(value, current)}
                onChange={event => onChange(setVisionConsent(value, current, event.target.checked))} />
              <span>允许将影片帧发送到上述服务的 <bdi>{current.model}</bdi> 模型</span>
            </label>
          )}
        </div>
      )}
    </fieldset>
  );
}

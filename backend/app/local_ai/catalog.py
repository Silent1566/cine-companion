"""Curated tiered catalog for local small LLMs (Qwen3.5 / Qwen4) and offline Chinese voice models."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal

LocalModelKind = Literal["llm", "tts", "stt"]
LocalTierLevel = Literal["ultra_light", "best_value", "balanced", "flagship"]


@dataclass(frozen=True)
class LocalModelSpec:
    id: str
    name: str
    kind: LocalModelKind
    tier: LocalTierLevel
    tier_label: str
    engine: Literal["ollama", "sherpa_onnx"]
    model_tag: str
    size_mb: int
    min_ram_gb: int
    min_vram_gb: int
    recommended_default: bool = False
    capabilities: tuple[str, ...] = ()
    summary: str = ""
    hardware_note: str = ""
    download_url: str = ""
    archive_root: str = ""
    default_voice: str = ""
    voices: tuple[dict[str, str], ...] = field(default_factory=tuple)

    def to_dict(self) -> dict:
        data = asdict(self)
        data["capabilities"] = list(self.capabilities)
        data["voices"] = list(self.voices)
        return data


LOCAL_MODEL_CATALOG: tuple[LocalModelSpec, ...] = (
    # --- LLM tiers (Ollama OpenAI-compatible local runtime) ---
    LocalModelSpec(
        id="qwen3.5-2b",
        name="Qwen3.5 2B（极轻低配档）",
        kind="llm",
        tier="ultra_light",
        tier_label="极轻低配",
        engine="ollama",
        model_tag="qwen3.5:2b",
        size_mb=1900,
        min_ram_gb=6,
        min_vram_gb=0,
        recommended_default=False,
        capabilities=("chat", "vision", "tools", "thinking"),
        summary="超轻量原生多模态中文小模型，无独立显卡、老电脑纯 CPU 也能流畅陪聊与发弹幕。",
        hardware_note="4GB+ 内存即可运行（纯 CPU 友好）",
    ),
    LocalModelSpec(
        id="qwen3.5-4b",
        name="Qwen3.5 4B（性价比首选 · 默认推荐）",
        kind="llm",
        tier="best_value",
        tier_label="性价比首选",
        engine="ollama",
        model_tag="qwen3.5:4b",
        size_mb=3400,
        min_ram_gb=8,
        min_vram_gb=4,
        recommended_default=True,
        capabilities=("chat", "vision", "tools", "thinking"),
        summary="现阶段低配机器综合能力最强的 4B 级中文全能模型，同时支持看画面、工具调用和深度思考，6GB 显存/8GB 内存轻松跑。",
        hardware_note="建议 6GB 显存或 8GB+ 内存（含 GTX 1060 / 集显笔记本）",
    ),
    LocalModelSpec(
        id="qwen3.5-9b",
        name="Qwen3.5 9B（高质均衡档）",
        kind="llm",
        tier="balanced",
        tier_label="高质均衡",
        engine="ollama",
        model_tag="qwen3.5:9b",
        size_mb=5800,
        min_ram_gb=16,
        min_vram_gb=8,
        recommended_default=False,
        capabilities=("chat", "vision", "tools", "thinking"),
        summary="10B 以下公认最强中文小模型，影评分析、多角色人设还原与长上下文记忆表现极佳。",
        hardware_note="建议 8GB+ 显存或 16GB+ 内存（6GB 显存可混合卸载到内存）",
    ),
    LocalModelSpec(
        id="qwen4-35b-a3b",
        name="Qwen4 35B-A3B（旗舰开源 MoE）",
        kind="llm",
        tier="flagship",
        tier_label="旗舰开源",
        engine="ollama",
        model_tag="qwen4:35b-a3b",
        size_mb=22500,
        min_ram_gb=32,
        min_vram_gb=24,
        recommended_default=False,
        capabilities=("chat", "vision", "tools", "thinking"),
        summary="阿里最新 Qwen4 开源旗舰 MoE（总参 35B，每次仅激活 3B，推理极快）；当前 Qwen4 开源仅发布 35B-A3B 规格，高内存/24GB 显存机器首选。",
        hardware_note="需 32GB+ 内存或 24GB 显存（约 22GB 磁盘空间）",
    ),
    # --- Offline Local Voice TTS tiers (sherpa-onnx CPU) ---
    LocalModelSpec(
        id="tts-melo-zh-en",
        name="MeloTTS 中英离线语音（极轻秒出）",
        kind="tts",
        tier="ultra_light",
        tier_label="极轻离线",
        engine="sherpa_onnx",
        model_tag="vits-melo-tts-zh_en",
        size_mb=165,
        min_ram_gb=4,
        min_vram_gb=0,
        recommended_default=False,
        capabilities=("offline", "zh-CN", "en-US", "cpu"),
        summary="纯离线中英混读语音模型，体积小、老电脑纯 CPU 毫秒级出声，彻底告别 Edge 限流。",
        hardware_note="纯 CPU 运行，占内存 <300MB",
        download_url="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/vits-melo-tts-zh_en.tar.bz2",
        archive_root="vits-melo-tts-zh_en",
        default_voice="0",
        voices=({"id": "0", "label": "默认中文女声"},),
    ),
    LocalModelSpec(
        id="tts-kokoro-v1.1",
        name="Kokoro v1.1 多音色离线语音（性价比默认推荐）",
        kind="tts",
        tier="best_value",
        tier_label="性价比首选",
        engine="sherpa_onnx",
        model_tag="kokoro-multi-lang-v1_1",
        size_mb=315,
        min_ram_gb=4,
        min_vram_gb=0,
        recommended_default=True,
        capabilities=("offline", "zh-CN", "en-US", "multi_speaker", "cpu"),
        summary="当前开源轻量级最自然的中英双语神经语音模型，内置多套男女声线，纯 CPU 离线运行媲美云端音质。",
        hardware_note="纯 CPU 运行，占内存 ~500MB",
        download_url="https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/kokoro-multi-lang-v1_1.tar.bz2",
        archive_root="kokoro-multi-lang-v1_1",
        default_voice="45",
        voices=(
            {"id": "45", "label": "温柔女声（小影推荐）"},
            {"id": "46", "label": "元气女声（栗子推荐）"},
            {"id": "50", "label": "沉稳男声（阿澈推荐）"},
        ),
    ),
    # --- Offline Local Voice STT tier (sherpa-onnx SenseVoice) ---
    LocalModelSpec(
        id="stt-sensevoice-int8",
        name="SenseVoice Small 离线语音识别（默认推荐）",
        kind="stt",
        tier="best_value",
        tier_label="性价比首选",
        engine="sherpa_onnx",
        model_tag="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
        size_mb=155,
        min_ram_gb=4,
        min_vram_gb=0,
        recommended_default=True,
        capabilities=("offline", "zh-CN", "en-US", "yue", "ja", "ko", "punctuation", "cpu"),
        summary="阿里 FunAudioLLM 开源多语种语音识别 int8 量化版，支持中/英/粤/日/韩自动标点，纯 CPU 识别速度极快。",
        hardware_note="纯 CPU 运行，占内存 ~350MB",
        download_url="https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2",
        archive_root="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17",
    ),
)

CATALOG_BY_ID: dict[str, LocalModelSpec] = {item.id: item for item in LOCAL_MODEL_CATALOG}


def recommend_llm_tier(ram_gb: float, vram_gb: float) -> str:
    """Choose the best cost-performance local LLM tier for detected hardware."""
    if vram_gb >= 22 or (ram_gb >= 48 and vram_gb >= 12):
        return "qwen4-35b-a3b"
    if vram_gb >= 8 or ram_gb >= 24:
        return "qwen3.5-4b" if vram_gb < 8 else "qwen3.5-9b"
    if ram_gb >= 8 or vram_gb >= 4:
        return "qwen3.5-4b"
    return "qwen3.5-2b"

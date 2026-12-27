"""Offline hints are not grants. Only a saved, matching association authorizes reuse."""

from ipaddress import ip_address
from typing import Literal, get_args
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field

from app.local_ai.catalog import LOCAL_MODEL_CATALOG

LinkSlot = Literal["vision", "memory", "embedding", "tts", "stt"]
LINK_SLOTS = get_args(LinkSlot)
ASSOCIATION_KEY = "_cine_association"

# Exact IDs only. Proxies and custom deployments may expose fewer capabilities.
CAPABILITY_CATALOG = {
    **{name: list(spec.capabilities) for spec in LOCAL_MODEL_CATALOG if spec.kind == "llm"
       for name in (spec.id, spec.model_tag)},
    **{name: ["chat", "vision", "tools"] for name in (
        "gpt-4o", "gpt-4o-mini", "gpt-4.1", "gpt-4.1-mini", "gpt-4.1-nano",
    )},
}


def is_loopback(base_url: str) -> bool:
    host = urlsplit(base_url).hostname
    if host == "localhost":
        return True
    try:
        return ip_address(host).is_loopback
    except ValueError:
        return False


class ModelTarget(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: str
    base_url: str
    model: str


class ModelAssociation(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    slots: tuple[LinkSlot, ...] = Field(max_length=len(LINK_SLOTS))
    vision_consent: ModelTarget | None = None

    def check(self, target: ModelTarget) -> None:
        if len(self.slots) != len(set(self.slots)):
            raise ValueError("同一能力只能关联一次。")
        if self.slots and (not target.model.strip() or not target.base_url):
            raise ValueError("请先填写模型 ID 和接口地址。")
        if {"tts", "stt"}.intersection(self.slots) and target.provider != "openai":
            raise ValueError("复用语音能力需要 openai 协议和兼容的音频接口。")
        if "vision" in self.slots and not is_loopback(target.base_url):
            if self.vision_consent != target:
                raise ValueError("请确认允许将影片帧发送到当前模型和接口地址。")
        elif self.vision_consent is not None:
            raise ValueError("当前配置不应保留远程视觉授权。")

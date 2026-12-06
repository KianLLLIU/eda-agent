# -*- coding: utf-8 -*-
"""LLM 客户端（OpenAI 兼容接口）"""

from __future__ import annotations

import json
import re

import httpx

from .. import config


class LLMError(Exception):
    pass


class LLMClient:
    """多通道 chat.completions 客户端

    四级能力（按优先级）：
      1. WorkBuddy 云服务 keyless LLM（消耗账户积分，Hy4 flash 等）
      2. 自定义 API key（DeepSeek/OpenAI/通义/Ollama 等）
      3. 免费在线 LLM（BlockRun 托管开源模型，无需 key）
      4. 均不可用时抛出 LLMError，由上层降级到离线模板
    """

    def __init__(self, api_key=None, base_url=None, model=None, timeout=None):
        # 读动态配置：前端「设置」面板可在不重启的情况下切换模型 / Key / 通道
        s = config.llm_settings()
        self.api_key = api_key or s["api_key"]
        self.base_url = (base_url or s["base_url"]).rstrip("/")
        self.model = model or s["model"]
        self.timeout = timeout or s["timeout"]
        self.free_enabled = not s["no_free_llm"]
        self.free_base_url = s["free_base_url"]
        self.free_model = s["free_model"]
        # WorkBuddy keyless LLM（用户数据目录的 workbuddy.json，不进仓库）
        self.wb_enabled = bool(s["use_workbuddy"])
        self.wb_endpoint = s["workbuddy_endpoint"].rstrip("/")
        self.wb_key = s["workbuddy_key"]
        self.wb_model = s["workbuddy_model"]
        # WorkBuddy reasoning 模型生成完整设计 JSON 较慢，大板需求（10+ 芯片真实
        # 工程场景）单轮可接近 5 分钟；v2.9.2 抬到 280s 并配中途断流抢救重试。
        if self.wb_enabled:
            self.timeout = max(self.timeout, 280.0)

    @property
    def workbuddy_ready(self) -> bool:
        return self.wb_enabled and bool(self.wb_endpoint and self.wb_key)

    @property
    def available(self) -> bool:
        return self.workbuddy_ready or bool(self.api_key) or self.free_enabled

    @property
    def mode(self) -> str:
        """'workbuddy' / 'custom' / 'free' / 'none'"""
        if self.workbuddy_ready:
            return "workbuddy"
        if self.api_key:
            return "custom"
        if self.free_enabled:
            return "free"
        return "none"

    def chat(self, messages, temperature=0.2, json_mode=True, retries=2):
        """调用 chat.completions，返回文本内容。json_mode 时要求模型返回 JSON。

        v3.2：所有通道统一打点（调用数 / 失败数 / 耗时），/api/metrics 能看到
        「今天大模型调了几次、失败几次、平均多久」——否则线上慢到底慢在哪全靠猜。
        """
        import time as _t
        from .. import metrics as _m

        t0 = _t.time()
        try:
            if self.workbuddy_ready:
                out = self._chat_workbuddy(messages, temperature, json_mode)
            elif self.api_key:
                out = self._chat_custom(messages, temperature, json_mode)
            elif self.free_enabled:
                out = self._chat_free(messages, temperature, json_mode, retries)
            else:
                raise LLMError("未配置 LLM（可在「设置」中切换 WorkBuddy / 自定义 Key / 免费在线）")
        except Exception as e:  # noqa: BLE001
            _m.observe_llm(False, (_t.time() - t0) * 1000, "%s: %s" % (type(e).__name__, e))
            raise
        _m.observe_llm(True, (_t.time() - t0) * 1000)
        return out

    def chat_json(self, messages, temperature=0.1, retries=2, json_mode=True):
        """调用 LLM 并要求返回 JSON 文本。

        推理模型（gpt-oss 等）常把思维链写进 content，导致 extract_json 失败。
        两层保障：
          1. 响应解析时从 content / reasoning_content 中挑出真正可解析的 JSON（见 _message_text）；
          2. 仍失败时用「只输出 JSON」的强约束再重试一次，避免复杂需求白白降级到模板。
        """
        text = self.chat(messages, temperature=temperature, json_mode=True, retries=retries)
        try:
            extract_json(text)
            return text
        except LLMError:
            pass
        retry_messages = list(messages) + [{
            "role": "user",
            "content": (
                "STOP. Ignore your previous output. Reply with ONE raw JSON object only. "
                "No reasoning, no thinking, no markdown, no explanation. "
                "Your entire response must start with '{' and end with '}'."
            ),
        }]
        text2 = self.chat(retry_messages, temperature=0.0, json_mode=True, retries=0)
        try:
            extract_json(text2)
            return text2
        except LLMError:
            return text  # 交回上层 extract_json 抛原始错误并降级

    def _chat_workbuddy(self, messages, temperature, json_mode):
        """WorkBuddy 云服务 keyless LLM（消耗账户积分）。

        与自定义/免费通道不同：只支持 SSE 流式，鉴权头 x-wb-webapp-access-key。
        收集 content delta；reasoning_content 单独丢弃（Hy4 类推理模型思维链）。

        v2.9.2 真实工程压测修复（W03/W04/W08 在 14 芯片级联大板上 400s 断流、
        整板降级模板、点名芯片全丢）：
          1. 断流抢救 —— SSE 超时/截断时，已收内容若能解析出完整 JSON 直接返回
             （典型：JSON 已输出完但 [DONE]/chunked 收尾丢失）；
          2. 失败整轮重试一次 —— 大模型通道偶发尾部 502 / ReadTimeout，重试
             成功率显著高于降级；重试仍失败才抛 LLMError 交上层决策。
        """
        import json as _json
        url = self.wb_endpoint + "/.cloud/llm/chat/completions"
        payload = {
            "model": self.wb_model,
            "messages": messages,
            "stream": True,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {
            "Content-Type": "application/json",
            "User-Agent": "EDA-Agent/2.7",
            "x-wb-webapp-access-key": self.wb_key,
        }
        last_err: Exception | None = None
        for attempt in range(2):
            content_parts: list[str] = []
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    with client.stream("POST", url, json=payload, headers=headers) as resp:
                        if resp.status_code != 200:
                            body = resp.read().decode("utf-8", "ignore")[:300]
                            raise LLMError("WorkBuddy LLM HTTP %d: %s" % (resp.status_code, body))
                        for line in resp.iter_lines():
                            if not line or not line.startswith("data:"):
                                continue
                            data = line[5:].strip()
                            if data == "[DONE]":
                                break
                            try:
                                chunk = _json.loads(data)
                                delta = chunk.get("choices", [{}])[0].get("delta", {}) or {}
                                if delta.get("content"):
                                    content_parts.append(delta["content"])
                            except Exception:
                                continue
                text = "".join(content_parts)
                if not text:
                    raise LLMError("WorkBuddy LLM 返回为空")
                return text
            except httpx.HTTPError as e:
                # 断流抢救：已收片段能构成完整 JSON 就当有效响应
                partial = "".join(content_parts)
                if partial:
                    try:
                        extract_json(partial)
                        return partial
                    except LLMError:
                        pass
                last_err = e
            except LLMError as e:
                if "HTTP" in str(e) and attempt == 0:
                    last_err = e   # 502/503 等可重试
                    continue
                raise
        raise LLMError("WorkBuddy LLM 网络错误（重试 1 次仍失败）: %s" % last_err) from last_err

    def _chat_custom(self, messages, temperature, json_mode):
        payload = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }

        url = f"{self.base_url}/chat/completions"
        try:
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
        except httpx.HTTPStatusError as e:
            detail = e.response.text[:500]
            raise LLMError(f"LLM 请求失败 HTTP {e.response.status_code}: {detail}") from e
        except httpx.HTTPError as e:
            raise LLMError(f"LLM 网络错误: {e}") from e

        try:
            return _message_text(data["choices"][0]["message"], json_mode)
        except (KeyError, IndexError) as e:
            raise LLMError(f"LLM 响应格式异常: {data}") from e

    def _chat_free(self, messages, temperature, json_mode, retries):
        """免费在线 LLM（BlockRun，无需 key），带冷启动重试"""
        url = f"{self.free_base_url.rstrip('/')}/chat/completions"
        payload = {
            "model": self.free_model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json"}  # 无需 Authorization

        last_err = None
        for attempt in range(retries + 1):
            try:
                with httpx.Client(timeout=self.timeout) as client:
                    resp = client.post(url, json=payload, headers=headers)
                    resp.raise_for_status()
                    data = resp.json()
                return _message_text(data["choices"][0]["message"], json_mode)
            except (httpx.HTTPError, KeyError, IndexError, ValueError) as e:
                # 免费模型冷启动 / 容量饱和 / 网络抖动，重试一次
                last_err = e
                continue
        raise LLMError(f"免费在线 LLM 请求失败（已重试 {retries} 次）: {last_err}")


def extract_json(text: str):
    """从模型输出中稳健提取 JSON 对象（兼容被 ```json 包裹的情况）"""
    if not text:
        raise LLMError("模型返回为空")
    # 去掉 markdown 代码块
    text = re.sub(r"```(?:json)?", "", text).strip()
    # 截取第一个 { 到最后一个 }
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise LLMError("模型输出中未找到 JSON 对象")
    try:
        return json.loads(text[start:end + 1])
    except json.JSONDecodeError as e:
        raise LLMError(f"JSON 解析失败: {e}") from e


def _message_text(message: dict, prefer_json: bool) -> str:
    """从 chat.completions 的 message 中取文本。

    推理模型（如 gpt-oss）响应同时含 content（最终答案）与
    reasoning_content（思维链）。json_mode 下优先取真正能解析成 JSON 的字段，
    避免把整段英文思考当成设计 JSON 交给上游；非 json_mode（知识问答）
    保持原行为，只取 content。
    """
    content = message.get("content") or ""
    if not prefer_json:
        return content
    for key in ("content", "reasoning_content", "reasoning"):
        text = message.get(key)
        if not text or not isinstance(text, str):
            continue
        try:
            extract_json(text)
            return text
        except LLMError:
            continue
    # 都不行时退回 content，让上层 extract_json 给出明确错误并降级
    return content or message.get("reasoning_content") or ""

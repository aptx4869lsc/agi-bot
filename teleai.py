"""TeleAI (天翼 AI / 星辰) OpenAI-compatible client.

Base URL: https://api-maas.teleai.com.cn/v1   Key: console.teleai.com.cn -> 应用及 API Key
`chat_template_kwargs.enable_thinking=false` turns xing4.1's reasoning off; without it the
reasoning eats the whole max_tokens budget and content comes back empty (or the gateway 503s).
Every call records the provider's real `usage` row into the session file.
"""
import json
import time

import requests


def _vlog(kind, model, tag, msgs, secs, **kw):
    """模型调用账本：谁调、调了多久、烧了多少 token、输入输出摘要。"""
    try:
        import vlog
        last = msgs[-1].get("content") if msgs else ""
        vlog.llm({"kind": kind, "tag": tag or "", "model": model,
                  "secs": round(secs, 1),
                  "in_chars": sum(len(str(m.get("content") or "")) for m in msgs),
                  "sys_head": str((msgs[0] or {}).get("content") or "")[:200],
                  "in_head": str(last)[:700], **kw})
    except Exception:
        pass


def _normalize(msgs):
    """TeleAI 的接口要求 messages[0] 是 user，且 user/assistant 严格交替。

    system 提示折进第一条 user，相邻同角色合并；否则接口直接 1002 参数错误、
    返回空 choices，构建层只会看到"模型没回话"。
    """
    sys_parts, out = [], []
    for m in msgs:
        role = (m.get("role") or "user").lower()
        content = m.get("content")
        if not isinstance(content, str):
            try:
                content = json.dumps(content, ensure_ascii=False)
            except Exception:
                content = str(content)
        if role == "system":
            sys_parts.append(content)
            continue
        r = "assistant" if role == "assistant" else "user"
        if out and out[-1]["role"] == r:
            out[-1]["content"] += "\n\n" + content
        else:
            out.append({"role": r, "content": content})
    if sys_parts:
        head = "\n\n".join(sys_parts)
        if out and out[0]["role"] == "user":
            out[0]["content"] = head + "\n\n" + out[0]["content"]
        else:
            out.insert(0, {"role": "user", "content": head})
    if not out:
        out = [{"role": "user", "content": " "}]
    return out


class TeleAIError(RuntimeError):
    pass


class TeleAI:
    def __init__(self, cfg, session=None):
        self.base = cfg["base_url"].rstrip("/")
        self.key = cfg.get("api_key") or ""
        self.model = cfg.get("model") or "xing4.1-preview"
        self.fallback = cfg.get("fallback_models") or []
        self.temp = cfg.get("temperature", 0.3)
        self.max_tokens = cfg.get("max_tokens", 8192)
        self.timeout = cfg.get("timeout", 240)
        self.thinking = bool(cfg.get("enable_thinking", False))
        self.session = session
        self.calls = 0
        self.tokens = 0
        self.last_model = self.model
        self.render_assistant = None
        self.record_hook = None

    def available(self):
        return bool(self.key)

    def _post(self, model, messages, max_tokens, temperature):
        body = {"model": model, "messages": messages, "temperature": temperature,
                "max_tokens": max_tokens, "stream": False,
                "chat_template_kwargs": {"enable_thinking": self.thinking}}
        r = requests.post(f"{self.base}/chat/completions",
                          headers={"Authorization": f"Bearer {self.key}",
                                   "Content-Type": "application/json"},
                          json=body, timeout=self.timeout)
        if r.status_code >= 400:
            raise TeleAIError(f"HTTP {r.status_code}: {r.text[:300]}")
        try:
            data = r.json()
        except Exception:
            raise TeleAIError(f"non-json answer: {r.text[:200]}")
        if not isinstance(data, dict) or not data.get("choices"):
            raise TeleAIError(f"empty choices in response: {r.text[:200]}")
        if not isinstance(data["choices"][0], dict):
            raise TeleAIError(f"choices[0] is null: {r.text[:200]}")
        return data

    def chat(self, messages, max_tokens=None, temperature=None, json_mode=False, tag=""):
        if not self.key:
            raise TeleAIError("no TeleAI api key configured")
        msgs = list(messages)
        if json_mode:
            msgs = [{"role": "system",
                     "content": "You reply with exactly one JSON object and nothing else. "
                                "No markdown fences, no commentary."}] + msgs
        msgs = _normalize(msgs)
        mt = max_tokens or self.max_tokens
        models = [self.model] + [m for m in self.fallback if m != self.model]
        errors = []
        for model in models:
            for attempt in range(2):
                try:
                    _t0 = time.time()
                    data = self._post(model, msgs, mt, self.temp if temperature is None else temperature)
                    msg = (data.get("choices") or [{}])[0].get("message") or {}
                    text = (msg.get("content") or "").strip()
                    if not text:
                        raise TeleAIError("empty content")
                    if json_mode:
                        try:
                            json.loads(text)
                        except Exception as e:  # noqa: BLE001
                            raise TeleAIError(f"bad json from model: {e}") from e
                    u = data.get("usage") or {}
                    self.last_model = model
                    self.calls += 1
                    self.tokens += int(u.get("total_tokens") or 0)
                    try:
                        import tokacct as _ta
                        _ta.record(self.last_model, tag, u.get("total_tokens") or 0)
                    except Exception:
                        pass
                    if self.session and self.record_hook:
                        self.record_hook(self.session, msgs[-1].get("content"), text,
                                         {"prompt_tokens": u.get("prompt_tokens"),
                                          "completion_tokens": u.get("completion_tokens"),
                                          "total_tokens": u.get("total_tokens")}, model)
                        self.session.data["model"] = model
                    elif self.session:
                        last = msgs[-1].get("content")
                        self.session.add("user", last if isinstance(last, str) else json.dumps(last, ensure_ascii=False))
                        rec = self.render_assistant(text) if self.render_assistant else text
                        self.session.add("assistant", rec, usage={
                            "prompt_tokens": u.get("prompt_tokens"),
                            "completion_tokens": u.get("completion_tokens"),
                            "total_tokens": u.get("total_tokens")})
                        self.session.data["model"] = model
                    _vlog("ok", model, tag, msgs, time.time() - _t0,
                          attempts=attempt + 1, max_tokens=mt,
                          prompt_tokens=u.get("prompt_tokens"),
                          completion_tokens=u.get("completion_tokens"),
                          total_tokens=u.get("total_tokens"),
                          out_chars=len(text), out_head=text[:500])
                    return text
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{model}#{attempt}: {e}")
                    try:
                        _vlog("err", model, tag, msgs, time.time() - _t0,
                              attempt=attempt + 1, err=str(e)[:400])
                    except Exception:
                        pass
                    time.sleep(2 + attempt * 3)
        raise TeleAIError("; ".join(errors[-3:]))

    def json(self, messages, **kw):
        text = self.chat(messages, json_mode=True, **kw)
        t = text.strip()
        if t.startswith("```"):
            t = t.split("```", 2)[1]
            if t.startswith("json"):
                t = t[4:]
        s, e = t.find("{"), t.rfind("}")
        if s >= 0 and e > s:
            t = t[s:e + 1]
        return json.loads(t)

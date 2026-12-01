"""LLM client for the Nana server brain. Standard library only.

It uses the AI providers your Nana app already has (the app sends them to the server when you allow it, see the Brain card),
tried in priority order with fallback. Without synced providers it falls back to one provider from the environment:
LLM_TYPE (openai | anthropic | gemini, default openai), LLM_API_KEY, LLM_MODEL, LLM_BASE_URL (optional), LLM_MAX_TOKENS.
"""
import json
import os
import time
import urllib.error
import urllib.request

DEFAULT_BASE = {"openai": "https://api.openai.com/v1", "anthropic": "https://api.anthropic.com", "gemini": "https://generativelanguage.googleapis.com"}
TYPES = ("openai", "anthropic", "gemini")


class LLMError(Exception):
    pass


def http_json(method, url, headers, body, timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json", "User-Agent": "nana-brain/2"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")
    except Exception as e:
        return 0, str(e)


def merge(msgs):
    """Providers want alternating roles that start with the user."""
    out = []
    for role, text in msgs:
        role = "assistant" if role == "assistant" else "user"
        if out and out[-1][0] == role:
            out[-1][1] += "\n\n" + text
        else:
            out.append([role, text])
    while out and out[0][0] != "user":
        out.pop(0)
    return out


def normalize(raw):
    """Turn app provider JSON (or anything similar) into the server's own shape. Skips types the server cannot call."""
    out = []
    for p in raw if isinstance(raw, list) else []:
        if not isinstance(p, dict):
            continue
        t = str(p.get("type", "openai")).lower()
        if t not in TYPES or p.get("enabled", True) is False:
            continue
        model = str(p.get("model", "")).strip()
        if not model:
            continue
        base = str(p.get("baseUrl", "")).strip().rstrip("/") or DEFAULT_BASE[t]
        if not base.startswith("http"):
            continue
        out.append({
            "name": str(p.get("name", t))[:40], "type": t, "base": base, "key": str(p.get("apiKey", "")).strip(), "model": model,
            "priority": int(p.get("priority", 1) or 1), "tags": str(p.get("tags", "")).lower(),
            "timeout": max(10, min(int(p.get("timeoutSec", 30) or 30), 120)),
            "max_tokens": max(1024, min(int(p.get("maxTokens", 300) or 300), 8192)),
            "temperature": float(p.get("temperature", 0.8) or 0.8),
        })
    out.sort(key=lambda x: x["priority"])
    return out[:12]


class LLM:
    def __init__(self, b):
        self.b = b
        self.down = {}   # provider name -> time until it is skipped
        self.last = ""   # provider used last
        self.last_error = ""

    def env_provider(self):
        key = os.environ.get("LLM_API_KEY", "").strip()
        model = os.environ.get("LLM_MODEL", "").strip()
        t = os.environ.get("LLM_TYPE", "openai").strip().lower()
        if not (key and model and t in TYPES):
            return []
        base = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/") or DEFAULT_BASE[t]
        return [{"name": "server env", "type": t, "base": base, "key": key, "model": model, "priority": 99, "tags": "",
                 "timeout": 60, "max_tokens": int(os.environ.get("LLM_MAX_TOKENS", "1024")), "temperature": 0.7}]

    def providers(self):
        with self.b.lock:
            synced = list(self.b.db["meta"].get("providers", []))
        return synced + self.env_provider()

    @property
    def ready(self):
        return bool(self.providers())

    @property
    def model(self):
        p = self.providers()
        return p[0]["model"] if p else "none"

    def status(self):
        now = time.time()
        res = []
        for p in self.providers():
            res.append({"name": p["name"], "type": p["type"], "model": p["model"], "tags": p["tags"], "has_key": bool(p["key"]),
                        "cooling": self.down.get(p["name"], 0) > now})
        return res

    def chat(self, system, msgs, fast=False, min_tokens=0):
        """msgs: list of (role, text). Tries providers by priority, fast-tagged ones first for quick chat."""
        ps = [dict(p, max_tokens=max(p["max_tokens"], min_tokens)) for p in self.providers()]
        if not ps:
            raise LLMError("No AI provider yet. In the Nana app open Settings > Connected Apps > Brain server and share your providers, or set LLM_API_KEY and LLM_MODEL on the server.")
        if fast:
            ps.sort(key=lambda p: 0 if "fast" in p["tags"] else 1)
        now = time.time()
        live = [p for p in ps if self.down.get(p["name"], 0) <= now] or ps
        errors = []
        m = merge(msgs)
        for p in live:
            for attempt in range(2):
                code, body = self._call(p, system, m)
                if code == 200:
                    try:
                        text = self._parse(p, json.loads(body)).strip()
                        if text:
                            self.last = p["name"]
                            self.last_error = ""
                            return text
                        errors.append("%s: empty reply" % p["name"])
                    except Exception as e:
                        errors.append("%s: bad reply (%s)" % (p["name"], e))
                    break
                errors.append("%s: HTTP %s %s" % (p["name"], code, body[:120].replace("\n", " ")))
                if code not in (0, 429, 500, 502, 503, 529):
                    break
                time.sleep(1.5)
            self.down[p["name"]] = time.time() + 60
        self.last_error = "; ".join(errors)[:400]
        raise LLMError(self.last_error)

    def _call(self, p, system, m):
        t, base, mt = p["type"], p["base"], p["max_tokens"]
        if t == "anthropic":
            return http_json("POST", base + "/v1/messages", {"x-api-key": p["key"], "anthropic-version": "2023-06-01"},
                             {"model": p["model"], "max_tokens": mt, "system": system, "temperature": min(p["temperature"], 1.0),
                              "messages": [{"role": r, "content": x} for r, x in m]}, p["timeout"])
        if t == "gemini":
            return http_json("POST", "%s/v1beta/models/%s:generateContent" % (base, p["model"]), {"x-goog-api-key": p["key"]},
                             {"systemInstruction": {"parts": [{"text": system}]},
                              "contents": [{"role": "model" if r == "assistant" else "user", "parts": [{"text": x}]} for r, x in m],
                              "generationConfig": {"maxOutputTokens": mt, "temperature": p["temperature"]}}, p["timeout"])
        h = {"Authorization": "Bearer " + p["key"]} if p["key"] else {}
        return http_json("POST", base + "/chat/completions", h,
                         {"model": p["model"], "max_tokens": mt, "temperature": p["temperature"],
                          "messages": [{"role": "system", "content": system}] + [{"role": r, "content": x} for r, x in m]}, p["timeout"])

    def _parse(self, p, j):
        if p["type"] == "anthropic":
            return "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text")
        if p["type"] == "gemini":
            return "".join(x.get("text", "") for x in j["candidates"][0]["content"]["parts"])
        c = j["choices"][0]["message"]["content"]
        return c if isinstance(c, str) else "".join(x.get("text", "") for x in c)

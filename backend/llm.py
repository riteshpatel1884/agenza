"""
Model setup with automatic fallback.

Configure models and keys in .env (same format as before):

    GROQ_API_KEY_1=...            GROQ_MODEL_1=llama-3.3-70b-versatile
    GROQ_API_KEY_2=...            GEMINI_API_KEY=...
    GEMINI_MODEL_1=gemini-2.5-flash

Every (model, key) pair becomes one candidate. If a call fails, the next
candidate is tried. Two kinds of failure get special treatment:
  - rate limit (429): that key goes on a short cooldown, then comes back.
  - permanent (bad key, no access, unknown model): that candidate is switched off
    for the rest of the run and a clear message tells you to fix .env. Retrying
    can never fix these, it would only slow every request down.
The rest of the app only ever sees an object with .invoke(messages) and
.bind_tools(tools), like a normal chat model.
"""

import logging
import os
import re
import time

from key_pool import KeyPool, keys_from_env, looks_like_rate_limit

log = logging.getLogger(__name__)

# Order here = priority order when nothing is rate-limited.
PROVIDERS = {"groq": "GROQ", "gemini": "GEMINI", "mistral": "MISTRAL"}

_MODEL_VAR = re.compile(r"^([A-Z]+)_MODEL_(\d+)$")


def _make_client(provider: str, model: str, api_key: str):
    # Imported lazily so you only need the packages for providers you use.
    if provider == "groq":
        from langchain_groq import ChatGroq

        return ChatGroq(model=model, api_key=api_key, temperature=0.3)
    if provider == "gemini":
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=model, api_key=api_key, temperature=0.3)
    if provider == "mistral":
        from langchain_mistralai import ChatMistralAI

        return ChatMistralAI(model=model, api_key=api_key, temperature=0.3)
    raise ValueError(f"Unknown provider '{provider}'")


_PERMANENT_HINTS = (
    "invalid api key",
    "invalid_api_key",
    "api key not valid",
    "model_not_found",
    "does not exist or you do not have access",
)


def looks_permanent(exc: Exception) -> bool:
    """True for errors that retrying will never fix: bad key, no access, unknown model."""
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if status in (401, 403, 404):
        return True
    text = str(exc).lower()
    return any(hint in text for hint in _PERMANENT_HINTS)


def _candidate_id(c: dict) -> tuple:
    return (c["provider"], c["model"], c["key"])


class FallbackChatModel:
    def __init__(self, candidates: list[dict], pools: dict[str, KeyPool], disabled: set | None = None):
        if not candidates:
            raise RuntimeError(
                "No models configured. Add e.g. GROQ_API_KEY_1 and GROQ_MODEL_1 to your .env file."
            )
        self._candidates = candidates
        self._pools = pools
        # Candidates switched off for good. Shared with the bind_tools() copy, so
        # a bad key found by one is skipped by the other.
        self._disabled = disabled if disabled is not None else set()

    def bind_tools(self, tools):
        """Same candidates, each with the tools attached."""
        bound = [{**c, "llm": c["llm"].bind_tools(tools)} for c in self._candidates]
        return FallbackChatModel(bound, self._pools, self._disabled)

    def _ordered(self):
        now = time.time()
        ready, cooling = [], []
        for c in self._candidates:
            if _candidate_id(c) in self._disabled:
                continue
            free_at = self._pools[c["provider"]].available_at(c["key"])
            (ready if free_at <= now else cooling).append((free_at, c))
        cooling.sort(key=lambda pair: pair[0])
        return [c for _, c in ready] + [c for _, c in cooling]

    def invoke(self, messages):
        candidates = self._ordered()
        if not candidates:
            raise RuntimeError(
                "Every configured model/key was switched off (invalid key or unknown model). "
                "Fix your .env file and restart the server."
            )

        last_exc = None
        for c in candidates:
            try:
                return c["llm"].invoke(messages)
            except Exception as exc:
                last_exc = exc
                if looks_permanent(exc):
                    self._disabled.add(_candidate_id(c))
                    log.error(
                        "Switching off %s/%s (%s key #%s) for this run: %s. Fix it in your .env file.",
                        c["provider"], c["model"], c["provider"], c.get("key_no", "?"), str(exc)[:150],
                    )
                    continue
                if looks_like_rate_limit(exc):
                    self._pools[c["provider"]].mark_limited(c["key"])
                log.warning("%s/%s failed, trying next candidate: %s", c["provider"], c["model"], exc)
        raise last_exc


def build_llm() -> FallbackChatModel:
    """Read .env (already loaded by the caller) and build the fallback chain."""
    pools = {name: KeyPool(keys_from_env(prefix)) for name, prefix in PROVIDERS.items()}
    prefix_to_provider = {prefix: name for name, prefix in PROVIDERS.items()}
    order = {name: i for i, name in enumerate(PROVIDERS)}

    wanted = []  # (provider, index, model_name)
    for var, value in os.environ.items():
        m = _MODEL_VAR.match(var)
        if m and value.strip() and m.group(1) in prefix_to_provider:
            wanted.append((prefix_to_provider[m.group(1)], int(m.group(2)), value.strip()))
    wanted.sort(key=lambda w: (order[w[0]], w[1]))

    candidates = []
    for provider, _, model in wanted:
        for key_no, key in enumerate(pools[provider].all_keys(), start=1):
            candidates.append(
                {
                    "provider": provider,
                    "model": model,
                    "key": key,
                    "key_no": key_no,   # position in .env, used in log messages instead of the secret itself
                    "llm": _make_client(provider, model, key),
                }
            )
    return FallbackChatModel(candidates, pools)
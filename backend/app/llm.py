"""
DocSync - LLM helper.
The ONE place that talks to AI models. Every agent uses chat(), chat_json() or embed().
Switch between Groq (cloud) and Ollama (local) with LLM_PROVIDER in backend/.env.

Both Groq and Ollama accept the OpenAI API format, so one library handles both.
"""
import json
import re
import time

from openai import OpenAI, RateLimitError, APIConnectionError, BadRequestError

from app import config

# Running totals, so we can show usage stats in the UI later
stats = {"calls": 0, "seconds": 0.0, "json_fallbacks": 0, "json_repairs": 0}

# Clients are created once and reused
_clients = {}

# Matches hidden "thinking" blocks some reasoning models put in their reply
THINK_PATTERN = re.compile(r"<think>.*?</think>", re.DOTALL)

# Common JSON mistakes made by models
INVALID_ESCAPE = re.compile(r'\\(?!["\\/bfnrtu])')    # e.g. "curl ... \ " line continuations
TRAILING_COMMA = re.compile(r",\s*([}\]])")            # e.g. [1, 2, ]


def get_client(provider: str) -> OpenAI:
    """Return a client for 'groq' or 'ollama' (created on first use)."""
    if provider not in _clients:
        if provider == "groq":
            if not config.GROQ_API_KEY:
                raise RuntimeError("GROQ_API_KEY is missing in backend/.env")
            _clients[provider] = OpenAI(
                base_url=config.GROQ_BASE_URL,
                api_key=config.GROQ_API_KEY,
            )
        elif provider == "ollama":
            # Ollama doesn't check the key, but the library requires one
            _clients[provider] = OpenAI(
                base_url=config.OLLAMA_BASE_URL,
                api_key="ollama",
            )
        else:
            raise ValueError(f"Unknown provider: {provider}")
    return _clients[provider]


def get_model(provider: str, tier: str) -> str:
    """tier='fast' for many small jobs, tier='smart' for important writing jobs."""
    if provider == "groq":
        return config.GROQ_SMART_MODEL if tier == "smart" else config.GROQ_FAST_MODEL
    return config.OLLAMA_SMART_MODEL if tier == "smart" else config.OLLAMA_FAST_MODEL


def clean_reply(text: str) -> str:
    """Remove <think>...</think> blocks and surrounding whitespace."""
    return THINK_PATTERN.sub("", text or "").strip()


def chat(
    prompt: str,
    system: str = "You are an expert software engineer who writes clear documentation.",
    tier: str = "fast",
    provider: str | None = None,
    temperature: float = 0.2,
    max_tokens: int = 4096,
    json_mode: bool = False,
    retries: int = 5,
) -> str:
    """Send a prompt, get the model's text reply."""
    provider = (provider or config.LLM_PROVIDER).lower()
    client = get_client(provider)
    model = get_model(provider, tier)

    messages = [
        {"role": "system", "content": system},
        {"role": "user", "content": prompt},
    ]

    extra = {}
    if json_mode:
        extra["response_format"] = {"type": "json_object"}

    # Reasoning models (gpt-oss) think before answering.
    # "low" keeps thinking short so it doesn't eat the whole token budget or our free quota.
    if "gpt-oss" in model:
        extra["reasoning_effort"] = "low"

    for attempt in range(1, retries + 1):
        try:
            start = time.time()
            response = client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
                **extra,
            )
            stats["calls"] += 1
            stats["seconds"] += time.time() - start

            reply = clean_reply(response.choices[0].message.content)
            if not reply:
                raise RuntimeError(
                    f"{model} returned an empty reply (it may have used all tokens thinking). "
                    "Try a larger max_tokens."
                )
            return reply

        except RateLimitError:
            # Groq free tier: too many requests/tokens per minute -> wait and retry
            wait = min(2 ** attempt, 60)
            print(f"[llm] Rate limit on {provider}. Waiting {wait}s (attempt {attempt}/{retries})...")
            time.sleep(wait)

        except APIConnectionError:
            if provider == "ollama":
                raise RuntimeError(
                    "Cannot reach Ollama. Make sure it is running (llama icon in the system tray)."
                )
            wait = min(2 ** attempt, 30)
            print(f"[llm] Connection problem with {provider}. Retrying in {wait}s...")
            time.sleep(wait)

    raise RuntimeError(f"LLM call failed after {retries} attempts ({provider} / {model})")


def repair_json(text: str) -> str:
    """Fix the most common JSON mistakes models make."""
    text = INVALID_ESCAPE.sub(r"\\\\", text)     # lone backslash -> escaped backslash
    text = TRAILING_COMMA.sub(r"\1", text)       # remove trailing commas
    return text


def parse_json(text: str) -> dict:
    """Turn a model reply into a dict, even if it has extra text, code fences,
    line breaks inside strings, stray backslashes or trailing commas."""
    candidates = [text]
    match = re.search(r"\{.*\}", text, re.DOTALL)        # the outermost {...}
    if match:
        candidates.append(match.group(0))

    for candidate in candidates:
        # strict=False allows real line breaks inside strings
        try:
            return json.loads(candidate, strict=False)
        except json.JSONDecodeError:
            pass
        try:
            result = json.loads(repair_json(candidate), strict=False)
            stats["json_repairs"] += 1
            return result
        except json.JSONDecodeError:
            pass
    raise ValueError(f"Model did not return valid JSON:\n{text[:500]}")


def chat_json(
    prompt: str,
    system: str = "You are an expert software engineer who analyses code.",
    tier: str = "fast",
    provider: str | None = None,
    **kwargs,
) -> dict:
    """Like chat(), but returns a Python dict. The prompt should describe the JSON keys you want.

    First tries the provider's strict JSON mode. If the provider rejects the output
    (Groq: 'Failed to generate JSON'), retries once in normal mode and parses the
    reply ourselves with parse_json(), which repairs common mistakes.
    """
    system = system + " Always reply with valid JSON only, no extra text."
    try:
        text = chat(prompt, system=system, tier=tier, provider=provider,
                    json_mode=True, **kwargs)
        return parse_json(text)
    except (BadRequestError, ValueError) as e:
        stats["json_fallbacks"] += 1
        print(f"[llm] JSON mode failed ({str(e)[:60]}...) - retrying in normal mode")
        retry_prompt = (
            prompt
            + "\n\nIMPORTANT: reply with ONE valid JSON object only. Escape any double quotes "
              "inside string values (use \\\" ), keep each string on one line, and do not add "
              "any text before or after the JSON."
        )
        text = chat(retry_prompt, system=system, tier=tier, provider=provider,
                    json_mode=False, **kwargs)
        return parse_json(text)


def embed(texts: str | list[str]) -> list[list[float]]:
    """Turn text into vectors using the local Ollama embedding model."""
    if isinstance(texts, str):
        texts = [texts]
    client = get_client("ollama")
    response = client.embeddings.create(model=config.EMBED_MODEL, input=texts)
    return [item.embedding for item in response.data]


def list_models(provider: str) -> list[str]:
    """List model names the provider currently offers."""
    client = get_client(provider)
    return sorted(model.id for model in client.models.list())
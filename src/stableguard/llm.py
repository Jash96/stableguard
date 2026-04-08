"""OpenRouter LLM client for AI-powered compliance analysis.

Wraps the OpenRouter API (OpenAI-compatible chat completions format)
to provide LLM reasoning over aggregated compliance signals. This is
the "intelligence" layer — turning raw data into structured risk
assessments and compliance narratives.

Endpoint: https://openrouter.ai/api/v1/chat/completions
"""

from __future__ import annotations

import asyncio
import json
import os

import httpx

_BASE_URL = "https://openrouter.ai/api/v1/chat/completions"
_DEFAULT_MODEL = "anthropic/claude-sonnet-4"

# Token usage tracking (cumulative across the session)
_total_prompt_tokens: int = 0
_total_completion_tokens: int = 0


def _get_api_key() -> str:
    key = os.environ.get("OPENROUTER_API_KEY", "")
    if not key:
        raise RuntimeError(
            "OPENROUTER_API_KEY not set. Get a key at https://openrouter.ai/keys "
            "and add it to your .env file."
        )
    return key


def get_usage_stats() -> dict:
    """Return cumulative token usage for the current session."""
    return {
        "total_prompt_tokens": _total_prompt_tokens,
        "total_completion_tokens": _total_completion_tokens,
        "total_tokens": _total_prompt_tokens + _total_completion_tokens,
    }


async def _call_openrouter(
    messages: list[dict],
    model: str = _DEFAULT_MODEL,
    temperature: float = 0.3,
    response_format: dict | None = None,
) -> dict:
    """Make a request to OpenRouter with retry logic.

    Retries up to 3 times with exponential backoff on transient errors.
    """
    global _total_prompt_tokens, _total_completion_tokens

    headers = {
        "Authorization": f"Bearer {_get_api_key()}",
        "Content-Type": "application/json",
        "HTTP-Referer": "https://github.com/stableguard",
        "X-Title": "StableGuard Compliance Server",
    }

    payload: dict = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
    }
    if response_format:
        payload["response_format"] = response_format

    last_error: Exception | None = None

    for attempt in range(3):
        try:
            async with httpx.AsyncClient(timeout=60.0) as client:
                resp = await client.post(_BASE_URL, headers=headers, json=payload)
                resp.raise_for_status()
                data = resp.json()

            # Track token usage
            usage = data.get("usage", {})
            _total_prompt_tokens += usage.get("prompt_tokens", 0)
            _total_completion_tokens += usage.get("completion_tokens", 0)

            return data

        except (httpx.HTTPStatusError, httpx.ConnectError, httpx.ReadTimeout) as exc:
            last_error = exc
            if attempt < 2:
                wait = 2 ** attempt  # 1s, 2s
                await asyncio.sleep(wait)

    raise RuntimeError(f"OpenRouter API failed after 3 attempts: {last_error}")


async def analyze(
    system_prompt: str,
    user_prompt: str,
    model: str = _DEFAULT_MODEL,
    temperature: float = 0.3,
) -> str:
    """Send a chat completion request and return the text response.

    Args:
        system_prompt: Sets the LLM's role and behavior
        user_prompt: The actual analysis request with data
        model: OpenRouter model ID
        temperature: Sampling temperature (lower = more deterministic)

    Returns:
        The LLM's text response.
    """
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt},
    ]

    data = await _call_openrouter(messages, model=model, temperature=temperature)

    return data["choices"][0]["message"]["content"]


async def analyze_structured(
    system_prompt: str,
    user_prompt: str,
    response_schema: dict,
    model: str = _DEFAULT_MODEL,
    temperature: float = 0.2,
) -> dict:
    """Request a JSON-structured response from the LLM.

    Instructs the LLM to return valid JSON matching the given schema.
    Falls back to parsing JSON from a freeform response if the model
    doesn't support response_format natively.

    Args:
        system_prompt: Sets the LLM's role and behavior
        user_prompt: The analysis request with data
        response_schema: JSON schema describing the expected output structure
        model: OpenRouter model ID
        temperature: Sampling temperature

    Returns:
        Parsed dict matching the requested schema.
    """
    # Append schema instructions to the system prompt
    schema_instruction = (
        "\n\nYou MUST respond with valid JSON matching this schema. "
        "Do NOT include markdown code fences or any text outside the JSON object.\n\n"
        f"Schema:\n{json.dumps(response_schema, indent=2)}"
    )

    messages = [
        {"role": "system", "content": system_prompt + schema_instruction},
        {"role": "user", "content": user_prompt},
    ]

    data = await _call_openrouter(
        messages,
        model=model,
        temperature=temperature,
        response_format={"type": "json_object"},
    )

    content = data["choices"][0]["message"]["content"]

    # Parse the JSON response
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # Try extracting JSON from potential markdown fences
        stripped = content.strip()
        if stripped.startswith("```"):
            lines = stripped.split("\n")
            json_lines = lines[1:-1] if lines[-1].strip() == "```" else lines[1:]
            return json.loads("\n".join(json_lines))
        raise RuntimeError(f"LLM returned invalid JSON: {content[:200]}")

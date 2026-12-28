"""
Send one prompt to a cloud provider, or to a judge, through its own SDK.

Providers refuse different settings, and the answer changes with each model
version, so there is no list of model names here. Everyone is asked the same way;
when an error names a setting, that one is dropped and the refusal is reported.
"""
from dataclasses import dataclass, field
from typing import Any

THINKING_OFF = "thinking off"

# What each side calls a setting we may have to give up.
_LABELS = {"reasoning_effort": THINKING_OFF, "thinking": THINKING_OFF}

# Settings already refused, by endpoint and model, so each is refused only once.
_refused_before: dict[tuple[str, str], set[str]] = {}


@dataclass
class ChatReply:
    text: str
    thinking: str | None = None
    thought: bool = False        # it thought, whether or not it shows the text
    cut_off: bool = False
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    refused: list[str] = field(default_factory=list)


def _plain(text: str) -> str:
    return text.lower().replace("_", "").replace("`", "")


def _names(error: Exception, setting: str) -> bool:
    """Whether a rejected request was rejected because of this setting."""
    if getattr(error, "status_code", None) not in (None, 400, 422):
        return False
    return getattr(error, "param", None) == setting or _plain(setting) in _plain(str(error))


def send_chat(
    client: Any, anthropic_client: Any, *, model: str, prompt: str, max_tokens: int,
    temperature: float | None = 0, seed: int | None = None, thinking_off: bool = False, system: str | None = None,
) -> ChatReply:
    """One request, repeated only to drop a refused setting. Raises on any other error."""
    settings: dict[str, Any] = {}
    refused: list[str] = []
    if temperature is not None:
        settings["temperature"] = temperature
    if anthropic_client:
        if thinking_off:
            settings["thinking"] = {"type": "disabled"}
        if seed is not None:
            refused.append("seed")  # this API has no such setting
        if system:
            settings["system"] = system
        call, read, limit = anthropic_client.messages.create, _read_anthropic, "max_tokens"
        messages = [{"role": "user", "content": prompt}]
    else:
        if thinking_off:
            settings["reasoning_effort"] = "none"
        if seed is not None:
            settings["seed"] = seed
        extra = getattr(client, "extra_body", None)  # what this company needs beside the usual, such as OpenRouter's privacy
        if isinstance(extra, dict):
            settings["extra_body"] = extra
        call, read, limit = client.chat.completions.create, _read_openai, "max_tokens"
        messages = [*([{"role": "system", "content": system}] if system else []), {"role": "user", "content": prompt}]

    base = str(getattr(anthropic_client or client, "base_url", ""))
    known = _refused_before.setdefault((base, model), set()) if base else set()
    if "max_tokens" in known:
        limit = "max_completion_tokens"
    for name in known & settings.keys():
        del settings[name]
        refused.append(_LABELS.get(name, name))

    while True:
        try:
            reply = read(call(model=model, messages=messages, **{limit: max_tokens}, **settings))
            break
        except Exception as error:
            # Checked first: this message often names both spellings of the limit.
            if limit == "max_tokens" and not anthropic_client and (
                    _names(error, "max_completion_tokens") or _names(error, "max_tokens")):
                known.add("max_tokens")
                limit = "max_completion_tokens"
                continue
            name = next((n for n in ("temperature", "seed", "reasoning_effort", "thinking")
                         if n in settings and _names(error, n)), None)
            if name is None:
                raise
            known.add(name)
            del settings[name]
            refused.append(_LABELS.get(name, name))

    # A model that never thinks also refuses "thinking off". That is not worth reporting.
    reply.refused = [r for r in refused if r != THINKING_OFF or reply.thought]
    return reply


def _read_openai(response: Any) -> ChatReply:
    choices = getattr(response, "choices", None) or []
    if not choices:
        raise RuntimeError("The provider returned no answer.")
    message, usage = choices[0].message, getattr(response, "usage", None)
    prompt, output = getattr(usage, "prompt_tokens", None), getattr(usage, "completion_tokens", None)
    hidden = getattr(getattr(usage, "completion_tokens_details", None), "reasoning_tokens", None) or 0
    # Some report thinking only as a gap in the total.
    gap = (getattr(usage, "total_tokens", None) or 0) - (prompt or 0) - (output or 0)
    thinking = getattr(message, "reasoning_content", None) or getattr(message, "reasoning", None)
    return ChatReply(
        text=(getattr(message, "content", None) or "").strip(), thinking=thinking,
        thought=bool(thinking or hidden or gap > 0), cut_off=getattr(choices[0], "finish_reason", None) == "length",
        prompt_tokens=prompt, output_tokens=output,
    )


def _read_anthropic(response: Any) -> ChatReply:
    blocks = getattr(response, "content", None) or []
    thinking = [b for b in blocks if getattr(b, "type", None) in ("thinking", "redacted_thinking")]
    usage = getattr(response, "usage", None)
    return ChatReply(
        text="".join(b.text for b in blocks if getattr(b, "type", "text") == "text").strip(),
        thinking="\n".join(filter(None, (getattr(b, "thinking", None) for b in thinking))) or None,
        thought=bool(thinking), cut_off=getattr(response, "stop_reason", None) == "max_tokens",
        prompt_tokens=getattr(usage, "input_tokens", None), output_tokens=getattr(usage, "output_tokens", None),
    )

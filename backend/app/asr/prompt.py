"""Roster-derived decoder biasing.

Whisper accepts an ``initial_prompt`` that conditions decoding.  Feeding it a
sample of real roll numbers makes the model far likelier to emit
``"DA26M304"`` than ``"the age 26 m 304"``, because the prompt establishes both
the orthography (glued alphanumerics, uppercase) and the vocabulary of prefixes
actually in use.

Two constraints shape what goes in:

* Whisper's prompt window is 224 tokens.  Overflowing it does not error -- it
  silently truncates, which is worse.  So the prompt is capped and prefers
  *prefixes* over individual entries, since prefixes carry most of the signal
  per token.
* The prompt is a bias, not a constraint.  The decoder can and will still emit
  things outside it, which is exactly why the roster-aware matcher downstream
  is the component that actually enforces the roster.
"""

from __future__ import annotations

from collections import Counter
from typing import Iterable, List, Optional, Sequence

#: Whisper truncates prompts beyond this; stay comfortably under it.
MAX_PROMPT_CHARS = 700


def roster_prefixes(rolls: Sequence[str], prefix_len: int = 5) -> List[str]:
    """Distinct roll-number prefixes, most common first."""
    counts = Counter(r[:prefix_len].upper() for r in rolls if len(r) >= prefix_len)
    return [prefix for prefix, _ in counts.most_common()]


def build_prompt(
    rolls: Sequence[str],
    *,
    max_entries: int = 24,
    include_examples: bool = True,
) -> Optional[str]:
    """Construct an ``initial_prompt`` biasing the decoder towards this roster."""
    rolls = [r.upper() for r in rolls if r]
    if not rolls:
        return None

    parts: List[str] = ["Student roll numbers."]

    prefixes = roster_prefixes(rolls)[:10]
    if prefixes:
        parts.append("Codes begin with " + ", ".join(prefixes) + ".")

    if include_examples:
        # Sample across the roster rather than taking the first N, so every
        # prefix family is represented in the bias.
        step = max(1, len(rolls) // max_entries)
        examples = rolls[::step][:max_entries]
        parts.append("Examples: " + ", ".join(examples) + ".")

    prompt = " ".join(parts)
    if len(prompt) > MAX_PROMPT_CHARS:
        prompt = prompt[:MAX_PROMPT_CHARS].rsplit(",", 1)[0] + "."
    return prompt


def build_hotwords(rolls: Sequence[str], limit: int = 40) -> str:
    """Space-separated bias terms for backends that expose a hotword API."""
    return " ".join(r.upper() for r in rolls[:limit])

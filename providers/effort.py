"""Reasoning choices shared by the admin model fields and request adapters.

Keep effort in the job's model spec until dispatch. Jobs, retries, comparisons
and cached clients can then use different efforts without shared mutable state.
"""
import re

STANDARD = ["low", "medium", "high"]
EXTENDED = [*STANDARD, "xhigh"]
FULL = [*EXTENDED, "max"]
CLAUDE = [
    (r"^(sonnet|opus|haiku|fable)$", FULL),
    (r"^claude-(opus|sonnet)-4-6", [*STANDARD, "max"]),
    (r"^claude-((opus|sonnet)-4-[789]|(opus|sonnet|haiku|fable)-[5-9])", FULL),
]
# First matching pattern wins. Use syntax common to Python and JS.
RULES = {
    "codex": [
        (r"^gpt-6\.3-astra", [*FULL, "ultra", "persistent"]),
        (r"^gpt-6(\.[123])?-(sol|astra|terra)", [*FULL, "ultra"]),
        (r"^gpt-(6|5\.6)", FULL),
        (r"^gpt-5", EXTENDED),
    ],
    "claudecode": CLAUDE,
    "anthropic": CLAUDE,
    "openai": [
        (r"^o[134]", STANDARD),
        (r"^gpt-5\.1", ["none", *STANDARD]),
        (r"^gpt-5\.[2-5]", ["none", *EXTENDED]),
        (r"^gpt-(5\.[6-9]|6)", ["none", *FULL]),
        (r"^gpt-5($|-mini|-nano|-2025)", ["minimal", *STANDARD]),
    ],
    "deepseek": [(r"^deepseek-v4", ["low", "high", "max"])],
    "moonshot": [(r"^kimi-k3", ["low", "high", "max"])],
    "xai": [(r"^grok-4\.3", ["none", "low", "medium"]),
            (r"^grok-4\.5", STANDARD), (r"^grok-4\.[67]", EXTENDED)],
    "meta": [(r"^muse-(wonder|ember|spark-1\.3)", ["minimal", *FULL]),
             (r"^muse-spark", ["minimal", *EXTENDED])],
    "openrouter": [(r".+", ["none", "minimal", *EXTENDED])],
    "google": [
        (r"^gemini-2\.5-flash", ["0", "512", "1024", "2048", "4096"]),
        (r"^gemini-2\.5-pro", ["512", "1024", "2048", "4096"]),
        (r"^gemini-3-pro", ["low", "high"]),
        (r"^gemini-3.*-pro", STANDARD),
        (r"^gemini-3.*-flash", ["minimal", *STANDARD]),
    ],
}


def split_effort(provider, model, hint=None):
    """Explicit selections override task hints. Ignore unsupported hints."""
    name, marker, selected = model.partition("#effort=")
    if not marker and not hint:
        return model, None
    levels = next((values for pattern, values in RULES.get(provider, ())
                   if re.match(pattern, name, re.I)), ())
    if marker:
        if selected not in levels:
            raise ValueError(f"Invalid reasoning effort for {provider}:{name}")
        return name, selected
    return name, hint if hint in levels else None

from unittest.mock import Mock

import pytest

from providers import create_provider
from providers.effort import split_effort


@pytest.mark.parametrize("provider,model,level", [
    ("oai", "gpt-5.4", "none"), ("openai", "o3", "high"),
    ("xai", "grok-4.5", "medium"), ("meta", "muse-spark-1.1", "minimal"),
    ("kimi", "kimi-k3", "max"), ("ds", "deepseek-v4-pro", "high"),
    ("or", "openai/gpt-5.4:free", "xhigh"),
])
def test_compatible_api_effort(monkeypatch, provider, model, level):
    client = Mock()
    monkeypatch.setattr("providers.openai_provider.OpenAI", lambda **kw: client)
    adapter = create_provider(provider, api_key="test")
    adapter.chat_completion([], model + "#effort=" + level, stream=True)
    sent = client.chat.completions.create.call_args.kwargs
    assert sent["model"] == model
    if provider == "or":
        assert sent["extra_body"] == {"reasoning": {"effort": level}}
    else:
        assert sent["reasoning_effort"] == level
    adapter.chat_completion([], model, stream=True)
    default = client.chat.completions.create.call_args.kwargs
    assert "reasoning_effort" not in default and "extra_body" not in default


def test_unsupported_levels():
    assert split_effort("openai", "gpt-4.1", "low") == ("gpt-4.1", None)
    for name, model in [("openai", "gpt-4.1#effort=low"), ("codex", "gpt-6-luna#effort=persistent"),
                        ("anthropic", "claude-sonnet-5-5#effort=invalid")]:
        with pytest.raises(ValueError):
            split_effort(name, model)


def test_gemini_budget(monkeypatch):
    pytest.importorskip("google.genai")
    client = Mock()
    client.models.generate_content_stream.return_value = []
    monkeypatch.setattr("providers.gemini_provider.genai.Client", lambda **kw: client)
    adapter = create_provider("google", api_key="test")
    adapter.chat_completion([], "gemini-2.5-flash#effort=0", stream=True)
    sent = client.models.generate_content_stream.call_args.kwargs
    assert sent["model"] == "gemini-2.5-flash"
    assert sent["config"].thinking_config.thinking_budget == 0


def test_admin_effort_round_trip(admin_client, monkeypatch, tmp_path):
    import settings_store

    path = tmp_path / "settings.json"
    path.write_text("{}")
    monkeypatch.setattr(settings_store, "_PATH", str(path))
    monkeypatch.setattr(settings_store, "_data", None)
    monkeypatch.setattr(settings_store, "_mtime_ns", None)
    monkeypatch.setenv("TRANSLATION_MODEL", "oai:o3")
    providers = admin_client.get("/api/settings/providers").json()["providers"]
    codex = next(p for p in providers if p["name"] == "codex")
    assert "cx" in codex["aliases"]
    assert "persistent" in codex["effort_rules"][0][1]
    for spec in ("cx:gpt-6.3-astra#effort=persistent", "cx:gpt-6.3-astra"):
        assert admin_client.put("/api/settings", json={"translation_model": spec}).status_code == 200
        assert admin_client.get("/api/settings").json()["translation_model"] == spec
    bad = {"translation_model": "oai:gpt-4.1#effort=high"}
    assert admin_client.put("/api/settings", json=bad).status_code == 400

import sys
import types
import pytest

class _FakeCompletion:
    def __init__(self, text):
        self.completion = text

class _FakeCompletions:
    def __init__(self):
        self.last_kwargs = None
        self._stream = [_FakeCompletion("s1"), _FakeCompletion("s2")]

    def create(self, **kwargs):
        self.last_kwargs = kwargs
        if kwargs.get("stream"):
            return self._stream
        return _FakeCompletion("final")

class _FakeAnthropic:
    def __init__(self, api_key=None):
        self.api_key = api_key
        self.completions = _FakeCompletions()


@pytest.fixture(autouse=True)
def patch_anthropic(monkeypatch):
    # Import the application module before replacing sys.modules so that the
    # module-level anthropic bindings can be redirected to the fake client.
    import application.llm.anthropic as anthropic_module

    fake = types.ModuleType("anthropic")
    fake.Anthropic = _FakeAnthropic
    fake.HUMAN_PROMPT = "<HUMAN>"
    fake.AI_PROMPT = "<AI>"
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(anthropic_module, "Anthropic", _FakeAnthropic)
    monkeypatch.setattr(anthropic_module, "HUMAN_PROMPT", "<HUMAN>")
    monkeypatch.setattr(anthropic_module, "AI_PROMPT", "<AI>")


def test_anthropic_raw_gen_builds_prompt_and_returns_completion():
    from application.llm.anthropic import AnthropicLLM

    llm = AnthropicLLM(api_key="k")
    msgs = [
        {"content": "ctx"},
        {"content": "q"},
    ]
    out = llm._raw_gen(llm, model="claude-2", messages=msgs, stream=False, max_tokens=55)
    assert out == "final"
    last = llm.anthropic.completions.last_kwargs
    assert last["model"] == "claude-2"
    assert last["max_tokens_to_sample"] == 55
    assert last["prompt"].startswith("<HUMAN>") and last["prompt"].endswith("<AI>")
    assert "### Context" in last["prompt"] and "### Question" in last["prompt"]


def test_anthropic_raw_gen_stream_yields_chunks():
    from application.llm.anthropic import AnthropicLLM

    llm = AnthropicLLM(api_key="k")
    msgs = [
        {"content": "ctx"},
        {"content": "q"},
    ]
    gen = llm._raw_gen_stream(llm, model="claude", messages=msgs, stream=True, max_tokens=10)
    chunks = list(gen)
    assert chunks == ["s1", "s2"]


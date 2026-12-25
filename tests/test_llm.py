import os
import subprocess
import sys
from types import SimpleNamespace as S

import httpx
import openai
import pytest

from api.services import llm


def busy(body):
    request = httpx.Request("POST", "http://model")
    return openai.RateLimitError("429", response=httpx.Response(429, text=body, request=request), body=None)


def client(monkeypatch, *replies):
    replies, slept = iter(replies), []

    def invoke(_):
        reply = next(replies)
        if isinstance(reply, Exception):
            raise reply
        return S(content=reply)

    monkeypatch.setenv("LLM_API_KEY", "x")
    monkeypatch.setattr(llm, "ChatOpenAI", lambda **_: S(invoke=invoke))
    monkeypatch.setattr(llm.time, "sleep", slept.append)
    return slept


def test_waits_as_long_as_the_service_asks(monkeypatch):
    slept = client(monkeypatch, busy("retry in 7.5s"), busy(""), "answer")
    assert llm.ask("?") == "answer" and slept == [8.5, llm.WAITS[1]]


def test_gives_up_with_a_clear_reason(monkeypatch):
    assert client(monkeypatch, busy("GenerateRequestsPerDay")) == []
    with pytest.raises(llm.QuotaExceeded):
        llm.ask("?")
    client(monkeypatch, *[busy("")] * 6)
    with pytest.raises(RuntimeError, match="busy"):
        llm.ask("?")
    client(monkeypatch, "")
    with pytest.raises(RuntimeError, match="empty"):
        llm.ask("?")


def test_tracing_setting_survives_a_sloppy_paste():
    env = {**os.environ, "LANGSMITH_TRACING": ' "True" ', "LANGSMITH_API_KEY": "secret-key\n", "LANGSMITH_PROJECT": "hts "}
    done = subprocess.run([sys.executable, "-c", "import api.services.llm"], env=env, capture_output=True, text=True)
    assert "tracing is on, key set, project hts, address default" in done.stderr and "secret-key" not in done.stderr

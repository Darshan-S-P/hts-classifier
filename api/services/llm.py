"""One call to the language model, through LangChain: any OpenAI-compatible service, Gemini by default."""
import logging
import os
import re
import threading
import time

import openai
from langchain_core.tracers.langchain import get_client
from langchain_openai import ChatOpenAI
from langsmith.utils import tracing_is_enabled

MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
BASE_URL = os.getenv("LLM_BASE_URL", "https://generativelanguage.googleapis.com/v1beta/openai/")
logger = logging.getLogger(__name__)
# LangSmith takes only the exact word true: a capital, a space or quotes from the settings page would switch it off silently
for name in ("LANGSMITH_TRACING", "LANGSMITH_API_KEY", "LANGSMITH_PROJECT", "LANGSMITH_ENDPOINT"):
    if name in os.environ:
        value = os.environ[name].strip().strip("\"'").strip()
        os.environ[name] = value.lower() if name == "LANGSMITH_TRACING" else value
if "LANGSMITH_TRACING" in os.environ:
    logger.warning("LangSmith tracing is %s, key %s, project %s, address %s", "on" if tracing_is_enabled() else "off", "set" if os.getenv("LANGSMITH_API_KEY") else "missing",
                   os.getenv("LANGSMITH_PROJECT") or "default", os.getenv("LANGSMITH_ENDPOINT") or "default (US)")
WAITS = (2, 5, 10, 15, 20)  # seconds, when the service does not say how long

_one_at_a_time = threading.Semaphore(1)  # the free tier limits requests a minute


class QuotaExceeded(Exception):
    """The daily quota is used up, waiting will not help."""


def send_traces() -> None:
    """Vercel can freeze the function once it has replied, so what LangSmith should get goes out before."""
    if tracing_is_enabled():
        try:
            get_client().flush(timeout=3)
        except Exception as e:  # monitoring never costs the user the answer
            logger.warning("Trace not sent: %s", e)


def ask(prompt: str) -> str:
    model = ChatOpenAI(model=MODEL, base_url=BASE_URL, api_key=os.environ["LLM_API_KEY"], temperature=0, max_retries=0, timeout=45,
                       # without thinking the model skips lines of an outline
                       extra_body={"max_tokens": 8192, "reasoning_effort": "medium"})
    for wait in (*WAITS, None):
        try:
            with _one_at_a_time:
                reply = model.invoke(prompt)
            if text := (reply.content or "").strip():
                return text
            raise RuntimeError("the model sent an empty answer")
        except (openai.RateLimitError, openai.InternalServerError, openai.APIConnectionError) as e:
            body = getattr(getattr(e, "response", None), "text", "")
            logger.warning("Model call refused: %s %s", type(e).__name__, body[:1500])
            if "PerDay" in body:
                raise QuotaExceeded("The model's daily free quota is used up. Try again tomorrow.")
            if wait is None:
                raise RuntimeError("the model is busy, try again in a minute")
            asked = re.search(r"retry in ([\d.]+)s", body)
            time.sleep(min(float(asked[1]) + 1, 60) if asked else wait)

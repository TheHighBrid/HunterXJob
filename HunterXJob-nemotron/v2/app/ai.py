from __future__ import annotations

import json
import time
from dataclasses import dataclass

import httpx

from app.config import Settings
from app.credential_store import redact_secrets
from app.redirect_validator import RedirectOriginError, validate_public_https_url

MAX_AI_RESPONSE_BYTES = 2_000_000


class AIError(RuntimeError):
    """The local model could not produce a usable response."""


#: Exceptions an AI call can raise: transport/HTTP failures, unparseable JSON
#: (``json.JSONDecodeError`` is a ``ValueError``) and malformed payloads.
AI_FAILURES: tuple[type[Exception], ...] = (AIError, httpx.HTTPError, ValueError, TypeError, KeyError, AttributeError)


@dataclass(slots=True)
class LocalAI:
    settings: Settings

    def _validated_base_url(self) -> str:
        base_url = self.settings.ollama_base_url.strip().rstrip("/")
        validate_public_https_url(base_url, allow_loopback_http=True)
        return base_url

    def generate(self, prompt: str, *, quality: bool = False, json_mode: bool = False) -> str:
        try:
            base_url = self._validated_base_url()
        except RedirectOriginError as exc:
            raise AIError(f"Unsafe Ollama base URL: {exc}") from exc
        model = self.settings.ollama_quality_model if quality else self.settings.ollama_fast_model
        payload = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": self.settings.ai_keep_alive,
            "options": {"temperature": 0.2, "num_ctx": 4096},
        }
        if json_mode:
            payload["format"] = "json"

        timeout = httpx.Timeout(
            connect=self.settings.ai_connect_timeout,
            read=self.settings.ai_generation_timeout,
            write=30.0,
            pool=30.0,
        )
        last_error: Exception | None = None
        for attempt in range(self.settings.ai_max_retries + 1):
            try:
                response = httpx.post(
                    f"{base_url}/api/generate",
                    json=payload,
                    timeout=timeout,
                    follow_redirects=False,
                )
                if response.is_redirect:
                    raise AIError(f"Local AI redirected unexpectedly (HTTP {response.status_code})")
                response.raise_for_status()
                if len(response.content) > MAX_AI_RESPONSE_BYTES:
                    raise AIError("Local AI response exceeded maximum size")
                return response.json().get("response", "").strip()
            except (httpx.HTTPError, ValueError) as exc:
                last_error = exc
                if attempt < self.settings.ai_max_retries:
                    time.sleep(2 ** attempt)
        raise AIError(f"Local AI failed after retries: {redact_secrets(str(last_error))}")

    def health(self) -> dict[str, object]:
        try:
            base_url = self._validated_base_url()
            response = httpx.get(
                f"{base_url}/api/tags",
                timeout=self.settings.ai_connect_timeout,
                follow_redirects=False,
            )
            if response.is_redirect:
                return {"ok": False, "error": f"Local AI redirected unexpectedly (HTTP {response.status_code})"}
            response.raise_for_status()
            if len(response.content) > MAX_AI_RESPONSE_BYTES:
                return {"ok": False, "error": "Local AI tags response exceeded maximum size"}
            models = [item.get("name") for item in response.json().get("models", [])]
            return {"ok": True, "models": models}
        except (httpx.HTTPError, RuntimeError, ValueError, TypeError, KeyError, AttributeError) as exc:
            return {"ok": False, "error": redact_secrets(str(exc))}

    def evaluate_job(self, compact_resume: str, job_text: str) -> dict[str, object]:
        prompt = f"""You are a strict job-fit evaluator. Never invent qualifications.
Return JSON only with keys: score, recommendation, strengths, gaps, risk_flags, positioning_strategy.
Score from 0 to 100. recommendation must be apply, review, or reject.

RESUME FACTS:
{compact_resume[:5000]}

JOB REQUIREMENTS:
{job_text[:7000]}
"""
        raw = self.generate(prompt, quality=False, json_mode=True)
        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            raise AIError("Local AI returned non-object JSON")
        return parsed

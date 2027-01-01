import base64
import json
import os
import random
import re
import time
from pathlib import Path

from google import genai
from google.genai import types
from openai import APIConnectionError, APIStatusError, APITimeoutError, OpenAI
from PIL import Image

from app.core.config import settings
from app.schemas.cad import CriticVerdict

_DAILY_QUOTA_MARKERS = (
    "GenerateRequestsPerDay",
    "requests per day",
    "PerDay",
)

_RETRYABLE_GEMINI_MARKERS = (
    "429",
    "503",
    "500",
    "UNAVAILABLE",
    "RESOURCE_EXHAUSTED",
    "DEADLINE_EXCEEDED",
    "Connection",
    "timed out",
)

_RETRYABLE_OPENROUTER_STATUS_CODES = {408, 429, 500, 502, 503, 504}

_IMAGE_MIME_TYPES = {
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".png": "image/png",
}


def _extract_python_code(text: str) -> str:
    match = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


def _extract_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON object found in VLM response: {text[:300]}")
    return json.loads(match.group(0))


def _encode_image_data_url(image_path: Path) -> str:
    mime = _IMAGE_MIME_TYPES.get(image_path.suffix.lower(), "image/png")
    b64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


def _parse_retry_delay_seconds(err_str: str, default_sec: float = 1800.0) -> float:
    m = re.search(
        r"retry(?:Delay| in)[^0-9]*([0-9]+h)?([0-9]+m)?([0-9]+(?:\.[0-9]+)?s)",
        err_str,
        re.IGNORECASE,
    )
    if not m:
        return default_sec
    hours = float(m.group(1)[:-1]) if m.group(1) else 0.0
    mins = float(m.group(2)[:-1]) if m.group(2) else 0.0
    secs = float(m.group(3)[:-1]) if m.group(3) else 0.0
    total = hours * 3600.0 + mins * 60.0 + secs
    return max(60.0, min(total, 86400.0))


def _openrouter_wait_seconds(attempt: int, exc: APIStatusError | None = None) -> float:
    if exc is not None and exc.response is not None:
        retry_after = exc.response.headers.get("Retry-After")
        if retry_after:
            try:
                return max(2.0, min(float(retry_after), 45.0))
            except ValueError:
                pass
    base = min(4.0 * (2**attempt), 24.0)
    return base + random.uniform(0.0, 1.5)


class VLMClient:
    def __init__(self) -> None:
        self.gemini = (
            genai.Client(api_key=settings.gemini_api_key)
            if settings.gemini_api_key
            else None
        )
        self.openrouter = (
            OpenAI(
                base_url="https://openrouter.ai/api/v1",
                api_key=settings.openrouter_api_key,
                timeout=90.0,
                max_retries=0,  # Handle retries explicitly below for clear logging
            )
            if settings.openrouter_api_key
            else None
        )
        self._skip_gemini = os.getenv("SKIP_GEMINI", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        # Time-boxed cooldown so long-lived Uvicorn processes re-probe Gemini after reset
        self._gemini_disabled_until: float = 0.0
        self._gemini_disabled_reason: str | None = None

        extra_models = os.getenv("OPENROUTER_FALLBACK_MODELS", "")
        self._openrouter_models = [settings.openrouter_model] + [
            m.strip() for m in extra_models.split(",") if m.strip()
        ]

    def _gemini_skip_reason(self) -> str | None:
        if self._skip_gemini:
            return "SKIP_GEMINI enabled"
        if self._gemini_disabled_until > 0.0:
            remaining = self._gemini_disabled_until - time.monotonic()
            if remaining > 0:
                return f"{self._gemini_disabled_reason} (~{int(remaining)}s remaining)"
            self._gemini_disabled_until = 0.0
            self._gemini_disabled_reason = None
        return None

    def _call_gemini(
        self, system_prompt: str, user_prompt: str, image_paths: list[Path]
    ) -> str:
        if not self.gemini:
            raise RuntimeError("GEMINI_API_KEY not configured.")

        contents: list = [user_prompt]
        for img_path in image_paths:
            if img_path and img_path.exists():
                with Image.open(img_path) as img:
                    contents.append(img.copy())

        max_attempts = 4
        for attempt in range(max_attempts):
            try:
                print(
                    f"[VLM] Calling Gemini ({settings.gemini_model}) "
                    f"[attempt {attempt + 1}/{max_attempts}, images={len(contents) - 1}]..."
                )
                resp = self.gemini.models.generate_content(
                    model=settings.gemini_model,
                    contents=contents,
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.2,
                    ),
                )
                text = resp.text or ""
                print("[VLM] Gemini OK.")
                return text
            except Exception as exc:
                err_str = str(exc)
                if any(m in err_str for m in _DAILY_QUOTA_MARKERS):
                    cooldown = _parse_retry_delay_seconds(err_str)
                    self._gemini_disabled_reason = "daily quota exhausted"
                    self._gemini_disabled_until = time.monotonic() + cooldown
                    print(
                        f"[VLM] Gemini daily quota exhausted. "
                        f"Pausing Gemini for ~{int(cooldown)}s."
                    )
                    raise

                is_retryable = any(m in err_str for m in _RETRYABLE_GEMINI_MARKERS)
                if is_retryable and attempt < max_attempts - 1:
                    wait = 4 * (2**attempt)  # 4s, 8s, 16s
                    print(
                        f"[VLM] Gemini transient error ({err_str[:120]}). "
                        f"Retrying in {wait}s..."
                    )
                    time.sleep(wait)
                    continue
                raise

    def _call_openrouter(
        self, system_prompt: str, user_prompt: str, image_paths: list[Path]
    ) -> str:
        if not self.openrouter:
            raise RuntimeError("OPENROUTER_API_KEY not configured.")

        user_content: list[dict] = [{"type": "text", "text": user_prompt}]
        img_count = 0
        for img_path in image_paths:
            if img_path and img_path.exists():
                user_content.append(
                    {
                        "type": "image_url",
                        "image_url": {"url": _encode_image_data_url(img_path)},
                    }
                )
                img_count += 1

        max_attempts = 5
        last_exc: Exception | None = None
        for model_name in self._openrouter_models:
            for attempt in range(max_attempts):
                try:
                    print(
                        f"[VLM] Calling OpenRouter ({model_name}) "
                        f"[attempt {attempt + 1}/{max_attempts}, images={img_count}]..."
                    )
                    resp = self.openrouter.chat.completions.create(
                        model=model_name,
                        messages=[
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content},
                        ],
                        temperature=0.2,
                    )
                    text = resp.choices[0].message.content or ""
                    print("[VLM] OpenRouter OK.")
                    return text
                except (APIConnectionError, APITimeoutError) as exc:
                    last_exc = exc
                    if attempt < max_attempts - 1:
                        wait = _openrouter_wait_seconds(attempt)
                        print(
                            f"[VLM] OpenRouter connection error ({str(exc)[:140]}). "
                            f"Retrying in {wait:.1f}s..."
                        )
                        time.sleep(wait)
                        continue
                except APIStatusError as exc:
                    last_exc = exc
                    is_retryable = exc.status_code in _RETRYABLE_OPENROUTER_STATUS_CODES
                    if is_retryable and attempt < max_attempts - 1:
                        wait = _openrouter_wait_seconds(attempt, exc)
                        print(
                            f"[VLM] OpenRouter HTTP {exc.status_code} ({str(exc)[:140]}). "
                            f"Retrying in {wait:.1f}s..."
                        )
                        time.sleep(wait)
                        continue
                    if not is_retryable:
                        raise
            print(f"[VLM] Exhausted retries for OpenRouter model {model_name}.")

        if last_exc is not None:
            raise last_exc
        raise RuntimeError("No OpenRouter models configured.")

    def generate_text(
        self, system_prompt: str, user_prompt: str, image_paths: list[Path] | None = None
    ) -> str:
        imgs = image_paths or []
        skip_reason = self._gemini_skip_reason()
        if skip_reason:
            print(f"[VLM] Skipping Gemini ({skip_reason}). Using OpenRouter...")
            return self._call_openrouter(system_prompt, user_prompt, imgs)

        try:
            return self._call_gemini(system_prompt, user_prompt, imgs)
        except Exception as exc:
            print(f"[VLM] Gemini failed ({exc}). Failing over to OpenRouter...")
            return self._call_openrouter(system_prompt, user_prompt, imgs)

    def generate_cad_code(
        self, system_prompt: str, user_prompt: str, sketch_path: Path | None = None
    ) -> str:
        imgs = [sketch_path] if sketch_path else []
        raw = self.generate_text(system_prompt, user_prompt, imgs)
        return _extract_python_code(raw)

    def critique_render(
        self,
        system_prompt: str,
        user_prompt: str,
        render_path: Path,
        sketch_path: Path | None = None,
    ) -> CriticVerdict:
        imgs = [render_path]
        if sketch_path and sketch_path.exists():
            imgs.insert(0, sketch_path)
        raw = self.generate_text(system_prompt, user_prompt, imgs)
        return CriticVerdict.model_validate(_extract_json(raw))
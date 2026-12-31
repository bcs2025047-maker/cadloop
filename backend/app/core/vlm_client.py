import base64
import json
import os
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


def _extract_python_code(text: str) -> str:
    match = re.search(r"```(?:python)?\s*(.*?)```", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


def _extract_json(text: str) -> dict:
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if not match:
        raise ValueError(f"No JSON object found in VLM response: {text[:300]}")
    return json.loads(match.group(0))


def _encode_image_data_url(image_path: Path) -> str:
    suffix = image_path.suffix.lower()
    mime = "image/jpeg" if suffix in {".jpg", ".jpeg"} else "image/png"
    b64 = base64.b64encode(image_path.read_bytes()).decode("utf-8")
    return f"data:{mime};base64,{b64}"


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
        skip_gemini = os.getenv("SKIP_GEMINI", "").strip().lower() in {
            "1",
            "true",
            "yes",
        }
        self._gemini_disabled_reason: str | None = (
            "SKIP_GEMINI enabled" if skip_gemini else None
        )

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
                    self._gemini_disabled_reason = "daily quota exhausted"
                    print("[VLM] Gemini daily quota exhausted. Disabling Gemini for this run.")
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

        max_attempts = 4
        for attempt in range(max_attempts):
            try:
                print(
                    f"[VLM] Calling OpenRouter ({settings.openrouter_model}) "
                    f"[attempt {attempt + 1}/{max_attempts}, images={img_count}]..."
                )
                resp = self.openrouter.chat.completions.create(
                    model=settings.openrouter_model,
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
                if attempt < max_attempts - 1:
                    wait = 4 * (2**attempt)  # 4s, 8s, 16s
                    print(
                        f"[VLM] OpenRouter connection error ({str(exc)[:140]}). "
                        f"Retrying in {wait}s..."
                    )
                    time.sleep(wait)
                    continue
                raise
            except APIStatusError as exc:
                is_retryable = exc.status_code in _RETRYABLE_OPENROUTER_STATUS_CODES
                if is_retryable and attempt < max_attempts - 1:
                    wait = 4 * (2**attempt)  # 4s, 8s, 16s
                    print(
                        f"[VLM] OpenRouter HTTP {exc.status_code} ({str(exc)[:140]}). "
                        f"Retrying in {wait}s..."
                    )
                    time.sleep(wait)
                    continue
                raise

    def generate_text(
        self, system_prompt: str, user_prompt: str, image_paths: list[Path] | None = None
    ) -> str:
        imgs = image_paths or []
        if self._gemini_disabled_reason:
            print(f"[VLM] Skipping Gemini ({self._gemini_disabled_reason}). Using OpenRouter...")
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
import base64
import json
import os
from pathlib import Path
from typing import Optional

import requests
from PIL import Image


def _compact(text: str) -> str:
    return " ".join(text.split()).strip()


def _clean_json_block(text: str) -> str:
    text = text.strip()
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif text.startswith("```") and "```" in text[3:]:
        text = text.split("```", 1)[1].split("```", 1)[0].strip()
    return text


def _image_to_base64(path: Path) -> Optional[str]:
    try:
        with Image.open(path) as image:
            image = image.convert("RGB")
            max_side = 1280
            scale = min(1.0, max_side / float(max(image.width, image.height)))
            if scale < 1.0:
                new_size = (max(1, int(image.width * scale)), max(1, int(image.height * scale)))
                image = image.resize(new_size, Image.Resampling.LANCZOS)

            from io import BytesIO

            buffer = BytesIO()
            image.save(buffer, format="JPEG", quality=85, optimize=True)
            return base64.b64encode(buffer.getvalue()).decode("ascii")
    except Exception:
        return None


def _normalize_slide(slide: dict) -> Optional[dict]:
    if not isinstance(slide, dict):
        return None

    title = _compact(str(slide.get("title", "")))
    body = _compact(str(slide.get("body", slide.get("content", ""))))
    narration = _compact(str(slide.get("narration", body)))
    scene_type = _compact(str(slide.get("scene_type", "concept"))) or "concept"

    bullets = slide.get("bullets", [])
    if isinstance(bullets, str):
        bullets = [part.strip() for part in bullets.split("|") if part.strip()]
    if not isinstance(bullets, list):
        bullets = []

    clean_bullets = []
    for item in bullets:
        bullet = _compact(str(item))
        if bullet:
            clean_bullets.append(bullet)

    if not title or not body:
        return None

    result = {
        "title": title,
        "body": body,
        "narration": narration or body,
        "scene_type": scene_type,
        "bullets": clean_bullets[:5],
    }
    visual_hint = _compact(str(slide.get("visual_hint", "")))
    if visual_hint:
        result["visual_hint"] = visual_hint
    return result


def check_ollama_connection(base_url: Optional[str] = None, timeout: int = 5) -> dict:
    """Check whether an Ollama endpoint is reachable and report basic model availability."""
    resolved_base_url = (base_url or os.getenv("LOCAL_AI_BASE_URL", "http://127.0.0.1:11434")).rstrip("/")
    try:
        response = requests.get(f"{resolved_base_url}/api/tags", timeout=timeout)
        response.raise_for_status()
        payload = response.json()
        models = payload.get("models", []) if isinstance(payload, dict) else []
        model_names = []
        for model in models:
            if isinstance(model, dict):
                name = model.get("name") or model.get("model")
                if name:
                    model_names.append(str(name))
        return {
            "ok": True,
            "baseUrl": resolved_base_url,
            "models": model_names,
            "defaultModel": os.getenv("LOCAL_AI_MODEL", "qwen2.5vl:7b"),
        }
    except Exception as exc:
        return {
            "ok": False,
            "baseUrl": resolved_base_url,
            "error": str(exc),
            "defaultModel": os.getenv("LOCAL_AI_MODEL", "qwen2.5vl:7b"),
        }


def generate_local_study_outline(
    page_texts: list[str],
    title: str,
    goal: str,
    mode: str,
    source_images: Optional[list[Path]] = None,
) -> Optional[list[dict]]:
    """Generate study slides through a local Ollama model (no cloud APIs)."""
    base_url = os.getenv("LOCAL_AI_BASE_URL", "http://127.0.0.1:11434").rstrip("/")
    model = os.getenv("LOCAL_AI_MODEL", "qwen2.5vl:7b")
    if not base_url:
        return None

    text_context = _compact("\n\n".join(text for text in page_texts if text))
    if len(text_context) < 80 and not source_images:
        return None

    image_payloads = []
    for image_path in (source_images or [])[:6]:
        encoded = _image_to_base64(image_path)
        if encoded:
            image_payloads.append(encoded)

    system_prompt = (
        "Du bist eine lokale Lern-KI wie ein Tutor. "
        "Analysiere Material didaktisch und antworte nur mit JSON. "
        "Kein Zusatztext, keine Markdown-Erklaerung.\n"
        "Format:\n"
        "{\n"
        '  "slides": [\n'
        '    {"title": "...", "body": "...", "narration": "...", "scene_type": "intro|concept|example|practice|recap", "bullets": ["..."], "visual_hint": "..."}\n'
        "  ]\n"
        "}\n"
        "Regeln: 4 bis 9 Slides, erste Slide Einstieg, letzte Slide Wiederholung/Transfer, Sprache Deutsch, Fokus auf Lernen."
    )

    user_prompt = (
        "Erstelle aus folgendem Material eine strukturierte Lernzusammenfassung fuer ein Erklaervideo.\n\n"
        f"Thema: {title or 'Unbenannt'}\n"
        f"Lernziel: {goal or 'Verstehen und anwenden'}\n"
        f"Lernlaenge: {(mode or 'mittel').strip().lower()}\n\n"
        f"Material:\n{text_context or 'Kein Text extrahiert, nutze Bildinhalt.'}"
    )

    payload = {
        "model": model,
        "stream": False,
        "format": "json",
        "messages": [
            {"role": "system", "content": system_prompt},
            {
                "role": "user",
                "content": user_prompt,
                "images": image_payloads,
            },
        ],
        "options": {
            "temperature": 0.3,
        },
    }

    try:
        response = requests.post(f"{base_url}/api/chat", json=payload, timeout=180)
        response.raise_for_status()
        data = response.json()
        message = data.get("message", {})
        content = _clean_json_block(str(message.get("content", "")))
        parsed = json.loads(content)
        slides = parsed.get("slides", [])
        if not isinstance(slides, list):
            return None

        normalized = []
        for slide in slides[:12]:
            item = _normalize_slide(slide)
            if item:
                normalized.append(item)

        if len(normalized) < 3:
            return None
        return normalized
    except Exception as exc:
        print(f"Local AI generation failed: {exc}")
        return None

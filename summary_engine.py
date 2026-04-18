import re
from collections import Counter
from math import ceil
from pathlib import Path
from typing import Optional

from local_ai_provider import generate_local_study_outline

try:
    from pypdf import PdfReader
except ImportError:
    PdfReader = None

try:
    from docx import Document
except ImportError:
    Document = None


STOPWORDS = {
    "der",
    "die",
    "das",
    "und",
    "oder",
    "ist",
    "sind",
    "ein",
    "eine",
    "zu",
    "in",
    "mit",
    "den",
    "dem",
    "des",
    "auf",
    "fuer",
    "for",
    "the",
    "a",
    "an",
    "is",
    "are",
    "of",
    "to",
    "on",
    "by",
    "it",
    "this",
    "that",
    "from",
    "as",
    "bei",
    "im",
    "am",
    "vom",
    "von",
    "ich",
    "du",
    "er",
    "sie",
    "wir",
    "ihr",
    "man",
    "nicht",
    "kein",
    "eine",
    "einer",
    "einem",
    "einen",
    "auch",
    "nur",
    "noch",
    "wie",
    "wenn",
    "dann",
    "soll",
    "sollte",
}

IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}
TEXT_SUFFIXES = {".txt", ".md", ".rst", ".csv", ".log"}


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _clean_sentence(sentence: str) -> str:
    sentence = _normalize_text(sentence)
    sentence = re.sub(r"[^\w\s,.;:!?()\-äöüÄÖÜß/]", "", sentence)
    if len(sentence) > 260:
        sentence = sentence[:257].rstrip() + "..."
    return sentence


def extract_pdf_text(pdf_path: Path) -> str:
    if PdfReader is None:
        return ""

    try:
        reader = PdfReader(str(pdf_path))
        extracted_pages = []
        for page in reader.pages[:24]:
            page_text = page.extract_text() or ""
            page_text = _normalize_text(page_text)
            if page_text:
                extracted_pages.append(page_text)
        return _normalize_text("\n".join(extracted_pages))
    except Exception:
        return ""


def extract_docx_text(docx_path: Path) -> str:
    if Document is None:
        return ""

    try:
        document = Document(str(docx_path))
        paragraphs = [_normalize_text(paragraph.text) for paragraph in document.paragraphs]
        paragraphs = [paragraph for paragraph in paragraphs if paragraph]
        return _normalize_text("\n".join(paragraphs))
    except Exception:
        return ""


def extract_source_text(source_path: Path) -> str:
    suffix = source_path.suffix.lower()
    if suffix == ".pdf":
        return extract_pdf_text(source_path)
    if suffix == ".docx":
        return extract_docx_text(source_path)
    if suffix in TEXT_SUFFIXES:
        try:
            return _normalize_text(source_path.read_text(encoding="utf-8", errors="ignore"))
        except Exception:
            return ""
    return ""


def _split_sentences(text: str) -> list[str]:
    text = _normalize_text(text)
    if not text:
        return []
    return [sentence.strip() for sentence in re.split(r"(?<=[.!?])\s+", text) if len(sentence.strip()) > 26]


def _extract_keywords(text: str, max_words: int = 6) -> list[str]:
    words = re.findall(r"[a-zA-ZäöüÄÖÜß]{4,}", text.lower())
    tokens = [word for word in words if word not in STOPWORDS]
    if not tokens:
        return []
    freq = Counter(tokens)
    return [word for word, _ in freq.most_common(max_words)]


def _score_sentences(sentences: list[str]) -> list[str]:
    if not sentences:
        return []

    words = re.findall(r"[a-zA-ZäöüÄÖÜß]{3,}", " ".join(sentences).lower())
    keywords = [word for word in words if word not in STOPWORDS]
    if not keywords:
        return sentences[:6]

    freq = Counter(keywords)
    scored: list[tuple[float, str]] = []
    for sentence in sentences:
        sentence_words = re.findall(r"[a-zA-ZäöüÄÖÜß]{3,}", sentence.lower())
        if not sentence_words:
            continue
        score = sum(freq[word] for word in sentence_words if word in freq)
        scored.append((score / max(1, len(sentence_words)), sentence))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [sentence for _, sentence in scored[:8]]


def _chunk_list(items: list[str], chunk_count: int) -> list[list[str]]:
    if not items:
        return []

    chunk_count = max(1, min(chunk_count, len(items)))
    chunk_size = ceil(len(items) / chunk_count)
    return [items[index : index + chunk_size] for index in range(0, len(items), chunk_size)]


def _build_context_excerpt(sentences: list[str], limit: int = 10) -> list[str]:
    cleaned = [_clean_sentence(sentence) for sentence in sentences]
    cleaned = [sentence for sentence in cleaned if sentence]
    if len(cleaned) <= limit:
        return cleaned
    head = cleaned[: limit // 2]
    tail = cleaned[-(limit - len(head)) :]
    return head + tail


def _load_optional_image_paths(source_images: Optional[list[Path]]) -> list[Path]:
    if not source_images:
        return []
    return [path for path in source_images if path.exists() and path.suffix.lower() in IMAGE_SUFFIXES]


def _build_local_ai_outline(
    page_texts: list[str],
    title: str,
    learning_goal: str,
    mode: str,
    source_images: Optional[list[Path]] = None,
) -> list[dict] | None:
    combined = _normalize_text(" ".join(text for text in page_texts if text))
    if len(combined) < 80 and not source_images:
        return None

    try:
        slides = generate_local_study_outline(
            page_texts=page_texts,
            title=title,
            goal=learning_goal,
            mode=mode,
            source_images=_load_optional_image_paths(source_images),
        )
        if not slides:
            return None

        normalized_slides = []
        for slide in slides:
            if not isinstance(slide, dict):
                continue
            title_text = _clean_sentence(str(slide.get("title", "")))
            body_text = _clean_sentence(str(slide.get("body", "")))
            narration_text = _clean_sentence(str(slide.get("narration", body_text)))
            if not title_text or not body_text:
                continue

            normalized_slide = {
                "title": title_text,
                "body": body_text,
                "narration": narration_text or body_text,
                "scene_type": _clean_sentence(str(slide.get("scene_type", "concept"))) or "concept",
                "bullets": [_clean_sentence(str(item)) for item in slide.get("bullets", []) if _clean_sentence(str(item))][:5],
            }
            visual_hint = _clean_sentence(str(slide.get("visual_hint", "")))
            if visual_hint:
                normalized_slide["visual_hint"] = visual_hint

            normalized_slides.append(normalized_slide)

        if len(normalized_slides) < 3:
            return None
        return normalized_slides
    except Exception as exc:
        print(f"Local AI outline generation failed: {exc}")
        return None


def build_teaching_outline(
    page_texts: list[str],
    title: str,
    learning_goal: str,
    mode: str,
    source_images: Optional[list[Path]] = None,
) -> list[dict]:
    """Create a coherent study flow from extracted material."""
    llm_outline = _build_local_ai_outline(
        page_texts,
        title=title,
        learning_goal=learning_goal,
        mode=mode,
        source_images=source_images,
    )
    if llm_outline:
        return llm_outline

    combined = _normalize_text(" ".join(text for text in page_texts if text))
    sentences = _split_sentences(combined)
    core_points = _score_sentences(sentences)
    keywords = _extract_keywords(combined, max_words=8)

    if not core_points:
        core_points = [
            "Der Text konnte nur teilweise oder gar nicht ausgelesen werden.",
            "Nutze klare Bilder, saubere Scans oder kopiere den Lerntext direkt in das Textfeld.",
            "Die Lernstruktur baut dann auf Definition, Zusammenhang, Beispiel und Transfer auf.",
            "Wiederhole das Thema aktiv in eigenen Worten und pruefe dich mit einer Frage an dich selbst.",
        ]

    core_points = [_clean_sentence(point) for point in core_points if _clean_sentence(point)]
    if mode == "kurz":
        section_count = 3
    elif mode == "lang":
        section_count = min(8, max(5, ceil(len(core_points) / 1.25)))
    else:
        section_count = min(6, max(4, ceil(len(core_points) / 2)))

    headline = _clean_sentence(title.strip()) or "Lernzusammenfassung"
    goal = _clean_sentence(learning_goal.strip()) or "Verstehen, merken und anwenden"
    keyline = ", ".join(keywords[:4]) if keywords else "Grundidee, Fachbegriffe, Anwendung"
    excerpt = _build_context_excerpt(core_points, limit=8)
    section_groups = _chunk_list(excerpt, section_count)

    outline = [
        {
            "title": f"Einstieg: {headline}",
            "body": (
                f"Lernziel: {goal}. "
                f"Wir ordnen das Thema zuerst grob ein, dann gehen wir in die Details. "
                f"Wichtige Begriffe: {keyline}."
            ),
            "narration": (
                f"Willkommen zum Thema {headline}. "
                f"Heute geht es darum, das Lernziel {goal} sicher zu verstehen. "
                f"Merke dir am Anfang vor allem diese Begriffe: {keyline}."
            ),
            "scene_type": "intro",
            "bullets": [
                f"Thema: {headline}",
                f"Lernziel: {goal}",
                f"Schluesselbegriffe: {keyline}",
            ],
        }
    ]

    for index, group in enumerate(section_groups):
        first_point = group[0]
        second_point = group[1] if len(group) > 1 else group[0]
        group_keywords = _extract_keywords(" ".join(group), max_words=3)
        group_label = ", ".join(group_keywords) if group_keywords else f"Teil {index + 1}"
        if index % 3 == 0:
            scene_type = "concept"
        elif index % 3 == 1:
            scene_type = "example"
        else:
            scene_type = "practice"

        outline.append(
            {
                "title": f"Abschnitt {index + 1}: {group_label}",
                "body": (
                    f"Grundidee: {first_point}. "
                    f"Darauf baut der naechste Gedanke auf: {second_point}."
                ),
                "narration": (
                    f"In Abschnitt {index + 1} schauen wir zuerst auf die Grundidee: {first_point}. "
                    f"Dann loesen wir den zweiten Gedanken auf: {second_point}."
                ),
                "scene_type": scene_type,
                "bullets": group[:4],
            }
        )

    outline.append(
        {
            "title": "Aktives Lernen",
            "body": (
                "Stelle dir selbst drei Fragen: Was ist die Grundidee, wie haengt es zusammen und wo wird es angewendet?"
            ),
            "narration": (
                "Jetzt wird es aktiv: Beantworte drei Fragen fuer dich selbst. "
                "Was ist die Grundidee, wie haengt alles zusammen und wo kannst du es anwenden?"
            ),
            "scene_type": "practice",
            "bullets": [
                "Was ist die Kernidee?",
                "Wie haengt das Thema zusammen?",
                "Wo kann ich es anwenden?",
            ],
        }
    )

    outline.append(
        {
            "title": "Kurzfazit",
            "body": (
                "Merke dir den roten Faden: verstehe die Grundidee, ordne Details sinnvoll ein und pruefe dich mit einer eigenen Erklaerung."
            ),
            "narration": (
                "Zum Schluss noch einmal kompakt: Grundidee verstehen, Details einordnen und mit einer eigenen Erklaerung testen."
            ),
            "scene_type": "recap",
            "bullets": [
                "Grundidee verstehen",
                "Details ordnen",
                "Mit eigenen Worten erklaeren",
            ],
        }
    )

    return outline
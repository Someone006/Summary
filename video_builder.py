import asyncio
import hashlib
import math
import os
import random
import re
import subprocess
from pathlib import Path
from typing import Optional

from gtts import gTTS
from moviepy.editor import AudioFileClip, CompositeVideoClip, ImageClip, VideoFileClip, concatenate_videoclips, vfx
from PIL import Image, ImageDraw, ImageFont
from proglog import ProgressBarLogger

try:
    import pyttsx3
except ImportError:
    pyttsx3 = None

try:
    import edge_tts
except ImportError:
    edge_tts = None


if not hasattr(Image, "ANTIALIAS"):
    Image.ANTIALIAS = Image.Resampling.LANCZOS


WIDTH = 960
HEIGHT = 540

PALETTE = [
    (18, 28, 50),
    (14, 48, 59),
    (69, 46, 26),
    (26, 52, 36),
    (58, 36, 70),
]

TYPE_ACCENTS = {
    "intro": (248, 172, 74),
    "concept": (110, 192, 255),
    "example": (124, 223, 170),
    "practice": (250, 132, 147),
    "recap": (255, 213, 118),
}

CARD_BG = (13, 18, 28, 235)
CARD_EDGE = (244, 240, 229, 210)


class _RenderProgressLogger(ProgressBarLogger):
    def __init__(self, progress_callback):
        super().__init__()
        self._progress_callback = progress_callback

    def bars_callback(self, bar, attr, value, old_value=None):
        super().bars_callback(bar, attr, value, old_value)
        if not self._progress_callback:
            return
        if bar != "t" or attr != "index":
            return

        total = int((self.bars.get("t") or {}).get("total") or 0)
        current = int(value or 0)
        if total > 0:
            self._progress_callback("encoding", current, total)


def _pick_probe(path: Path) -> tuple[float, int]:
    size = path.stat().st_size if path.exists() else 0
    duration = 0.0
    if not path.exists() or size <= 0:
        return duration, size
    try:
        with AudioFileClip(str(path)) as clip:
            duration = float(clip.duration or 0.0)
    except Exception:
        duration = 0.0
    return duration, size


def _score_audio_file(path: Path, target_words: int) -> float:
    duration, size = _pick_probe(path)
    if duration <= 0 or size <= 0:
        return -1.0

    expected = max(2.0, target_words / 2.6)
    duration_fit = max(0.0, 1.0 - min(1.0, abs(duration - expected) / expected))
    bitrate_like = size / max(duration, 0.1)
    bitrate_score = min(1.0, bitrate_like / 18000.0)
    return duration_fit * 0.6 + bitrate_score * 0.4


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf",
    ]
    for font_path in candidates:
        if Path(font_path).exists():
            return ImageFont.truetype(font_path, size=size)
    return ImageFont.load_default()


def _wrap_text(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.ImageFont, max_width: int) -> str:
    words = text.split()
    lines = []
    current = ""

    for word in words:
        candidate = f"{current} {word}".strip()
        if draw.textlength(candidate, font=font) <= max_width:
            current = candidate
        else:
            if current:
                lines.append(current)
            current = word

    if current:
        lines.append(current)

    return "\n".join(lines)


def _mix_color(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return (
        int(a[0] + (b[0] - a[0]) * t),
        int(a[1] + (b[1] - a[1]) * t),
        int(a[2] + (b[2] - a[2]) * t),
    )


def _slide_seed(index: int, slide: dict) -> int:
    source = f"{index}:{slide.get('title', '')}:{slide.get('body', '')}:{slide.get('scene_type', '')}"
    digest = hashlib.sha256(source.encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def _create_scene_background(index: int, slide: dict, output_path: Path) -> None:
    seed = _slide_seed(index, slide)
    rng = random.Random(seed)

    accent = TYPE_ACCENTS.get(slide.get("scene_type", "concept"), TYPE_ACCENTS["concept"])
    c1 = PALETTE[index % len(PALETTE)]
    c2 = _mix_color(c1, accent, 0.45)
    c3 = PALETTE[(index + 2) % len(PALETTE)]

    bg = Image.new("RGB", (WIDTH, HEIGHT), c1)
    pixels = bg.load()
    for y in range(HEIGHT):
        v = y / max(1, HEIGHT - 1)
        base = _mix_color(c1, c2, v)
        for x in range(WIDTH):
            h = x / max(1, WIDTH - 1)
            pixels[x, y] = _mix_color(base, c3, h * 0.32)

    draw = ImageDraw.Draw(bg)
    for _ in range(10):
        cx = rng.randint(-120, WIDTH + 120)
        cy = rng.randint(-90, HEIGHT + 90)
        radius = rng.randint(75, 220)
        tone = _mix_color(accent, (250, 240, 216), rng.uniform(0.08, 0.34))
        for ring in range(4):
            inflate = ring * 14
            draw.ellipse(
                (cx - radius - inflate, cy - radius - inflate, cx + radius + inflate, cy + radius + inflate),
                outline=(*tone, 255),
                width=max(1, 6 - ring),
            )

    for x in range(0, WIDTH, 96):
        draw.line((x, 0, x + 120, HEIGHT), fill=(255, 255, 255, 18), width=1)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    bg.save(output_path)


def _draw_sticker_figure(draw: ImageDraw.ImageDraw, x: int, y: int, scale: float, accent: tuple[int, int, int]) -> None:
    body_w = int(120 * scale)
    body_h = int(150 * scale)
    head_r = int(42 * scale)

    draw.ellipse(
        (x - head_r, y - body_h - head_r * 2, x + head_r, y - body_h),
        fill=(248, 232, 205, 240),
        outline=(28, 22, 18),
        width=3,
    )
    draw.rounded_rectangle(
        (x - body_w // 2, y - body_h, x + body_w // 2, y),
        radius=int(18 * scale),
        fill=(*accent, 240),
        outline=(18, 18, 18),
        width=3,
    )

    arm_y = y - int(body_h * 0.58)
    draw.line((x - body_w // 2, arm_y, x - body_w // 2 - int(58 * scale), arm_y - int(22 * scale)), fill=(20, 20, 20), width=5)
    draw.line((x + body_w // 2, arm_y, x + body_w // 2 + int(60 * scale), arm_y - int(16 * scale)), fill=(20, 20, 20), width=5)

    eye_y = y - body_h - int(head_r * 1.2)
    draw.ellipse((x - int(16 * scale), eye_y - 6, x - int(8 * scale), eye_y + 2), fill=(25, 25, 25))
    draw.ellipse((x + int(8 * scale), eye_y - 6, x + int(16 * scale), eye_y + 2), fill=(25, 25, 25))
    draw.arc((x - int(14 * scale), eye_y + 8, x + int(14 * scale), eye_y + int(20 * scale)), start=10, end=170, fill=(30, 20, 20), width=3)


def _draw_bullets(draw: ImageDraw.ImageDraw, bullets: list[str], font: ImageFont.ImageFont, x: int, y: int, width: int, accent: tuple[int, int, int]) -> int:
    current_y = y
    for bullet in bullets[:4]:
        lines = _wrap_text(draw, bullet, font, max_width=width - 44).split("\n")
        draw.rounded_rectangle((x, current_y + 4, x + 18, current_y + 22), radius=5, fill=accent)
        draw.multiline_text((x + 30, current_y), "\n".join(lines), fill=(239, 236, 228), font=font, spacing=4)
        current_y += 34 + (len(lines) - 1) * 22
    return current_y


def _create_slide_image(slide: dict, index: int, total: int, output_path: Path) -> None:
    image = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)

    accent = TYPE_ACCENTS.get(slide.get("scene_type", "concept"), TYPE_ACCENTS["concept"])
    title_font = _load_font(41)
    body_font = _load_font(26)
    bullet_font = _load_font(24)
    meta_font = _load_font(18)

    draw.rounded_rectangle([(42, 42), (918, 498)], radius=28, fill=CARD_BG, outline=CARD_EDGE, width=3)
    draw.rounded_rectangle([(62, 62), (310, 114)], radius=18, fill=(*accent, 255))
    draw.text((82, 74), slide.get("scene_type", "Lernkarte").upper(), fill=(16, 18, 24), font=meta_font)

    wrapped_title = _wrap_text(draw, slide.get("title", ""), title_font, max_width=770)
    title_y = 132 if len(wrapped_title.split("\n")) <= 2 else 116
    draw.multiline_text((82, title_y), wrapped_title, fill=(248, 245, 236), font=title_font, spacing=8)

    body_text = slide.get("body", "")
    wrapped_body = _wrap_text(draw, body_text, body_font, max_width=770)
    draw.multiline_text((82, 236), wrapped_body, fill=(227, 223, 214), font=body_font, spacing=9)

    bullets = slide.get("bullets", [])
    if bullets:
        draw.text((82, 326), "Kernpunkte", fill=(*accent, 255), font=meta_font)
        _draw_bullets(draw, bullets, bullet_font, 82, 350, 770, accent)

    draw.text((82, 456), f"Slide {index + 1}/{total}", fill=(243, 238, 228), font=meta_font)
    hint = slide.get("visual_hint", "")
    if hint:
        hint_text = _wrap_text(draw, hint, meta_font, max_width=280)
        draw.rounded_rectangle([(660, 438), (888, 492)], radius=18, fill=(255, 255, 255, 20), outline=(255, 255, 255, 52), width=1)
        draw.multiline_text((678, 450), hint_text, fill=(232, 230, 224), font=meta_font, spacing=3)

    image.save(output_path)


def _create_scene_overlay(index: int, slide: dict, output_path: Path) -> None:
    seed = _slide_seed(index, slide) + 99
    rng = random.Random(seed)
    overlay = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    accent = TYPE_ACCENTS.get(slide.get("scene_type", "concept"), TYPE_ACCENTS["concept"])
    base_x = rng.randint(125, 250)
    base_y = rng.randint(360, 465)
    _draw_sticker_figure(draw, base_x, base_y, rng.uniform(0.92, 1.12), accent)

    for i in range(4):
        ox = rng.randint(425, 840)
        oy = rng.randint(76, 390)
        w = rng.randint(120, 220)
        h = rng.randint(48, 98)
        col = _mix_color(accent, (245, 240, 226), 0.25 + 0.1 * i)
        draw.rounded_rectangle((ox, oy, ox + w, oy + h), radius=18, fill=(*col, 170), outline=(20, 20, 20, 220), width=2)
        draw.line((ox + 20, oy + h // 2, ox + w - 20, oy + h // 2), fill=(20, 20, 20, 120), width=2)

    for _ in range(7):
        cx = rng.randint(80, WIDTH - 80)
        cy = rng.randint(60, HEIGHT - 60)
        size = rng.randint(18, 36)
        draw.regular_polygon((cx, cy, size), n_sides=3 + rng.randint(0, 2), rotation=rng.uniform(0, 180), fill=(255, 255, 255, 70))

    overlay.save(output_path)


def _build_audio_with_pyttsx3(text: str, output_path: Path) -> Optional[Path]:
    if pyttsx3 is None:
        return None

    try:
        engine = pyttsx3.init()
        engine.setProperty("rate", 165)
        engine.save_to_file(text, str(output_path))
        engine.runAndWait()
        engine.stop()
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path
    except Exception:
        return None

    return None


def _build_audio_with_espeak(text: str, output_path: Path) -> Optional[Path]:
    try:
        subprocess.run(
            ["espeak-ng", "-v", "de", "-s", "155", "-w", str(output_path), text],
            check=True,
            capture_output=True,
            text=True,
        )
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path
    except Exception:
        return None

    return None


async def _build_audio_with_edge_tts_async(text: str, output_path: Path) -> Optional[Path]:
    if edge_tts is None:
        return None

    try:
        cleaned = re.sub(r"\s+", " ", text.replace("\n", " ")).strip()
        communicate = edge_tts.Communicate(
            cleaned,
            voice="de-DE-KatjaNeural",
            rate="-2%",
            pitch="+0Hz",
        )
        await communicate.save(str(output_path))
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path
    except Exception:
        return None

    return None


def _build_audio_with_edge_tts(text: str, output_path: Path) -> Optional[Path]:
    try:
        return asyncio.run(_build_audio_with_edge_tts_async(text, output_path))
    except Exception:
        return None


def _build_audio_with_gtts(text: str, output_path: Path) -> Optional[Path]:
    try:
        tts = gTTS(text=text, lang="de")
        tts.save(str(output_path))
        if output_path.exists() and output_path.stat().st_size > 0:
            return output_path
    except Exception:
        return None

    return None


def _detect_best_api(text: str, workspace: Path) -> str:
    if os.getenv("FORCE_LOCAL_TTS", "0").strip() == "1":
        return "local"
    if os.getenv("DISABLE_ONLINE_TTS", "0").strip() == "1":
        return "local"

    probe_text = re.sub(r"\s+", " ", text).strip()
    if not probe_text:
        return "edge"

    sample = probe_text[:360]
    words = len(sample.split())

    edge_path = workspace / "tts_probe_edge.mp3"
    gtts_path = workspace / "tts_probe_gtts.mp3"

    edge_ok = _build_audio_with_edge_tts(sample, edge_path)
    gtts_ok = _build_audio_with_gtts(sample, gtts_path)

    edge_score = _score_audio_file(edge_path, words) if edge_ok else -1.0
    gtts_score = _score_audio_file(gtts_path, words) if gtts_ok else -1.0

    choice = "edge" if edge_score >= gtts_score else "gtts"
    if edge_score < 0 and gtts_score < 0:
        choice = "local"

    edge_path.unlink(missing_ok=True)
    gtts_path.unlink(missing_ok=True)
    return choice


def _build_audio(text: str, output_path: Path, preferred_api: str = "edge") -> Optional[Path]:
    primary_target = output_path.with_suffix(".mp3")

    if preferred_api == "local":
        order = ["local"]
    else:
        order = [preferred_api, "edge", "gtts"]
    ordered_unique: list[str] = []
    for item in order:
        if item not in ordered_unique:
            ordered_unique.append(item)

    for provider in ordered_unique:
        if provider == "edge":
            edge_audio = _build_audio_with_edge_tts(text, primary_target)
            if edge_audio:
                return edge_audio
        elif provider == "gtts":
            gtts_audio = _build_audio_with_gtts(text, primary_target)
            if gtts_audio:
                return gtts_audio

    local_target = output_path.with_suffix(".wav")
    pyttsx_audio = _build_audio_with_pyttsx3(text, local_target)
    if pyttsx_audio:
        return pyttsx_audio

    espeak_audio = _build_audio_with_espeak(text, local_target)
    if espeak_audio:
        return espeak_audio

    return None


def _compose_animated_clip(background_path: Path, overlay_path: Path, card_path: Path, duration: float) -> CompositeVideoClip:
    bg = ImageClip(str(background_path)).set_duration(duration)
    bg = bg.resize(lambda t: 1.0 + 0.06 * (t / max(duration, 0.1)))

    overlay = ImageClip(str(overlay_path)).set_duration(duration)
    overlay = overlay.set_position(
        lambda t: (
            int(16 * math.sin((t / max(duration, 0.1)) * math.pi * 2.1)),
            int(10 * math.cos((t / max(duration, 0.1)) * math.pi * 1.7)),
        )
    )
    overlay = overlay.resize(lambda t: 1.0 + 0.035 * math.sin((t / max(duration, 0.1)) * math.pi * 1.4))

    card = ImageClip(str(card_path)).set_duration(duration)
    card = card.resize(lambda t: 0.94 + 0.05 * (t / max(duration, 0.1)))
    card = card.set_position(lambda t: ("center", int(14 * math.sin((t / max(duration, 0.1)) * math.pi))))

    clip = CompositeVideoClip([bg, overlay, card], size=(WIDTH, HEIGHT))
    clip = clip.fx(vfx.fadein, 0.25).fx(vfx.fadeout, 0.3)
    return clip


def build_summary_video(
    outline: list[dict],
    output_video: Path,
    workspace: Path,
    source_images: Optional[list[Path]] = None,
    progress_callback=None,
) -> None:
    temp_output = output_video.with_suffix(".tmp.mp4")
    clips = []
    max_total_duration = 90 * 60
    estimated_durations: list[float] = []
    probe_text = " ".join((slide.get("narration") or slide.get("body") or "") for slide in outline[:2]).strip()
    preferred_api = _detect_best_api(probe_text, workspace)
    print(f"[INFO] Selected TTS provider: {preferred_api}")

    for index, slide in enumerate(outline):
        try:
            slide_img = workspace / f"slide_{index:02d}_card.png"
            slide_bg = workspace / f"slide_{index:02d}_bg.jpg"
            slide_overlay = workspace / f"slide_{index:02d}_overlay.png"
            slide_audio = workspace / f"slide_{index:02d}_audio"

            _create_slide_image(slide, index, len(outline), slide_img)
            _create_scene_background(index, slide, slide_bg)
            _create_scene_overlay(index, slide, slide_overlay)

            narration = slide.get("narration") or f"{slide['title']}. {slide['body']}"
            audio_path = _build_audio(narration, slide_audio, preferred_api=preferred_api)

            base_duration = max(4.8, len(narration.split()) / 2.7)
            clip = _compose_animated_clip(slide_bg, slide_overlay, slide_img, base_duration)

            if not audio_path:
                print(f"[WARNING] Audio generation failed for slide {index + 1}, using silent fallback")
                clips.append(clip)
                estimated_durations.append(base_duration)
                if progress_callback:
                    progress_callback("slides", index + 1, len(outline))
                continue

            audio_clip = AudioFileClip(str(audio_path))
            audio_duration = float(audio_clip.duration or base_duration)
            estimated_durations.append(audio_duration)
            clip = clip.set_audio(audio_clip).set_duration(audio_duration)
            clips.append(clip)
            if progress_callback:
                progress_callback("slides", index + 1, len(outline))
        except Exception as exc:
            print(f"[ERROR] Building slide {index + 1} failed: {exc}")
            raise

    if not clips:
        raise RuntimeError("Keine Slides konnten erstellt werden")

    total_estimated = sum(estimated_durations)
    if total_estimated > max_total_duration and total_estimated > 0:
        scale = max_total_duration / total_estimated
        adjusted_clips = []
        for clip in clips:
            new_duration = max(4.0, clip.duration * scale)
            if clip.audio is not None:
                clip.audio = clip.audio.set_duration(new_duration)
            adjusted_clips.append(clip.set_duration(new_duration))
        clips = adjusted_clips

    try:
        final = concatenate_videoclips(clips, method="compose", padding=-0.18)
        logger = _RenderProgressLogger(progress_callback) if progress_callback else None
        final.write_videofile(
            str(temp_output),
            codec="libx264",
            audio_codec="aac",
            fps=20,
            threads=4,
            preset="ultrafast",
            verbose=False,
            logger=logger,
        )

        final.close()
        for clip in clips:
            if clip.audio is not None:
                clip.audio.close()
            clip.close()

        try:
            with VideoFileClip(str(temp_output)) as validation_clip:
                if validation_clip.duration is None or validation_clip.duration <= 0:
                    raise RuntimeError("Erstellte MP4 hat keine gueltige Dauer")
                _ = validation_clip.get_frame(0)
        except Exception as validation_error:
            if temp_output.exists():
                temp_output.unlink(missing_ok=True)
            raise RuntimeError(f"Erstellte MP4 konnte nicht validiert werden: {validation_error}")

        if progress_callback:
            progress_callback("finalizing", 1, 1)
        temp_output.replace(output_video)
    except Exception as exc:
        if temp_output.exists():
            temp_output.unlink(missing_ok=True)
        print(f"[ERROR] Video writing failed: {exc}")
        raise
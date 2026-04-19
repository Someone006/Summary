import os
import shutil
import threading
import traceback
import uuid
from pathlib import Path

from flask import Flask, jsonify, render_template, request, send_from_directory
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

from internet_sources import fetch_web_context
from local_ai_provider import check_ollama_connection
from summary_engine import build_teaching_outline, extract_source_text, IMAGE_SUFFIXES
from video_builder import build_summary_video


BASE_DIR = Path(__file__).parent.resolve()
UPLOAD_DIR = BASE_DIR / "uploads"
OUTPUT_DIR = BASE_DIR / "outputs"
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "bmp", "tif", "tiff", "pdf", "txt", "md", "docx"}

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = int(os.getenv("MAX_CONTENT_LENGTH_MB", "250")) * 1024 * 1024

JOBS: dict[str, dict] = {}


for directory in [UPLOAD_DIR, OUTPUT_DIR]:
    directory.mkdir(parents=True, exist_ok=True)


def _is_allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def _set_job(job_id: str, **fields) -> None:
    job = JOBS.get(job_id, {})
    job.update(fields)
    JOBS[job_id] = job


def _summarize_sources(source_paths: list[Path], text_length: int, web_count: int = 0) -> dict:
    counts = {"images": 0, "documents": 0, "text": 0}
    for source_path in source_paths:
        suffix = source_path.suffix.lower()
        if suffix in IMAGE_SUFFIXES:
            counts["images"] += 1
        elif suffix == ".pdf" or suffix == ".docx":
            counts["documents"] += 1
        elif suffix in {".txt", ".md", ".rst", ".csv", ".log"}:
            counts["text"] += 1

    return {
        "fileCount": len(source_paths),
        "sourceCounts": counts,
        "webSources": web_count,
        "textCharacters": text_length,
    }


def _process_job(
    job_id: str,
    saved_sources: list[Path],
    source_text: str,
    title: str,
    goal: str,
    mode: str,
    web_urls: list[str],
    job_output_dir: Path,
) -> None:
    try:
        def _render_progress_callback(phase: str, current: int, total: int) -> None:
            total_safe = max(1, int(total or 1))
            current_safe = max(0, min(int(current or 0), total_safe))

            if phase == "slides":
                progress = 72 + int((current_safe / total_safe) * 18)
                message = f"Video wird vorbereitet ({current_safe}/{total_safe})"
            elif phase == "encoding":
                progress = 90 + int((current_safe / total_safe) * 9)
                message = f"Video wird exportiert ({current_safe}/{total_safe})"
            elif phase == "finalizing":
                progress = 99
                message = "Video wird finalisiert"
            else:
                return

            _set_job(job_id, progress=min(99, max(72, progress)), message=message)

        _set_job(job_id, status="running", progress=12, message="Material wird gelesen")

        source_texts: list[str] = []
        image_paths: list[Path] = []

        if source_text.strip():
            source_texts.append(source_text.strip())

        for source_path in saved_sources:
            if source_path.suffix.lower() in IMAGE_SUFFIXES:
                image_paths.append(source_path)
            extracted = extract_source_text(source_path)
            if extracted:
                source_texts.append(extracted)

        _set_job(job_id, progress=24, message="Internetquellen werden geprueft")
        web_contexts = fetch_web_context(web_urls)
        if web_contexts:
            source_texts.extend(web_contexts)

        combined_length = len(" ".join(source_texts).strip())
        if combined_length < 80 and not image_paths:
            raise ValueError("Zu wenig verwertbarer Inhalt. Bitte lade klarere Dateien hoch oder nutze mehr Text.")

        _set_job(job_id, progress=42, message="Lernstruktur wird aufgebaut")
        outline = build_teaching_outline(
            source_texts,
            title=title,
            learning_goal=goal,
            mode=mode,
            source_images=image_paths,
        )

        if not outline or not isinstance(outline, list):
            raise ValueError("Outline generation returned invalid data")
        if len(outline) < 3:
            raise ValueError(f"Outline has only {len(outline)} slides, need at least 3")

        _set_job(job_id, progress=72, message="Video wird gerendert")
        output_video = job_output_dir / "summary.mp4"
        build_summary_video(
            outline=outline,
            output_video=output_video,
            workspace=job_output_dir,
            source_images=image_paths,
            progress_callback=_render_progress_callback,
        )

        if not output_video.exists():
            raise RuntimeError("Video file was not created")
        if output_video.stat().st_size < 1000:
            raise RuntimeError("Video file is corrupted or empty")

        _set_job(
            job_id,
            status="completed",
            progress=100,
            message="Fertig",
            downloadUrl=f"/download/{job_id}/summary.mp4",
            slides=outline,
            sourceSummary=_summarize_sources(saved_sources, combined_length, web_count=len(web_contexts)),
        )
    except Exception as exc:
        print(f"[JOB {job_id}] ERROR: {type(exc).__name__}: {exc}")
        print(traceback.format_exc())
        error_msg = str(exc)
        if "audio" in error_msg.lower():
            error_msg = "Audio-Generierung fehlgeschlagen. Bitte installiere espeak-ng oder stelle Internet zur Verfuegung."
        _set_job(job_id, status="failed", progress=100, message="Fehler", error=f"Fehler: {error_msg}")


@app.errorhandler(400)
def bad_request(e):
    return jsonify({"error": f"Bad Request: {str(e)}"}), 400


@app.errorhandler(413)
def request_too_large(e):
    return (
        jsonify(
            {
                "error": (
                    "Die hochgeladenen Dateien sind zusammen zu groß. "
                    "Bitte nutze kleinere Dateien oder weniger Seiten."
                )
            }
        ),
        413,
    )


@app.errorhandler(404)
def not_found(e):
    return jsonify({"error": "Not Found"}), 404


@app.errorhandler(500)
def internal_error(e):
    print(f"[ERROR 500] {e}")
    print(traceback.format_exc())
    return jsonify({"error": "Internal Server Error"}), 500


@app.route("/")
def index():
    return render_template("index.html")


@app.post("/api/generate")
def generate_video():
    job_upload_dir = None
    job_output_dir = None

    try:
        input_mode = request.form.get("input_mode", "materials").strip().lower()
        files = request.files.getlist("materials") or request.files.getlist("images")
        source_text = request.form.get("source_text", "").strip()
        title = request.form.get("title", "").strip()
        goal = request.form.get("goal", "").strip()
        mode = request.form.get("mode", "mittel").strip().lower()
        raw_web_urls = request.form.get("web_urls", "").strip()
        web_urls = [line.strip() for line in raw_web_urls.splitlines() if line.strip()]
        web_urls = web_urls[:6]

        if input_mode not in {"materials", "images", "text"}:
            return jsonify({"error": "Ungültiger Eingabemodus."}), 400

        if input_mode == "text":
            if len(source_text) < 80:
                return jsonify({"error": "Bitte gib mindestens 80 Zeichen Text ein."}), 400
            valid_files = []
        else:
            if not files:
                return jsonify({"error": "Bitte lade mindestens eine Datei hoch."}), 400

            valid_files = [file for file in files if file and file.filename and _is_allowed_file(file.filename)]
            if not valid_files:
                return jsonify({"error": "Erlaubt sind Bilder, PDFs, TXT, MD und DOCX."}), 400
            if len(valid_files) > 30:
                return jsonify({"error": "Maximal 30 Dateien pro Auftrag erlaubt."}), 400

        job_id = uuid.uuid4().hex[:12]
        job_upload_dir = UPLOAD_DIR / job_id
        job_output_dir = OUTPUT_DIR / job_id
        job_upload_dir.mkdir(parents=True, exist_ok=True)
        job_output_dir.mkdir(parents=True, exist_ok=True)

        saved_sources: list[Path] = []
        if input_mode in {"materials", "images"}:
            for index, file in enumerate(valid_files):
                original = secure_filename(file.filename) or f"file_{index + 1}.bin"
                source_name = f"{index + 1:03d}_{original}"
                source_path = job_upload_dir / source_name
                file.save(source_path)
                saved_sources.append(source_path)

        _set_job(
            job_id,
            status="queued",
            progress=5,
            message=(
                "Text empfangen, Verarbeitung startet"
                if input_mode == "text"
                else "Upload abgeschlossen, Verarbeitung startet"
            ),
        )

        thread = threading.Thread(
            target=_process_job,
            args=(job_id, saved_sources, source_text, title, goal, mode, web_urls, job_output_dir),
            daemon=True,
        )
        thread.start()

        return (
            jsonify(
                {
                    "jobId": job_id,
                    "statusUrl": f"/api/status/{job_id}",
                    "status": "queued",
                    "progress": 5,
                }
            ),
            202,
        )
    except RequestEntityTooLarge:
        return (
            jsonify(
                {
                    "error": (
                        "Die hochgeladenen Dateien sind zusammen zu groß. "
                        "Bitte nutze kleinere Dateien oder weniger Seiten."
                    )
                }
            ),
            413,
        )
    except Exception as exc:
        print(f"[ERROR] Exception in generate_video: {type(exc).__name__}: {exc}")
        print(traceback.format_exc())

        if job_upload_dir:
            shutil.rmtree(job_upload_dir, ignore_errors=True)
        if job_output_dir:
            shutil.rmtree(job_output_dir, ignore_errors=True)

        error_msg = str(exc)
        if "audio" in error_msg.lower():
            error_msg = "Audio-Generierung fehlgeschlagen. Bitte installiere espeak-ng oder stelle Internet zur Verfuegung."

        return jsonify({"error": f"Fehler: {error_msg}"}), 500


@app.get("/api/status/<job_id>")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Job nicht gefunden"}), 404
    return jsonify(job), 200


@app.get("/download/<job_id>/<filename>")
def download_file(job_id: str, filename: str):
    try:
        safe_name = secure_filename(filename)
        job_dir = OUTPUT_DIR / job_id
        if safe_name == "summary.mp4":
            final_path = job_dir / "summary.mp4"
            temp_path = job_dir / "summary.tmp.mp4"
            if not final_path.exists() and temp_path.exists() and temp_path.stat().st_size > 1000:
                temp_path.replace(final_path)
        return send_from_directory(OUTPUT_DIR / job_id, safe_name, as_attachment=True)
    except Exception as exc:
        print(f"[ERROR] Download failed: {exc}")
        return jsonify({"error": "Datei nicht gefunden"}), 404


@app.get("/api/local-ai-health")
def local_ai_health():
    return jsonify(check_ollama_connection()), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=True)
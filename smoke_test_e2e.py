import json
import os
import time
from pathlib import Path

os.environ.setdefault("FORCE_LOCAL_TTS", "1")

from app import app

TEST_TEXT = (
    "Neuronale Netze bestehen aus Eingaben, versteckten Schichten und Ausgaben. "
    "Beim Training werden Gewichte durch Gradientenverfahren angepasst, um den Fehler zu reduzieren. "
    "Aktivierungsfunktionen wie ReLU helfen dabei, nichtlineare Zusammenhaenge zu modellieren. "
    "Regularisierung wie Dropout reduziert Overfitting und verbessert die Generalisierung auf neue Daten. "
    "Die Lernrate steuert, wie schnell das Modell lernt, und beeinflusst Stabilitaet und Konvergenz. "
    "Batch-Normalisierung stabilisiert den Lernprozess und erlaubt oft hoehere Lernraten. "
)


def run_once(iteration: int):
    client = app.test_client()
    payload = {
        "input_mode": "text",
        "title": f"Testlauf {iteration} - Neuronale Netze",
        "goal": "Konzepte verstehen und in Klausuraufgaben anwenden",
        "mode": "kurz",
        "source_text": TEST_TEXT,
        "web_urls": "https://de.wikipedia.org/wiki/K%C3%BCnstliches_neuronales_Netz",
    }

    response = client.post("/api/generate", data=payload)
    assert response.status_code == 202, f"generate failed: {response.status_code} {response.data!r}"
    data = response.get_json()
    assert data and "jobId" in data and "statusUrl" in data, f"invalid generate response: {data}"

    job_id = data["jobId"]
    status_url = data["statusUrl"]

    final = None
    deadline = time.time() + 420
    while time.time() < deadline:
        status_resp = client.get(status_url)
        assert status_resp.status_code == 200, f"status failed: {status_resp.status_code}"
        status = status_resp.get_json() or {}
        state = status.get("status")
        if state in {"completed", "failed"}:
            final = status
            break
        time.sleep(1.5)

    assert final is not None, "timeout waiting for completion"
    assert final.get("status") == "completed", f"job failed: {json.dumps(final, ensure_ascii=False)}"
    assert final.get("downloadUrl"), "downloadUrl missing"
    assert isinstance(final.get("slides"), list) and len(final["slides"]) >= 3, "too few slides"

    video_path = Path("/workspaces/Summary/outputs") / job_id / "summary.mp4"
    assert video_path.exists(), f"video missing: {video_path}"
    assert video_path.stat().st_size > 1000, f"video too small: {video_path.stat().st_size}"

    summary = final.get("sourceSummary") or {}
    web_sources = int(summary.get("webSources", 0))

    return {
        "jobId": job_id,
        "videoSize": video_path.stat().st_size,
        "slides": len(final["slides"]),
        "webSources": web_sources,
    }


def main():
    runs = int(os.getenv("SMOKE_RUNS", "3"))
    results = []
    for i in range(1, runs + 1):
        result = run_once(i)
        results.append(result)
        print(f"RUN {i}: {json.dumps(result, ensure_ascii=False)}", flush=True)

    print("ALL_RUNS_OK", flush=True)


if __name__ == "__main__":
    main()

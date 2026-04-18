from pathlib import Path
import uuid

from summary_engine import build_teaching_outline
from video_builder import build_summary_video

base = Path('/workspaces/Summary')
images = sorted(base.glob('WhatsApp Image 2026-04-16 at *.jpeg'))[:5]
if not images:
    raise SystemExit('Keine WhatsApp-Bilder gefunden.')

job_id = f"wa_best_{uuid.uuid4().hex[:6]}"
out_dir = base / 'outputs' / job_id
up_dir = base / 'uploads' / job_id
out_dir.mkdir(parents=True, exist_ok=True)
up_dir.mkdir(parents=True, exist_ok=True)

saved_images = []
for i, src in enumerate(images, start=1):
    dst = up_dir / f"{i:03d}_{src.name}"
    dst.write_bytes(src.read_bytes())
    saved_images.append(dst)

outline = build_teaching_outline(
    page_texts=[],
    title='Buchkapitel Zusammenfassung',
    learning_goal='Verstehen, wiedergeben und in Aufgaben anwenden',
    mode='kurz',
    source_images=saved_images,
)

video_path = out_dir / 'summary.mp4'
build_summary_video(
    outline=outline,
    output_video=video_path,
    workspace=out_dir,
    source_images=saved_images,
)

print(f'JOB_ID={job_id}', flush=True)
print(f'VIDEO={video_path}', flush=True)
print(f'SLIDES={len(outline)}', flush=True)
print(f'SIZE={video_path.stat().st_size if video_path.exists() else 0}', flush=True)

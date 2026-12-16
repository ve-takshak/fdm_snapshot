"""Lightweight, standalone thumbnail builder for captured screenshots.

Stores small WebP thumbnails in ``.thumbs/`` inside each run folder and writes a ``.done``
marker once every image in a finished run has a thumbnail, so subsequent scans skip
completed runs in one check without extra database tables.
"""
import os
import threading
from datetime import datetime, timezone

from PIL import Image

import db

THUMBS_DIR_NAME = ".thumbs"
THUMB_DONE_NAME = ".done"
THUMB_WIDTH = 300
THUMB_MAX_RATIO = 0.85
THUMB_QUALITY = 80
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp")

_lock = threading.Lock()
_state = {
    "running": False,
    "processed": 0,
    "job_total": 0,
    "created": 0,
    "failed": 0,
    "last_run_at": "",
    "last_error": "",
}


def thumb_rel_path(rel_shot_path):
    """Map ``<folder>/<name>.png`` -> ``<folder>/.thumbs/<name>.webp``."""
    parts = [p for p in str(rel_shot_path).replace("\\", "/").split("/") if p]
    if not parts:
        return ""
    stem = os.path.splitext(parts[-1])[0] + ".webp"
    return "/".join(parts[:-1] + [THUMBS_DIR_NAME, stem])


def thumb_path_for(run_dir, filename):
    """The thumbnail of a screenshot; one in a sub-folder (Tapo collections) has it in that folder's .thumbs."""
    parts = [p for p in filename.replace("\\", "/").split("/") if p]
    stem = os.path.splitext(parts[-1])[0] + ".webp"
    return os.path.join(run_dir, *parts[:-1], THUMBS_DIR_NAME, stem)


def make_thumb(src_path, dst_path):
    """Create a top-cropped WebP thumbnail from ``src_path`` at ``dst_path``."""
    os.makedirs(os.path.dirname(dst_path), exist_ok=True)
    tmp_path = dst_path + ".tmp"
    try:
        with Image.open(src_path) as img:
            w, h = img.size
            if w <= 0 or h <= 0:
                raise ValueError("empty image")
            max_h = max(1, int(w * THUMB_MAX_RATIO))
            if h > max_h:
                img = img.crop((0, 0, w, max_h))
                h = max_h
            if w > THUMB_WIDTH:
                new_h = max(1, round(h * (THUMB_WIDTH / w)))
                img = img.resize((THUMB_WIDTH, new_h), Image.Resampling.LANCZOS)
            if img.mode not in ("RGB", "RGBA"):
                img = img.convert("RGBA" if "A" in img.getbands() else "RGB")
            img.save(tmp_path, format="WEBP", quality=THUMB_QUALITY, method=4)
        os.replace(tmp_path, dst_path)
    except Exception:
        try:
            if os.path.exists(tmp_path):
                os.remove(tmp_path)
        except OSError:
            pass
        raise


def _active_folders():
    try:
        with db.get_db() as conn:
            rows = conn.execute(
                "SELECT folder FROM runs WHERE status IN ('queued','running') AND folder IS NOT NULL"
            ).fetchall()
        return {r["folder"].replace("\\", "/").strip("/") for r in rows if r["folder"]}
    except Exception:
        return set()


def _iter_run_dirs():
    root = db.SCREENSHOT_DIR
    if not os.path.isdir(root):
        return
    with os.scandir(root) as dates:
        for d in sorted(dates, key=lambda e: e.name, reverse=True):
            if not d.is_dir() or d.name.startswith("."):
                continue
            with os.scandir(d.path) as runs:
                for r in sorted(runs, key=lambda e: e.name, reverse=True):
                    if r.is_dir() and not r.name.startswith("."):
                        yield f"{d.name}/{r.name}", r.path


def _scan_run_dir(run_dir):
    images = []
    with os.scandir(run_dir) as entries:
        for e in entries:
            if e.is_file() and e.name.lower().endswith(IMAGE_EXTS):
                images.append(e.name)
            elif e.is_dir() and not e.name.startswith("."):      # a collection folder (Tapo)
                with os.scandir(e.path) as inner:
                    images += [f"{e.name}/{i.name}" for i in inner
                               if i.is_file() and i.name.lower().endswith(IMAGE_EXTS)]
    done = os.path.isfile(os.path.join(run_dir, THUMBS_DIR_NAME, THUMB_DONE_NAME))
    missing = [name for name in images if not os.path.isfile(thumb_path_for(run_dir, name))]
    return images, missing, done


def scan_counts():
    """Return ``(total_images, ready, missing)`` across all run folders on disk."""
    total = 0
    missing_cnt = 0
    for _, run_dir in _iter_run_dirs():
        images, missing, _ = _scan_run_dir(run_dir)
        total += len(images)
        missing_cnt += len(missing)
    return total, total - missing_cnt, missing_cnt


def get_status():
    """Return current job progress plus exact ready/missing counts."""
    total, ready, missing = scan_counts()
    with _lock:
        snap = dict(_state)
    snap.update({"total_images": total, "ready": ready, "missing": missing})
    return snap


def build_missing(rebuild=False, on_progress=None):
    """Synchronously generate missing thumbnails (sequential, low memory).

    Returns a summary dict ``{"total_images", "ready", "missing", "created", "failed"}``.
    """
    active = _active_folders()
    work = []
    for rel_folder, run_dir in _iter_run_dirs():
        is_active = rel_folder in active
        images, missing, done = _scan_run_dir(run_dir)
        if not images:
            continue
        todo = list(images) if rebuild else missing
        if todo or (not is_active and not missing and not done):
            work.append((rel_folder, run_dir, is_active, done, todo))

    job_total = sum(len(item[4]) for item in work)
    with _lock:
        _state.update({"processed": 0, "job_total": job_total, "created": 0, "failed": 0, "last_error": ""})

    created = 0
    failed = 0
    processed = 0
    for _, run_dir, is_active, done, todo in work:
        folder_failed = 0
        for name in todo:
            src = os.path.join(run_dir, name)
            dst = thumb_path_for(run_dir, name)
            try:
                make_thumb(src, dst)
                created += 1
            except Exception as exc:
                failed += 1
                folder_failed += 1
                with _lock:
                    _state["last_error"] = f"{name}: {str(exc).splitlines()[0]}"
            processed += 1
            with _lock:
                _state["processed"] = processed
                _state["created"] = created
                _state["failed"] = failed
            if on_progress:
                on_progress(processed, job_total, created, failed)

        if not is_active and folder_failed == 0 and not done:
            thumbs_dir = os.path.join(run_dir, THUMBS_DIR_NAME)
            os.makedirs(thumbs_dir, exist_ok=True)
            with open(os.path.join(thumbs_dir, THUMB_DONE_NAME), "w", encoding="utf-8") as f:
                f.write("")

    total, ready, missing = scan_counts()
    with _lock:
        _state["last_run_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "total_images": total,
        "ready": ready,
        "missing": missing,
        "created": created,
        "failed": failed,
    }


def start_job(rebuild=False):
    """Start background thumbnail generation if not already running. Returns True if started."""
    with _lock:
        if _state["running"]:
            return False
        _state.update({"running": True, "processed": 0, "job_total": 0, "created": 0, "failed": 0, "last_error": ""})

    def _worker():
        try:
            build_missing(rebuild=rebuild)
        except Exception as exc:
            with _lock:
                _state["last_error"] = str(exc).splitlines()[0] or exc.__class__.__name__
        finally:
            with _lock:
                _state["running"] = False

    t = threading.Thread(target=_worker, daemon=True, name="thumb-builder")
    t.start()
    return True

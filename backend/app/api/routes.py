import json
import queue
import re
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.core.config import settings
from app.engine.orchestrator import CadOrchestrator
from app.schemas.cad import GenerationResult

router = APIRouter(prefix="/api", tags=["cad"])

_JOB_ID_RE = re.compile(r"^[a-f0-9]{8}$")
_ALLOWED_SKETCH_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
_MAX_SKETCH_BYTES = 10 * 1024 * 1024  # 10 MB
_ALLOWED_ARTIFACTS = {
    "output.stl": "model/stl",
    "output.step": "application/step",
    "multiview.png": "image/png",
    "part.py": "text/plain",
    "result.json": "application/json",
}

orchestrator = CadOrchestrator()


def _to_artifact_url(job_id: str, file_path: str | None) -> str | None:
    if not file_path:
        return None
    p = Path(file_path)
    if p.name not in _ALLOWED_ARTIFACTS or not p.parent.name.startswith("iter_"):
        return None
    iter_num = p.parent.name.replace("iter_", "")
    return f"/api/artifacts/{job_id}/iter_{iter_num}/{p.name}"


def _normalize_result_urls(result: GenerationResult) -> GenerationResult:
    result.stl_path = _to_artifact_url(result.job_id, result.stl_path)
    result.step_path = _to_artifact_url(result.job_id, result.step_path)
    result.multiview_path = _to_artifact_url(result.job_id, result.multiview_path)
    for log in result.logs:
        log.multiview_path = _to_artifact_url(result.job_id, log.multiview_path)
    return result


def _save_sketch(sketch: UploadFile | None) -> Path | None:
    if not (sketch and sketch.filename):
        return None
    ext = Path(sketch.filename).suffix.lower()
    if ext not in _ALLOWED_SKETCH_EXTS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported sketch format '{ext}'. Use PNG, JPG, or WEBP.",
        )
    data = sketch.file.read(_MAX_SKETCH_BYTES + 1)
    if len(data) > _MAX_SKETCH_BYTES:
        raise HTTPException(status_code=413, detail="Sketch exceeds 10 MB limit.")

    uploads_dir = settings.artifacts_dir / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    sketch_path = uploads_dir / f"{uuid.uuid4().hex}{ext}"
    sketch_path.write_bytes(data)
    return sketch_path


def _format_sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


@router.get("/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "sandbox_mode": settings.sandbox_mode,
        "gemini_model": settings.gemini_model,
    }


@router.post("/generate", response_model=GenerationResult)
def generate_cad(
    prompt: str = Form(..., min_length=5, max_length=2000),
    max_iterations: int = Form(3, ge=1, le=5),
    sketch: UploadFile | None = File(None),
) -> GenerationResult:
    sketch_path = _save_sketch(sketch)
    try:
        result = orchestrator.generate(
            prompt=prompt,
            sketch_path=sketch_path,
            max_iterations=max_iterations,
        )
        return _normalize_result_urls(result)
    finally:
        if sketch_path and sketch_path.exists():
            sketch_path.unlink(missing_ok=True)


@router.post("/generate/stream")
def generate_cad_stream(
    prompt: str = Form(..., min_length=5, max_length=2000),
    max_iterations: int = Form(3, ge=1, le=5),
    sketch: UploadFile | None = File(None),
) -> StreamingResponse:
    sketch_path = _save_sketch(sketch)
    event_queue: queue.Queue[dict | None] = queue.Queue()

    def on_event(ev: dict) -> None:
        payload = dict(ev)
        if payload.get("type") == "sandbox_compiled":
            job_id = str(payload.get("job_id", ""))
            payload["stl_url"] = _to_artifact_url(job_id, payload.pop("stl_path", None))
            payload["step_url"] = _to_artifact_url(job_id, payload.pop("step_path", None))
            payload["multiview_url"] = _to_artifact_url(
                job_id, payload.pop("multiview_path", None)
            )
        event_queue.put(payload)

    def worker() -> None:
        try:
            result = orchestrator.generate(
                prompt=prompt,
                sketch_path=sketch_path,
                max_iterations=max_iterations,
                on_event=on_event,
            )
            _normalize_result_urls(result)
            event_queue.put({"type": "job_completed", "result": result.model_dump()})
        except Exception as exc:
            event_queue.put(
                {
                    "type": "job_error",
                    "error": f"{type(exc).__name__}: {str(exc)[:300]}",
                }
            )
        finally:
            if sketch_path and sketch_path.exists():
                sketch_path.unlink(missing_ok=True)
            event_queue.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def event_stream():
        while True:
            try:
                item = event_queue.get(timeout=15.0)
            except queue.Empty:
                # Keep-alive comment avoids idle disconnects during slow VLM retries
                yield ": keep-alive\n\n"
                continue
            if item is None:
                break
            yield _format_sse(item)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get("/artifacts/{job_id}/iter_{iteration}/{filename}")
def get_artifact(job_id: str, iteration: int, filename: str) -> FileResponse:
    if not _JOB_ID_RE.match(job_id) or iteration < 1 or filename not in _ALLOWED_ARTIFACTS:
        raise HTTPException(status_code=400, detail="Invalid artifact path.")

    base_dir = settings.artifacts_dir.resolve()
    target = (base_dir / f"job_{job_id}" / f"iter_{iteration}" / filename).resolve()

    if not target.is_relative_to(base_dir) or not target.exists():
        raise HTTPException(status_code=404, detail="Artifact not found.")

    return FileResponse(
        path=target,
        media_type=_ALLOWED_ARTIFACTS[filename],
        filename=f"{job_id}_iter{iteration}_{filename}",
    )
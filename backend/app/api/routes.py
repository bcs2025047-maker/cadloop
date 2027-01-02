import json
import queue
import re
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse

from app.core.config import settings
from app.engine.orchestrator import CadOrchestrator
from app.schemas.cad import GenerationResult, IterationLog, JobSummary

router = APIRouter(prefix="/api", tags=["cad"])

_JOB_ID_RE = re.compile(r"^[a-f0-9]{8}$")
_JOB_DIR_RE = re.compile(r"^job_([a-f0-9]{8})$")
_ITER_DIR_RE = re.compile(r"^iter_([1-9]\d*)$")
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


def _load_base_code(
    base_job_id: str | None, base_iteration: int | None
) -> tuple[str | None, str | None]:
    if not base_job_id:
        return None, None
    cleaned_id = base_job_id.strip().lower()
    if not _JOB_ID_RE.match(cleaned_id):
        raise HTTPException(status_code=400, detail="Invalid base_job_id.")
    if base_iteration is not None and base_iteration < 1:
        raise HTTPException(status_code=400, detail="base_iteration must be >= 1.")

    base_dir = settings.artifacts_dir.resolve()
    job_dir = (base_dir / f"job_{cleaned_id}").resolve()
    if not job_dir.is_relative_to(base_dir) or not job_dir.is_dir():
        raise HTTPException(status_code=404, detail=f"Base job '{cleaned_id}' not found.")

    if base_iteration is not None:
        part_path = (job_dir / f"iter_{base_iteration}" / "part.py").resolve()
    else:
        iter_dirs = _sorted_iter_dirs(job_dir)
        part_candidates = [d / "part.py" for _, d in iter_dirs if (d / "part.py").exists()]
        if not part_candidates:
            raise HTTPException(
                status_code=404, detail=f"No part.py found in base job '{cleaned_id}'."
            )
        part_path = part_candidates[-1].resolve()

    if not part_path.is_relative_to(base_dir) or not part_path.exists():
        raise HTTPException(
            status_code=404,
            detail=f"part.py not found for job '{cleaned_id}' iteration {base_iteration}.",
        )
    return part_path.read_text(encoding="utf-8"), cleaned_id


def _sorted_iter_dirs(job_dir: Path) -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    for child in job_dir.iterdir():
        if not child.is_dir():
            continue
        match = _ITER_DIR_RE.match(child.name)
        if match:
            found.append((int(match.group(1)), child))
    found.sort(key=lambda item: item[0])
    return found


def _safe_read_json(path: Path) -> dict | None:
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, json.JSONDecodeError):
        return None


def _iso_from_mtime(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat(
        timespec="seconds"
    )


def _load_job_result(job_id: str) -> GenerationResult:
    if not _JOB_ID_RE.match(job_id):
        raise HTTPException(status_code=400, detail="Invalid job ID.")

    base_dir = settings.artifacts_dir.resolve()
    job_dir = (base_dir / f"job_{job_id}").resolve()
    if not job_dir.is_relative_to(base_dir) or not job_dir.is_dir():
        raise HTTPException(status_code=404, detail="Job not found.")

    meta = _safe_read_json(job_dir / "meta.json")
    if meta:
        try:
            res = GenerationResult.model_validate(meta)
            if not res.created_at:
                res.created_at = _iso_from_mtime(job_dir)
            return _normalize_result_urls(res)
        except Exception:
            pass

    iter_dirs = _sorted_iter_dirs(job_dir)
    logs: list[IterationLog] = []
    final_code = ""
    final_stl: str | None = None
    final_step: str | None = None
    final_png: str | None = None
    latest_iter = 1

    for iter_num, iter_dir in iter_dirs:
        part_file = iter_dir / "part.py"
        res_data = _safe_read_json(iter_dir / "result.json")
        stl_file = iter_dir / "output.stl"
        step_file = iter_dir / "output.step"
        png_file = iter_dir / "multiview.png"

        if not part_file.exists() and res_data is None:
            continue

        latest_iter = iter_num
        if part_file.exists():
            final_code = part_file.read_text(encoding="utf-8")
        if stl_file.exists():
            final_stl = str(stl_file)
        if step_file.exists():
            final_step = str(step_file)
        if png_file.exists():
            final_png = str(png_file)

        dims = res_data.get("dimensions_mm") if res_data else None
        raw_status = (res_data.get("status") if res_data else None) or "COMPILE_ERROR"
        if raw_status == "OK":
            status = "COMPILED"
            feedback = "Compiled watertight solid (legacy artifact without critic log)."
        elif raw_status == "GEOMETRY_ERROR":
            status = "GEOMETRY_ERROR"
            issues = res_data.get("issues", []) if res_data else []
            feedback = "; ".join(issues) or "Geometry validation failed."
        else:
            status = "COMPILE_ERROR"
            feedback = (
                (res_data.get("error") if res_data else None)
                or "No result.json recorded for this iteration."
            )

        logs.append(
            IterationLog(
                iteration=iter_num,
                status=status,
                dimensions_mm=dims if isinstance(dims, dict) else None,
                feedback=feedback,
                multiview_path=str(png_file) if png_file.exists() else None,
            )
        )

    return _normalize_result_urls(
        GenerationResult(
            job_id=job_id,
            passed=False,
            iterations_used=latest_iter if logs else 0,
            final_code=final_code,
            stl_path=final_stl,
            step_path=final_step,
            multiview_path=final_png,
            logs=logs,
            created_at=_iso_from_mtime(job_dir),
        )
    )


def _summarize_job(job_id: str, job_dir: Path) -> JobSummary | None:
    iter_dirs = _sorted_iter_dirs(job_dir)
    if not iter_dirs:
        return None

    meta = _safe_read_json(job_dir / "meta.json")
    has_stl = False
    has_step = False
    has_code = False
    latest_png_url: str | None = None
    latest_dims: dict[str, float] | None = None
    latest_iter = 0
    saw_ok = False
    saw_error = False

    for iter_num, iter_dir in iter_dirs:
        part_file = iter_dir / "part.py"
        res_data = _safe_read_json(iter_dir / "result.json")
        if part_file.exists() or res_data is not None:
            latest_iter = iter_num
        if part_file.exists():
            has_code = True
        if (iter_dir / "output.stl").exists():
            has_stl = True
        if (iter_dir / "output.step").exists():
            has_step = True
        if (iter_dir / "multiview.png").exists():
            latest_png_url = f"/api/artifacts/{job_id}/iter_{iter_num}/multiview.png"
        if res_data:
            dims = res_data.get("dimensions_mm")
            if isinstance(dims, dict):
                latest_dims = dims
            if res_data.get("status") == "OK":
                saw_ok = True
            else:
                saw_error = True

    if latest_iter == 0:
        return None

    prompt = None
    parent_job_id = None
    created_at = _iso_from_mtime(job_dir)
    iterations_used = latest_iter

    if meta:
        prompt = meta.get("prompt")
        parent_job_id = meta.get("parent_job_id")
        if isinstance(meta.get("created_at"), str):
            created_at = meta["created_at"]
        if isinstance(meta.get("iterations_used"), int):
            iterations_used = meta["iterations_used"]
        status = "PASSED" if meta.get("passed") else "FAILED"
    elif saw_ok:
        status = "COMPILED"
    elif saw_error:
        status = "FAILED"
    else:
        status = "INCOMPLETE"

    return JobSummary(
        job_id=job_id,
        status=status,
        iterations_used=iterations_used,
        latest_iter=latest_iter,
        prompt=prompt,
        parent_job_id=parent_job_id,
        created_at=created_at,
        dimensions_mm=latest_dims,
        has_stl=has_stl,
        has_step=has_step,
        has_code=has_code,
        latest_multiview_url=latest_png_url,
    )


def _format_sse(payload: dict) -> str:
    return f"data: {json.dumps(payload, default=str)}\n\n"


@router.get("/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "sandbox_mode": settings.sandbox_mode,
        "gemini_model": settings.gemini_model,
    }


@router.get("/jobs", response_model=list[JobSummary])
def list_jobs(limit: int = Query(50, ge=1, le=200)) -> list[JobSummary]:
    base_dir = settings.artifacts_dir.resolve()
    if not base_dir.exists():
        return []

    summaries: list[JobSummary] = []
    for child in base_dir.iterdir():
        if not child.is_dir():
            continue
        match = _JOB_DIR_RE.match(child.name)
        if not match:
            continue
        summary = _summarize_job(match.group(1), child)
        if summary is not None:
            summaries.append(summary)

    summaries.sort(key=lambda item: item.created_at, reverse=True)
    return summaries[:limit]


@router.get("/jobs/{job_id}", response_model=GenerationResult)
def get_job(job_id: str) -> GenerationResult:
    return _load_job_result(job_id)


@router.post("/generate", response_model=GenerationResult)
def generate_cad(
    prompt: str = Form(..., min_length=5, max_length=2000),
    max_iterations: int = Form(3, ge=1, le=5),
    sketch: UploadFile | None = File(None),
    base_job_id: str | None = Form(None),
    base_iteration: int | None = Form(None),
) -> GenerationResult:
    base_code, parent_job_id = _load_base_code(base_job_id, base_iteration)
    sketch_path = _save_sketch(sketch)
    try:
        result = orchestrator.generate(
            prompt=prompt,
            sketch_path=sketch_path,
            max_iterations=max_iterations,
            base_code=base_code,
            parent_job_id=parent_job_id,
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
    base_job_id: str | None = Form(None),
    base_iteration: int | None = Form(None),
) -> StreamingResponse:
    base_code, parent_job_id = _load_base_code(base_job_id, base_iteration)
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
                base_code=base_code,
                parent_job_id=parent_job_id,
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
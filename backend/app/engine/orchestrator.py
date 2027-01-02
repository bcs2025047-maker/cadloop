import json
import subprocess
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.core.config import settings
from app.core.vlm_client import VLMClient
from app.prompts.cad_prompts import CODER_SYSTEM_PROMPT, CRITIC_SYSTEM_PROMPT
from app.schemas.cad import GenerationResult, IterationLog

EventCallback = Callable[[dict[str, Any]], None]


def _emit(on_event: EventCallback | None, event: dict[str, Any]) -> None:
    if on_event is not None:
        on_event(event)


def _save_job_meta(job_dir: Path, result: GenerationResult) -> None:
    meta_path = job_dir / "meta.json"
    meta_path.write_text(result.model_dump_json(indent=2), encoding="utf-8")


class CadOrchestrator:
    def __init__(self) -> None:
        self.vlm = VLMClient()

    def _run_sandbox(self, iter_dir: Path) -> dict:
        cmd = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--memory=1g",
            "--cpus=2",
            "-v",
            f"{iter_dir.resolve()}:/data",
            settings.sandbox_image,
            "--script",
            "/data/part.py",
            "--out-dir",
            "/data",
            "--timeout",
            str(settings.sandbox_timeout_sec),
        ]
        result_file = iter_dir / "result.json"
        last_err = ""
        for attempt in range(2):
            proc = subprocess.run(cmd, capture_output=True, text=True)
            if result_file.exists():
                return json.loads(result_file.read_text(encoding="utf-8"))

            raw_out = (proc.stderr or proc.stdout or "").strip()
            last_err = (
                f"Sandbox exited with code {proc.returncode} without result.json."
                + (f"\n{raw_out[-1400:]}" if raw_out else " (no stdout/stderr)")
            )
            err_lower = raw_out.lower()
            if any(
                marker in err_lower
                for marker in (
                    "dockerdesktoplinuxengine",
                    "cannot connect to the docker daemon",
                    "is the docker daemon running",
                )
            ):
                return {"status": "INFRA_ERROR", "error": last_err}

            if attempt == 0:
                print(f"[Sandbox] {last_err} Retrying once in 1s...")
                time.sleep(1.0)

        return {"status": "COMPILE_ERROR", "error": last_err}

    def generate(
        self,
        prompt: str,
        sketch_path: Path | None = None,
        max_iterations: int | None = None,
        on_event: EventCallback | None = None,
        base_code: str | None = None,
        parent_job_id: str | None = None,
    ) -> GenerationResult:
        job_id = uuid.uuid4().hex[:8]
        job_dir = settings.artifacts_dir / f"job_{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)
        created_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

        max_iters = max_iterations or settings.max_iterations
        logs: list[IterationLog] = []
        current_code = ""
        feedback_history = ""
        final_stl = final_step = final_png = None

        _emit(
            on_event,
            {
                "type": "job_started",
                "job_id": job_id,
                "max_iters": max_iters,
                "parent_job_id": parent_job_id,
            },
        )

        for i in range(1, max_iters + 1):
            print(f"\n[Job {job_id}] === Iteration {i}/{max_iters} ===")
            iter_dir = job_dir / f"iter_{i}"
            iter_dir.mkdir(parents=True, exist_ok=True)

            if i == 1 and base_code:
                iter_msg = f"Applying edit to job {parent_job_id or 'base'}..."
            elif i == 1:
                iter_msg = "Generating initial CadQuery script..."
            else:
                iter_msg = "Repairing CadQuery script from previous feedback..."

            _emit(
                on_event,
                {
                    "type": "iter_started",
                    "job_id": job_id,
                    "iter": i,
                    "max_iters": max_iters,
                    "message": iter_msg,
                },
            )

            # 1. Coder VLM generates, edits, or repairs CadQuery code
            if i == 1 and base_code:
                coder_prompt = (
                    "Modify this existing CadQuery script according to the user's request.\n\n"
                    f"Existing CadQuery code:\n```python\n{base_code}\n```\n\n"
                    f"Requested modification:\n{prompt}\n\n"
                    "Preserve all unchanged features and dimensions unless they conflict with "
                    "the request. Return the complete updated CadQuery script."
                )
            elif i == 1:
                coder_prompt = f"Design this 3D CAD part:\n{prompt}"
            else:
                coder_prompt = (
                    f"Original request:\n{prompt}\n\n"
                    f"Previous code:\n```python\n{current_code}\n```\n\n"
                    f"Issues to fix:\n{feedback_history}\n\n"
                    "Return the complete corrected CadQuery script."
                )

            _emit(
                on_event,
                {
                    "type": "vlm_coder_started",
                    "job_id": job_id,
                    "iter": i,
                    "max_iters": max_iters,
                },
            )
            t0 = time.perf_counter()
            current_code = self.vlm.generate_cad_code(
                CODER_SYSTEM_PROMPT, coder_prompt, sketch_path=sketch_path
            )
            coder_elapsed = round(time.perf_counter() - t0, 1)
            (iter_dir / "part.py").write_text(current_code, encoding="utf-8")

            _emit(
                on_event,
                {
                    "type": "vlm_coder_done",
                    "job_id": job_id,
                    "iter": i,
                    "code": current_code,
                    "elapsed_s": coder_elapsed,
                },
            )

            # 2. Execute & validate in isolated Docker sandbox
            _emit(
                on_event,
                {
                    "type": "sandbox_started",
                    "job_id": job_id,
                    "iter": i,
                },
            )
            t0 = time.perf_counter()
            sandbox_res = self._run_sandbox(iter_dir)
            sandbox_elapsed = round(time.perf_counter() - t0, 1)
            status = sandbox_res.get("status", "COMPILE_ERROR")
            if status == "INFRA_ERROR":
                raise RuntimeError(
                    f"Docker sandbox is unavailable (is Docker Desktop running?): "
                    f"{sandbox_res.get('error', '')[:300]}"
                )
            if status == "COMPILE_ERROR":
                err = sandbox_res.get("error", "Unknown error")
                print(f"[Job {job_id}] Compile Error: {err[:200]}")
                feedback_history = f"Python/CadQuery execution error:\n{err}"
                logs.append(IterationLog(iteration=i, status="COMPILE_ERROR", feedback=err))
                _emit(
                    on_event,
                    {
                        "type": "sandbox_error",
                        "job_id": job_id,
                        "iter": i,
                        "status": "COMPILE_ERROR",
                        "error": err,
                        "dimensions_mm": None,
                        "elapsed_s": sandbox_elapsed,
                    },
                )
                continue

            if status == "GEOMETRY_ERROR":
                issues = "; ".join(sandbox_res.get("issues", []))
                dims = sandbox_res.get("dimensions_mm")
                print(f"[Job {job_id}] Geometry Error: {issues}")
                feedback_history = f"Geometry validation failed: {issues}"
                logs.append(
                    IterationLog(
                        iteration=i,
                        status="GEOMETRY_ERROR",
                        dimensions_mm=dims,
                        feedback=issues,
                    )
                )
                _emit(
                    on_event,
                    {
                        "type": "sandbox_error",
                        "job_id": job_id,
                        "iter": i,
                        "status": "GEOMETRY_ERROR",
                        "error": issues,
                        "dimensions_mm": dims,
                        "elapsed_s": sandbox_elapsed,
                    },
                )
                continue

            # 3. Critic VLM inspects the 2x2 multiview render
            multiview_path = iter_dir / "multiview.png"
            dims = sandbox_res.get("dimensions_mm")
            final_stl = str(iter_dir / "output.stl")
            final_step = str(iter_dir / "output.step") if (iter_dir / "output.step").exists() else None
            final_png = str(multiview_path)

            _emit(
                on_event,
                {
                    "type": "sandbox_compiled",
                    "job_id": job_id,
                    "iter": i,
                    "stl_path": final_stl,
                    "step_path": final_step,
                    "multiview_path": final_png,
                    "dimensions_mm": dims,
                    "elapsed_s": sandbox_elapsed,
                },
            )

            critic_prompt = (
                f"User requirements:\n{prompt}\n\n"
                f"Measured STL bounding box (mm): {dims}\n"
                f"Current CadQuery code:\n```python\n{current_code}\n```"
            )
            _emit(
                on_event,
                {
                    "type": "vlm_critic_started",
                    "job_id": job_id,
                    "iter": i,
                },
            )
            t0 = time.perf_counter()
            verdict = self.vlm.critique_render(
                CRITIC_SYSTEM_PROMPT, critic_prompt, render_path=multiview_path, sketch_path=sketch_path
            )
            critic_elapsed = round(time.perf_counter() - t0, 1)

            _emit(
                on_event,
                {
                    "type": "vlm_critic_done",
                    "job_id": job_id,
                    "iter": i,
                    "passed": verdict.passed,
                    "visual_defects": verdict.visual_defects,
                    "suggested_code_fix": verdict.suggested_code_fix,
                    "elapsed_s": critic_elapsed,
                },
            )

            if verdict.passed:
                print(f"[Job {job_id}] PASSED on iteration {i}!")
                logs.append(
                    IterationLog(
                        iteration=i,
                        status="PASSED",
                        dimensions_mm=dims,
                        feedback="Passed visual and geometric inspection.",
                        multiview_path=final_png,
                    )
                )
                result = GenerationResult(
                    job_id=job_id,
                    passed=True,
                    iterations_used=i,
                    final_code=current_code,
                    stl_path=final_stl,
                    step_path=final_step,
                    multiview_path=final_png,
                    logs=logs,
                    prompt=prompt,
                    parent_job_id=parent_job_id,
                    created_at=created_at,
                )
                _save_job_meta(job_dir, result)
                return result

            defects = "; ".join(verdict.visual_defects)
            print(f"[Job {job_id}] Critic FAIL: {defects}")
            feedback_history = (
                f"Visual defects: {defects}\nSuggested fix: {verdict.suggested_code_fix}"
            )
            logs.append(
                IterationLog(
                    iteration=i,
                    status="VISUAL_FAIL",
                    dimensions_mm=dims,
                    feedback=feedback_history,
                    multiview_path=final_png,
                )
            )

        result = GenerationResult(
            job_id=job_id,
            passed=False,
            iterations_used=max_iters,
            final_code=current_code,
            stl_path=final_stl,
            step_path=final_step,
            multiview_path=final_png,
            logs=logs,
            prompt=prompt,
            parent_job_id=parent_job_id,
            created_at=created_at,
        )
        _save_job_meta(job_dir, result)
        return result
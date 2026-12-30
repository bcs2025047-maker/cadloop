import json
import subprocess
import uuid
from pathlib import Path

from app.core.config import settings
from app.core.vlm_client import VLMClient
from app.prompts.cad_prompts import CODER_SYSTEM_PROMPT, CRITIC_SYSTEM_PROMPT
from app.schemas.cad import GenerationResult, IterationLog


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
        proc = subprocess.run(cmd, capture_output=True, text=True)
        result_file = iter_dir / "result.json"
        if result_file.exists():
            return json.loads(result_file.read_text(encoding="utf-8"))
        return {
            "status": "COMPILE_ERROR",
            "error": (proc.stderr or proc.stdout or "Sandbox failed without result.json")[-1500:],
        }

    def generate(
        self, prompt: str, sketch_path: Path | None = None, max_iterations: int | None = None
    ) -> GenerationResult:
        job_id = uuid.uuid4().hex[:8]
        job_dir = settings.artifacts_dir / f"job_{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)

        max_iters = max_iterations or settings.max_iterations
        logs: list[IterationLog] = []
        current_code = ""
        feedback_history = ""
        final_stl = final_step = final_png = None

        for i in range(1, max_iters + 1):
            print(f"\n[Job {job_id}] === Iteration {i}/{max_iters} ===")
            iter_dir = job_dir / f"iter_{i}"
            iter_dir.mkdir(parents=True, exist_ok=True)

            # 1. Coder VLM generates or repairs CadQuery code
            if i == 1:
                coder_prompt = f"Design this 3D CAD part:\n{prompt}"
            else:
                coder_prompt = (
                    f"Original request:\n{prompt}\n\n"
                    f"Previous code:\n```python\n{current_code}\n```\n\n"
                    f"Issues to fix:\n{feedback_history}\n\n"
                    "Return the complete corrected CadQuery script."
                )

            current_code = self.vlm.generate_cad_code(
                CODER_SYSTEM_PROMPT, coder_prompt, sketch_path=sketch_path
            )
            (iter_dir / "part.py").write_text(current_code, encoding="utf-8")

            # 2. Execute & validate in isolated Docker sandbox
            sandbox_res = self._run_sandbox(iter_dir)
            status = sandbox_res.get("status", "COMPILE_ERROR")

            if status == "COMPILE_ERROR":
                err = sandbox_res.get("error", "Unknown error")
                print(f"[Job {job_id}] Compile Error: {err[:200]}")
                feedback_history = f"Python/CadQuery execution error:\n{err}"
                logs.append(IterationLog(iteration=i, status="COMPILE_ERROR", feedback=err))
                continue

            if status == "GEOMETRY_ERROR":
                issues = "; ".join(sandbox_res.get("issues", []))
                print(f"[Job {job_id}] Geometry Error: {issues}")
                feedback_history = f"Geometry validation failed: {issues}"
                logs.append(
                    IterationLog(
                        iteration=i,
                        status="GEOMETRY_ERROR",
                        dimensions_mm=sandbox_res.get("dimensions_mm"),
                        feedback=issues,
                    )
                )
                continue

            # 3. Critic VLM inspects the 2x2 multiview render
            multiview_path = iter_dir / "multiview.png"
            dims = sandbox_res.get("dimensions_mm")
            final_stl = str(iter_dir / "output.stl")
            final_step = str(iter_dir / "output.step") if (iter_dir / "output.step").exists() else None
            final_png = str(multiview_path)

            critic_prompt = (
                f"User requirements:\n{prompt}\n\n"
                f"Measured STL bounding box (mm): {dims}\n"
                f"Current CadQuery code:\n```python\n{current_code}\n```"
            )
            verdict = self.vlm.critique_render(
                CRITIC_SYSTEM_PROMPT, critic_prompt, render_path=multiview_path, sketch_path=sketch_path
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
                return GenerationResult(
                    job_id=job_id,
                    passed=True,
                    iterations_used=i,
                    final_code=current_code,
                    stl_path=final_stl,
                    step_path=final_step,
                    multiview_path=final_png,
                    logs=logs,
                )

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

        return GenerationResult(
            job_id=job_id,
            passed=False,
            iterations_used=max_iters,
            final_code=current_code,
            stl_path=final_stl,
            step_path=final_step,
            multiview_path=final_png,
            logs=logs,
        )
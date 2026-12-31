import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))
sys.path.insert(0, str(REPO_ROOT / "backend"))

from benchmarks.cases import BENCHMARK_CASES, BenchmarkCase
from benchmarks.metrics import evaluate_meshes

GT_CACHE_DIR = REPO_ROOT / "artifacts" / "benchmarks" / "gt_cache"
RESULTS_DIR = REPO_ROOT / "benchmarks" / "results"


def compile_ground_truth(case: BenchmarkCase, force: bool = False) -> Path:
    case_dir = GT_CACHE_DIR / case.case_id
    stl_path = case_dir / "output.stl"
    if stl_path.exists() and not force:
        return stl_path

    case_dir.mkdir(parents=True, exist_ok=True)
    script_path = case_dir / "part.py"
    script_path.write_text(case.gt_script, encoding="utf-8")

    cmd = [
        "docker",
        "run",
        "--rm",
        "--network=none",
        "-v",
        f"{case_dir.resolve()}:/data",
        "cadloop-sandbox",
        "--script",
        "/data/part.py",
        "--out-dir",
        "/data",
    ]
    print(f"[GT] Compiling {case.case_id} in Docker sandbox...")
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if proc.returncode != 0 or not stl_path.exists():
        raise RuntimeError(
            f"Ground-truth build failed for {case.case_id}:\n"
            f"STDOUT: {proc.stdout[-400:]}\nSTDERR: {proc.stderr[-400:]}"
        )
    print(f"[GT] Ready: {stl_path}")
    return stl_path


def find_latest_stl(job_id: str) -> tuple[Path | None, int]:
    job_dir = REPO_ROOT / "artifacts" / f"job_{job_id}"
    if not job_dir.exists():
        return None, 0
    iters = sorted(
        (p for p in job_dir.glob("iter_*") if p.is_dir()),
        key=lambda p: int(p.name.split("_")[-1]),
    )
    for iter_dir in reversed(iters):
        stl = iter_dir / "output.stl"
        if stl.exists():
            return stl, int(iter_dir.name.split("_")[-1])
    return None, len(iters)


def write_report(records: list[dict]) -> None:
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    json_path = RESULTS_DIR / "benchmark_summary.json"
    md_path = RESULTS_DIR / "benchmark_report.md"

    valid_metrics = [r["metrics"] for r in records if r.get("metrics")]
    passed_count = sum(1 for r in records if r.get("passed"))
    avg_cd = (
        round(sum(m["chamfer_mm"] for m in valid_metrics) / len(valid_metrics), 4)
        if valid_metrics
        else None
    )
    ious = [m["iou_3d"] for m in valid_metrics if m["iou_3d"] is not None]
    avg_iou = round(sum(ious) / len(ious), 4) if ious else None
    avg_iters = (
        round(sum(r["iterations_used"] for r in records) / len(records), 2)
        if records
        else None
    )

    summary = {
        "total_cases": len(records),
        "passed_cases": passed_count,
        "pass_rate_pct": round(passed_count / len(records) * 100, 1) if records else 0.0,
        "avg_iterations": avg_iters,
        "avg_chamfer_mm": avg_cd,
        "avg_iou_3d": avg_iou,
        "results": records,
    }
    json_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

    lines = [
        "# CadLoop Benchmark Report",
        "",
        f"- **Pass Rate:** {passed_count}/{len(records)} ({summary['pass_rate_pct']}%)",
        f"- **Avg Iterations:** {avg_iters}",
        f"- **Avg Chamfer Distance:** {avg_cd} mm",
        f"- **Avg 3D Voxel IoU:** {avg_iou}",
        "",
        "| Case | Difficulty | Job ID | Passed | Iters | Chamfer (mm) | 3D IoU | Max BBox Err (mm) | Vol Err (%) | Watertight | Rot. Aligned | Time (s) |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for r in records:
        m = r.get("metrics") or {}
        lines.append(
            f"| `{r['case_id']}` | {r['difficulty']} | `{r['job_id']}` | "
            f"{'Yes' if r.get('passed') else 'No'} | {r.get('iterations_used', '-')} | "
            f"{m.get('chamfer_mm', '-')} | {m.get('iou_3d', '-')} | "
            f"{m.get('max_bbox_error_mm', '-')} | {m.get('volume_error_pct', '-')} | "
            f"{'Yes' if m.get('pred_watertight') else 'No'} | "
            f"{'Yes' if m.get('rotation_aligned') else 'No'} | {r.get('elapsed_sec', '-')} |"
        )

    md_text = "\n".join(lines) + "\n"
    md_path.write_text(md_text, encoding="utf-8")
    print("\n" + md_text)
    print(f"Saved report -> {md_path}")
    print(f"Saved JSON   -> {json_path}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Run CadLoop geometric benchmarks.")
    parser.add_argument(
        "--cases",
        type=str,
        default=",".join(BENCHMARK_CASES.keys()),
        help="Comma-separated case IDs.",
    )
    parser.add_argument("--max-iters", type=int, default=3)
    parser.add_argument("--n-points", type=int, default=4096)
    parser.add_argument("--gt-only", action="store_true")
    parser.add_argument("--force-gt", action="store_true")
    parser.add_argument("--eval-only", action="store_true")
    parser.add_argument(
        "--eval-job",
        action="append",
        default=[],
        help="Map existing job without VLM call: case_id=job_id",
    )
    args = parser.parse_args()

    eval_map: dict[str, str] = {}
    for pair in args.eval_job:
        cid, jid = pair.split("=", 1)
        eval_map[cid.strip()] = jid.strip()

    selected_ids = [c.strip() for c in args.cases.split(",") if c.strip()]
    for cid in selected_ids:
        if cid not in BENCHMARK_CASES:
            raise SystemExit(f"Unknown case ID: {cid}")

    # Step 1: Compile/cache ground-truth STLs in Docker
    gt_paths: dict[str, Path] = {}
    for cid in selected_ids:
        gt_paths[cid] = compile_ground_truth(BENCHMARK_CASES[cid], force=args.force_gt)

    if args.gt_only:
        print("All requested ground-truth meshes compiled cleanly.")
        return

    # Lazy import so --gt-only and --eval-only never initialize VLM clients
    orchestrator = None
    if not args.eval_only:
        from app.engine.orchestrator import CadOrchestrator

        orchestrator = CadOrchestrator()

    
    records: list[dict] = []
    for cid in selected_ids:
        case = BENCHMARK_CASES[cid]
        error_msg: str | None = None
        if cid in eval_map:
            job_id = eval_map[cid]
            stl_path, iters_used = find_latest_stl(job_id)
            passed = stl_path is not None
            elapsed = 0.0
        elif args.eval_only:
            continue
        else:
            artifacts_dir = REPO_ROOT / "artifacts"
            existing_jobs = {p.name for p in artifacts_dir.glob("job_*")}
            t0 = time.perf_counter()
            try:
                res = orchestrator.generate(case.prompt, max_iterations=args.max_iters)
                elapsed = round(time.perf_counter() - t0, 1)
                job_id = res.job_id
                stl_path = Path(res.stl_path) if res.stl_path else None
                iters_used = res.iterations_used
                passed = res.passed
            except Exception as exc:
                elapsed = round(time.perf_counter() - t0, 1)
                error_msg = f"{type(exc).__name__}: {str(exc)[:180]}"
                print(f"[BENCH] {cid} aborted after {elapsed}s: {error_msg}")
                new_jobs = sorted(
                    (p for p in artifacts_dir.glob("job_*") if p.name not in existing_jobs),
                    key=lambda p: p.stat().st_mtime,
                )
                if new_jobs:
                    job_id = new_jobs[-1].name.removeprefix("job_")
                    stl_path, iters_used = find_latest_stl(job_id)
                else:
                    job_id, stl_path, iters_used = "error", None, 0
                passed = False

        metrics_dict = None
        if stl_path and stl_path.exists():
            metrics_dict = evaluate_meshes(
                gt_paths[cid], stl_path, n_points=args.n_points
            ).to_dict()

        records.append(
            {
                "case_id": cid,
                "difficulty": case.difficulty,
                "job_id": job_id,
                "passed": passed,
                "iterations_used": iters_used,
                "elapsed_sec": elapsed,
                "metrics": metrics_dict,
                "error": error_msg,
            }
        )
        # Save incrementally so a failure on a later part doesn't erase earlier scores
        write_report(records)


if __name__ == "__main__":
    main()
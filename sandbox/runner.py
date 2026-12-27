import argparse
import json
import subprocess
import sys
from pathlib import Path

import pyvista as pv
import trimesh


def run_cad_script(script_path: Path, work_dir: Path, timeout_sec: int = 30) -> dict:
    """Execute the generated CadQuery script inside work_dir."""
    try:
        proc = subprocess.run(
            [sys.executable, str(script_path.resolve())],
            cwd=str(work_dir.resolve()),
            capture_output=True,
            text=True,
            timeout=timeout_sec,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"Execution timed out after {timeout_sec}s."}

    if proc.returncode != 0:
        err = (proc.stderr or proc.stdout).strip()
        return {"ok": False, "error": err[-2000:]}  # Cap traceback length for VLM context

    stl_path = work_dir / "output.stl"
    if not stl_path.exists():
        return {
            "ok": False,
            "error": "Script exited 0 but did not export 'output.stl' in the current directory.",
        }

    return {"ok": True, "stl_path": stl_path}


def validate_geometry(stl_path: Path) -> dict:
    """Run deterministic manifold, component, and bounding-box checks."""
    try:
        mesh = trimesh.load(str(stl_path), force="mesh")
    except Exception as exc:
        return {"status": "GEOMETRY_ERROR", "issues": [f"Failed to load STL: {exc}"]}

    if mesh.is_empty:
        return {"status": "GEOMETRY_ERROR", "issues": ["Generated STL mesh is empty."]}

    issues = []
    if not mesh.is_watertight:
        issues.append("Mesh is not watertight (non-manifold); cannot be 3D printed.")

    components = mesh.split(only_watertight=False)
    if len(components) > 1:
        issues.append(f"Found {len(components)} disconnected solids; expected 1 unified part.")

    extents = [round(float(x), 2) for x in mesh.extents]  # [X, Y, Z] in mm
    volume = round(float(abs(mesh.volume)), 2) if mesh.is_watertight else None

    return {
        "status": "OK" if not issues else "GEOMETRY_ERROR",
        "issues": issues,
        "dimensions_mm": {"x": extents[0], "y": extents[1], "z": extents[2]},
        "volume_mm3": volume,
        "num_components": len(components),
        "is_watertight": bool(mesh.is_watertight),
    }


def render_multiview(stl_path: Path, output_png: Path) -> None:
    """Render a 2x2 grid (Isometric, Top, Front, Side) off-screen."""
    mesh = pv.read(str(stl_path))

    plotter = pv.Plotter(shape=(2, 2), off_screen=True, window_size=(1024, 1024))
    plotter.set_background("white")

    views = [
        ("Isometric", "iso"),
        ("Top View (XY)", "xy"),
        ("Front View (XZ)", "xz"),
        ("Side View (YZ)", "yz"),
    ]

    for idx, (title, view_type) in enumerate(views):
        row, col = divmod(idx, 2)
        plotter.subplot(row, col)
        plotter.add_mesh(mesh, color="steelblue", show_edges=True, edge_color="black")
        plotter.add_text(title, font_size=12, color="black")
        plotter.add_axes()

        if view_type == "iso":
            plotter.view_isometric()
        elif view_type == "xy":
            plotter.view_xy()
        elif view_type == "xz":
            plotter.view_xz()
        elif view_type == "yz":
            plotter.view_yz()
        plotter.reset_camera()

    plotter.screenshot(str(output_png))
    plotter.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="CadLoop Sandbox Runner")
    parser.add_argument("--script", required=True, help="Path to generated CadQuery .py script")
    parser.add_argument("--out-dir", required=True, help="Directory for STL, STEP, PNG, and result.json")
    parser.add_argument("--timeout", type=int, default=30, help="Script timeout in seconds")
    args = parser.parse_args()

    script_path = Path(args.script)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    result_file = out_dir / "result.json"

    exec_res = run_cad_script(script_path, out_dir, timeout_sec=args.timeout)
    if not exec_res["ok"]:
        payload = {"status": "COMPILE_ERROR", "error": exec_res["error"]}
        result_file.write_text(json.dumps(payload, indent=2))
        print(json.dumps(payload))
        return

    stl_path: Path = exec_res["stl_path"]
    geom = validate_geometry(stl_path)

    multiview_path = out_dir / "multiview.png"
    render_error = None
    try:
        render_multiview(stl_path, multiview_path)
    except Exception as exc:
        render_error = str(exc)

    payload = {
        **geom,
        "stl_path": str(stl_path),
        "step_path": str(out_dir / "output.step") if (out_dir / "output.step").exists() else None,
        "multiview_path": str(multiview_path) if multiview_path.exists() else None,
        "render_error": render_error,
    }
    result_file.write_text(json.dumps(payload, indent=2))
    print(json.dumps(payload))


if __name__ == "__main__":
    main()
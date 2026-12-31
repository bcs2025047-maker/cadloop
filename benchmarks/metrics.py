import itertools
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np
import trimesh

try:
    from scipy.spatial import cKDTree  # type: ignore

    _HAS_SCIPY = True
except ImportError:
    _HAS_SCIPY = False


@dataclass
class MeshMetrics:
    gt_watertight: bool
    pred_watertight: bool
    gt_dims_mm: list[float]
    pred_dims_aligned_mm: list[float]
    max_bbox_error_mm: float
    volume_error_pct: float | None
    chamfer_mm: float
    iou_3d: float | None
    voxel_pitch_mm: float | None
    rotation_aligned: bool

    def to_dict(self) -> dict:
        return asdict(self)


def _axis_aligned_rotations() -> list[np.ndarray]:
    mats: list[np.ndarray] = []
    for perm in itertools.permutations((0, 1, 2)):
        for signs in itertools.product((-1.0, 1.0), repeat=3):
            mat = np.zeros((3, 3), dtype=np.float64)
            for row, (col, s) in enumerate(zip(perm, signs)):
                mat[row, col] = s
            if round(float(np.linalg.det(mat))) == 1:
                mats.append(mat)
    return mats


_SO3_90_ROTATIONS = _axis_aligned_rotations()


def _load_mesh(path: Path) -> trimesh.Trimesh:
    mesh = trimesh.load(str(path), force="mesh")
    if not isinstance(mesh, trimesh.Trimesh) or len(mesh.faces) == 0:
        raise ValueError(f"Invalid or empty mesh: {path}")
    return mesh


def _center_to_bbox(mesh: trimesh.Trimesh) -> trimesh.Trimesh:
    centered = mesh.copy()
    center = centered.bounding_box.centroid
    centered.apply_translation(-center)
    return centered


def _mean_nn_distance(src: np.ndarray, dst: np.ndarray) -> float:
    if _HAS_SCIPY:
        tree = cKDTree(dst)
        dists, _ = tree.query(src, k=1)
        return float(np.mean(dists))

    # Pure-NumPy fallback in chunks to limit peak memory usage
    mins = []
    chunk = 256
    for i in range(0, len(src), chunk):
        diff = src[i : i + chunk, None, :] - dst[None, :, :]
        dist_sq = np.sum(diff * diff, axis=2)
        mins.append(np.sqrt(np.min(dist_sq, axis=1)))
    return float(np.mean(np.concatenate(mins)))


def _symmetric_chamfer(pts_a: np.ndarray, pts_b: np.ndarray) -> float:
    return 0.5 * (_mean_nn_distance(pts_a, pts_b) + _mean_nn_distance(pts_b, pts_a))


def _best_rotation_so3_90(gt_pts: np.ndarray, pred_pts: np.ndarray) -> np.ndarray:
    best_r = np.eye(3, dtype=np.float64)
    best_cd = float("inf")
    for rot in _SO3_90_ROTATIONS:
        cd = _symmetric_chamfer(gt_pts, pred_pts @ rot.T)
        if cd < best_cd:
            best_cd = cd
            best_r = rot
    return best_r


def _voxel_iou(
    gt_mesh: trimesh.Trimesh, pred_mesh: trimesh.Trimesh, max_grid_dim: int = 36
) -> tuple[float | None, float | None]:
    if not _HAS_SCIPY:
        return None, None

    union_min = np.minimum(gt_mesh.bounds[0], pred_mesh.bounds[0])
    union_max = np.maximum(gt_mesh.bounds[1], pred_mesh.bounds[1])
    span = union_max - union_min
    pitch = float(max(span.max() / max_grid_dim, 1.0))

    try:
        vg_gt = gt_mesh.voxelized(pitch=pitch).fill()
        vg_pred = pred_mesh.voxelized(pitch=pitch).fill()
    except Exception:
        return None, round(pitch, 3)

    axes = [
        np.arange(union_min[i] + pitch * 0.5, union_max[i] + pitch * 0.5, pitch)
        for i in range(3)
    ]
    gx, gy, gz = np.meshgrid(axes[0], axes[1], axes[2], indexing="ij")
    grid_pts = np.column_stack([gx.ravel(), gy.ravel(), gz.ravel()])

    occ_gt = vg_gt.is_filled(grid_pts)
    occ_pred = vg_pred.is_filled(grid_pts)

    union = int(np.sum(occ_gt | occ_pred))
    if union == 0:
        return 0.0, round(pitch, 3)
    inter = int(np.sum(occ_gt & occ_pred))
    return round(inter / union, 4), round(pitch, 3)


def evaluate_meshes(
    gt_stl: Path, pred_stl: Path, n_points: int = 4096
) -> MeshMetrics:
    gt_centered = _center_to_bbox(_load_mesh(gt_stl))
    pred_centered = _center_to_bbox(_load_mesh(pred_stl))

    gt_coarse, _ = trimesh.sample.sample_surface(gt_centered, 400, seed=42)
    pred_coarse, _ = trimesh.sample.sample_surface(pred_centered, 400, seed=42)
    best_r = _best_rotation_so3_90(gt_coarse, pred_coarse)

    tf = np.eye(4, dtype=np.float64)
    tf[:3, :3] = best_r
    pred_aligned = pred_centered.copy()
    pred_aligned.apply_transform(tf)

    gt_pts, _ = trimesh.sample.sample_surface(gt_centered, n_points, seed=42)
    pred_pts, _ = trimesh.sample.sample_surface(pred_aligned, n_points, seed=42)
    chamfer = _symmetric_chamfer(gt_pts, pred_pts)

    gt_dims = np.array(gt_centered.extents, dtype=np.float64)
    pred_dims = np.array(pred_aligned.extents, dtype=np.float64)
    max_bbox_err = float(np.max(np.abs(pred_dims - gt_dims)))

    gt_vol = float(gt_centered.volume) if gt_centered.is_watertight else 0.0
    pred_vol = float(pred_aligned.volume) if pred_aligned.is_watertight else 0.0
    vol_err_pct: float | None = None
    if gt_vol > 1e-6 and pred_aligned.is_watertight:
        vol_err_pct = round(abs(pred_vol - gt_vol) / gt_vol * 100.0, 2)

    iou_3d, pitch = _voxel_iou(gt_centered, pred_aligned)
    is_identity = bool(np.allclose(best_r, np.eye(3)))

    return MeshMetrics(
        gt_watertight=bool(gt_centered.is_watertight),
        pred_watertight=bool(pred_aligned.is_watertight),
        gt_dims_mm=[round(float(x), 2) for x in gt_dims],
        pred_dims_aligned_mm=[round(float(x), 2) for x in pred_dims],
        max_bbox_error_mm=round(max_bbox_err, 2),
        volume_error_pct=vol_err_pct,
        chamfer_mm=round(chamfer, 4),
        iou_3d=iou_3d,
        voxel_pitch_mm=pitch,
        rotation_aligned=not is_identity,
    )
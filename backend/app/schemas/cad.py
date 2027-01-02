from typing import Literal
from pydantic import BaseModel, Field


class CriticVerdict(BaseModel):
    passed: bool = Field(description="True only if the 3D render matches all user constraints.")
    visual_defects: list[str] = Field(
        default_factory=list,
        description="List of specific geometric or alignment defects seen in the 2x2 render.",
    )
    suggested_code_fix: str = Field(
        default="",
        description="Concrete CadQuery code instructions to fix the defects.",
    )


class IterationLog(BaseModel):
    iteration: int
    status: Literal["COMPILE_ERROR", "GEOMETRY_ERROR", "VISUAL_FAIL", "PASSED", "COMPILED"]
    dimensions_mm: dict[str, float] | None = None
    feedback: str = ""
    multiview_path: str | None = None


class GenerationResult(BaseModel):
    job_id: str
    passed: bool
    iterations_used: int
    final_code: str
    stl_path: str | None = None
    step_path: str | None = None
    multiview_path: str | None = None
    logs: list[IterationLog] = Field(default_factory=list)
    prompt: str | None = None
    parent_job_id: str | None = None
    created_at: str | None = None


class JobSummary(BaseModel):
    job_id: str
    status: Literal["PASSED", "COMPILED", "FAILED", "INCOMPLETE"]
    iterations_used: int
    latest_iter: int = 1
    prompt: str | None = None
    parent_job_id: str | None = None
    created_at: str
    dimensions_mm: dict[str, float] | None = None
    has_stl: bool = False
    has_step: bool = False
    has_code: bool = False
    latest_multiview_url: str | None = None
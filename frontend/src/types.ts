export type IterationStatus =
  | "COMPILE_ERROR"
  | "GEOMETRY_ERROR"
  | "VISUAL_FAIL"
  | "PASSED";

export interface IterationLog {
  iteration: number;
  status: IterationStatus;
  dimensions_mm: Record<string, number> | null;
  feedback: string;
  multiview_path: string | null;
}

export interface GenerationResult {
  job_id: string;
  passed: boolean;
  iterations_used: number;
  final_code: string;
  stl_path: string | null;
  step_path: string | null;
  multiview_path: string | null;
  logs: IterationLog[];
}

export interface HealthResponse {
  status: string;
  sandbox_mode: string;
  gemini_model: string;
}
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

export type CadStreamEvent =
  | { type: "job_started"; job_id: string; max_iters: number }
  | {
      type: "iter_started";
      job_id: string;
      iter: number;
      max_iters: number;
      message: string;
    }
  | { type: "vlm_coder_started"; job_id: string; iter: number; max_iters: number }
  | {
      type: "vlm_coder_done";
      job_id: string;
      iter: number;
      code: string;
      elapsed_s: number;
    }
  | { type: "sandbox_started"; job_id: string; iter: number }
  | {
      type: "sandbox_error";
      job_id: string;
      iter: number;
      status: "COMPILE_ERROR" | "GEOMETRY_ERROR";
      error: string;
      dimensions_mm: Record<string, number> | null;
      elapsed_s: number;
    }
  | {
      type: "sandbox_compiled";
      job_id: string;
      iter: number;
      stl_url: string | null;
      step_url: string | null;
      multiview_url: string | null;
      dimensions_mm: Record<string, number> | null;
      elapsed_s: number;
    }
  | { type: "vlm_critic_started"; job_id: string; iter: number }
  | {
      type: "vlm_critic_done";
      job_id: string;
      iter: number;
      passed: boolean;
      visual_defects: string[];
      suggested_code_fix: string;
      elapsed_s: number;
    }
  | { type: "job_completed"; result: GenerationResult }
  | { type: "job_error"; error: string };

export interface StreamTimelineItem {
  id: number;
  label: string;
  tone: "info" | "ok" | "warn" | "fail";
  elapsed_s?: number;
}
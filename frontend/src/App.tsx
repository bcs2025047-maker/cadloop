import { useEffect, useRef, useState } from "react";
import {
  Activity,
  AlertTriangle,
  Box,
  Check,
  CheckCircle2,
  Code2,
  Copy,
  Download,
  Image as ImageIcon,
  Loader2,
  Sparkles,
  Square,
  XCircle,
} from "lucide-react";
import { SketchPad } from "./components/SketchPad";
import { STLViewer } from "./components/STLViewer";
import type {
  CadStreamEvent,
  GenerationResult,
  HealthResponse,
  IterationStatus,
  StreamTimelineItem,
} from "./types";

const API_BASE = import.meta.env.VITE_API_BASE ?? "";

const PRESETS = [
  {
    label: "L-Bracket",
    text: "Create an L-shaped mounting bracket: 60mm base, 50mm vertical wall, 30mm wide, 6mm thick, with two 6mm mounting holes on the horizontal base and a 4mm fillet on the inner corner.",
  },
  {
    label: "Bolt Flange",
    text: "Create a circular pipe flange: 80mm outer diameter, 10mm thick base plate, 30mm center through-hole, and four 8mm bolt holes evenly spaced on a 60mm bolt circle diameter.",
  },
  {
    label: "Sensor Box",
    text: "Create an open-top rectangular electronics enclosure: 70mm long, 50mm wide, 25mm tall, 3mm wall and floor thickness, 4mm outer vertical corner fillets, and a 10mm circular cable hole centered on one short wall.",
  },
];

function statusMeta(status: IterationStatus) {
  switch (status) {
    case "PASSED":
      return { label: "Passed", cls: "badge-pass", Icon: CheckCircle2 };
    case "VISUAL_FAIL":
      return { label: "Visual Fail", cls: "badge-warn", Icon: AlertTriangle };
    case "GEOMETRY_ERROR":
      return { label: "Geometry Error", cls: "badge-fail", Icon: XCircle };
    default:
      return { label: "Compile Error", cls: "badge-fail", Icon: XCircle };
  }
}

function parseSseBlock(block: string): CadStreamEvent | null {
  const dataLines: string[] = [];
  for (const line of block.split("\n")) {
    if (!line || line.startsWith(":")) continue;
    if (line.startsWith("data:")) {
      dataLines.push(line.startsWith("data: ") ? line.slice(6) : line.slice(5));
    }
  }
  if (dataLines.length === 0) return null;
  return JSON.parse(dataLines.join("\n")) as CadStreamEvent;
}

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState(false);

  const [prompt, setPrompt] = useState(PRESETS[0].text);
  const [maxIterations, setMaxIterations] = useState(3);
  const [sketchFile, setSketchFile] = useState<File | null>(null);

  const [isGenerating, setIsGenerating] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [streamStatus, setStreamStatus] = useState<string | null>(null);
  const [timeline, setTimeline] = useState<StreamTimelineItem[]>([]);
  const [error, setError] = useState<string | null>(null);

  const [result, setResult] = useState<GenerationResult | null>(null);
  const [selectedIter, setSelectedIter] = useState<number>(1);
  const [activeTab, setActiveTab] = useState<"3d" | "multiview" | "code">("3d");
  const [copied, setCopied] = useState(false);

  const abortRef = useRef<AbortController | null>(null);
  const nextTimelineIdRef = useRef(1);

  const pushTimeline = (
    label: string,
    tone: StreamTimelineItem["tone"],
    elapsed_s?: number
  ) => {
    const id = nextTimelineIdRef.current++;
    setTimeline((prev) => [...prev, { id, label, tone, elapsed_s }]);
  };

  useEffect(() => {
    fetch(`${API_BASE}/api/health`)
      .then((res) => {
        if (!res.ok) throw new Error("Health check failed");
        return res.json() as Promise<HealthResponse>;
      })
      .then((data) => {
        setHealth(data);
        setHealthError(false);
      })
      .catch(() => setHealthError(true));

    return () => {
      abortRef.current?.abort();
    };
  }, []);

  useEffect(() => {
    if (!isGenerating) {
      setElapsedSec(0);
      return;
    }
    const start = Date.now();
    const id = window.setInterval(() => {
      setElapsedSec(Math.floor((Date.now() - start) / 1000));
    }, 1000);
    return () => window.clearInterval(id);
  }, [isGenerating]);

  const handleCancel = () => {
    abortRef.current?.abort();
  };

  const handleGenerate = async () => {
    if (prompt.trim().length < 5) {
      setError("Please enter a prompt of at least 5 characters.");
      return;
    }

    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;

    setIsGenerating(true);
    setError(null);
    setTimeline([]);
    setStreamStatus("Connecting to stream…");
    nextTimelineIdRef.current = 1;

    // Local refs avoid stale React state closures across SSE frames
    const iterMultiviews = new Map<number, string | null>();
    let lastDims: Record<string, number> | null = null;
    let hasCompiledStl = false;
    let gotTerminalEvent = false;

    const handleEvent = (ev: CadStreamEvent) => {
      switch (ev.type) {
        case "job_started":
          setResult({
            job_id: ev.job_id,
            passed: false,
            iterations_used: 0,
            final_code: "",
            stl_path: null,
            step_path: null,
            multiview_path: null,
            logs: [],
          });
          setSelectedIter(1);
          setStreamStatus(`Job ${ev.job_id} started (max ${ev.max_iters} iters)`);
          pushTimeline(`Job ${ev.job_id} started`, "info");
          break;

        case "iter_started":
          lastDims = null;
          setSelectedIter(ev.iter);
          setStreamStatus(`Iter ${ev.iter}/${ev.max_iters} · ${ev.message}`);
          pushTimeline(`Iteration ${ev.iter}/${ev.max_iters} — ${ev.message}`, "info");
          break;

        case "vlm_coder_started":
          setStreamStatus(`Iter ${ev.iter}/${ev.max_iters} · Coder VLM writing CadQuery…`);
          break;

        case "vlm_coder_done":
          setResult((prev) =>
            prev
              ? { ...prev, final_code: ev.code, iterations_used: ev.iter }
              : prev
          );
          if (!hasCompiledStl) {
            setActiveTab("code");
          }
          pushTimeline(`Iter ${ev.iter} Coder VLM returned script`, "ok", ev.elapsed_s);
          break;

        case "sandbox_started":
          setStreamStatus(`Iter ${ev.iter} · Compiling & rendering in Docker…`);
          break;

        case "sandbox_error":
          lastDims = ev.dimensions_mm;
          setResult((prev) =>
            prev
              ? {
                  ...prev,
                  iterations_used: ev.iter,
                  logs: [
                    ...prev.logs,
                    {
                      iteration: ev.iter,
                      status: ev.status,
                      dimensions_mm: ev.dimensions_mm,
                      feedback: ev.error,
                      multiview_path: null,
                    },
                  ],
                }
              : prev
          );
          pushTimeline(
            `Iter ${ev.iter} ${ev.status === "GEOMETRY_ERROR" ? "Geometry Error" : "Compile Error"}`,
            "fail",
            ev.elapsed_s
          );
          break;

        case "sandbox_compiled":
          lastDims = ev.dimensions_mm;
          iterMultiviews.set(ev.iter, ev.multiview_url);
          if (ev.stl_url) {
            hasCompiledStl = true;
            setActiveTab("3d");
          }
          setResult((prev) =>
            prev
              ? {
                  ...prev,
                  iterations_used: ev.iter,
                  stl_path: ev.stl_url,
                  step_path: ev.step_url,
                  multiview_path: ev.multiview_url,
                }
              : prev
          );
          pushTimeline(
            `Iter ${ev.iter} Docker compiled & rendered`,
            "ok",
            ev.elapsed_s
          );
          break;

        case "vlm_critic_started":
          setStreamStatus(`Iter ${ev.iter} · Critic VLM inspecting 2×2 render…`);
          break;

        case "vlm_critic_done": {
          const feedback = ev.passed
            ? "Passed visual and geometric inspection."
            : `Visual defects: ${ev.visual_defects.join("; ")}${
                ev.suggested_code_fix ? `\nSuggested fix: ${ev.suggested_code_fix}` : ""
              }`;
          const mvUrl = iterMultiviews.get(ev.iter) ?? null;
          setResult((prev) =>
            prev
              ? {
                  ...prev,
                  iterations_used: ev.iter,
                  passed: ev.passed,
                  logs: [
                    ...prev.logs,
                    {
                      iteration: ev.iter,
                      status: ev.passed ? "PASSED" : "VISUAL_FAIL",
                      dimensions_mm: lastDims,
                      feedback,
                      multiview_path: mvUrl,
                    },
                  ],
                }
              : prev
          );
          pushTimeline(
            `Iter ${ev.iter} Critic ${ev.passed ? "PASSED" : "requested fix"}`,
            ev.passed ? "ok" : "warn",
            ev.elapsed_s
          );
          break;
        }

        case "job_completed":
          gotTerminalEvent = true;
          setResult(ev.result);
          setSelectedIter(ev.result.iterations_used || 1);
          setActiveTab(ev.result.stl_path ? "3d" : "code");
          setStreamStatus(null);
          pushTimeline(
            ev.result.passed ? "Completed — PASSED" : "Completed — max iterations reached",
            ev.result.passed ? "ok" : "warn"
          );
          break;

        case "job_error":
          gotTerminalEvent = true;
          setError(ev.error);
          setStreamStatus(null);
          pushTimeline(`Job failed: ${ev.error}`, "fail");
          break;
      }
    };

    try {
      const form = new FormData();
      form.append("prompt", prompt.trim());
      form.append("max_iterations", String(maxIterations));
      if (sketchFile) {
        form.append("sketch", sketchFile);
      }

      const res = await fetch(`${API_BASE}/api/generate/stream`, {
        method: "POST",
        body: form,
        signal: controller.signal,
      });
      if (!res.ok) {
        const body = await res.text();
        throw new Error(`HTTP ${res.status}: ${body.slice(0, 240)}`);
      }
      if (!res.body) {
        throw new Error("Streaming response body is unavailable in this browser.");
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");

        let boundary = buffer.indexOf("\n\n");
        while (boundary !== -1) {
          const rawBlock = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          const ev = parseSseBlock(rawBlock);
          if (ev) handleEvent(ev);
          boundary = buffer.indexOf("\n\n");
        }
      }

      buffer += decoder.decode().replace(/\r\n/g, "\n");
      if (buffer.trim()) {
        const ev = parseSseBlock(buffer);
        if (ev) handleEvent(ev);
      }

      if (!gotTerminalEvent && !controller.signal.aborted) {
        setError("Stream ended unexpectedly before job completed.");
      }
    } catch (err) {
      if ((err as Error).name === "AbortError") {
        pushTimeline("Stream stopped in browser (active backend call finishes)", "warn");
      } else {
        setError((err as Error).message || "Generation failed.");
      }
    } finally {
      if (abortRef.current === controller) {
        abortRef.current = null;
      }
      setStreamStatus(null);
      setIsGenerating(false);
    }
  };

  const handleLoadSample = async () => {
    setError(null);
    setTimeline([]);
    setStreamStatus(null);
    try {
      const base = `${API_BASE}/api/artifacts/8b04f420/iter_1`;
      const [metaRes, codeRes] = await Promise.all([
        fetch(`${base}/result.json`),
        fetch(`${base}/part.py`),
      ]);
      if (!metaRes.ok || !codeRes.ok) {
        throw new Error(
          "Sample job 8b04f420 not found on backend. Confirm FastAPI is running."
        );
      }
      const meta = (await metaRes.json()) as {
        dimensions_mm?: Record<string, number>;
      };
      const code = await codeRes.text();

      setResult({
        job_id: "8b04f420",
        passed: true,
        iterations_used: 1,
        final_code: code,
        stl_path: `${base}/output.stl`,
        step_path: `${base}/output.step`,
        multiview_path: `${base}/multiview.png`,
        logs: [
          {
            iteration: 1,
            status: "PASSED",
            dimensions_mm: meta.dimensions_mm ?? { x: 60, y: 30, z: 50 },
            feedback: "Loaded verified sample artifact (job 8b04f420).",
            multiview_path: `${base}/multiview.png`,
          },
        ],
      });
      setSelectedIter(1);
      setActiveTab("3d");
    } catch (err) {
      setError((err as Error).message || "Failed to load sample.");
    }
  };

  const handleCopyCode = async () => {
    if (!result?.final_code) return;
    await navigator.clipboard.writeText(result.final_code);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1800);
  };

  const selectedLog = result?.logs.find((l) => l.iteration === selectedIter);
  const activeMultiviewUrl = selectedLog?.multiview_path
    ? `${API_BASE}${selectedLog.multiview_path}`
    : result?.multiview_path
      ? `${API_BASE}${result.multiview_path}`
      : null;
  const activeStlUrl = result?.stl_path ? `${API_BASE}${result.stl_path}` : null;
  const activeStepUrl = result?.step_path ? `${API_BASE}${result.step_path}` : null;

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <Box size={22} className="brand-icon" />
          <div>
            <h1>CadLoop</h1>
            <span className="brand-sub">Closed-Loop Multimodal 3D CAD</span>
          </div>
        </div>

        <div className="topbar-right">
          <button
            type="button"
            className="btn-secondary"
            onClick={() => void handleLoadSample()}
            disabled={isGenerating}
          >
            Load Sample (8b04f420)
          </button>

          {health ? (
            <div className="health-pill online">
              <span className="dot" />
              {health.sandbox_mode} · {health.gemini_model}
            </div>
          ) : healthError ? (
            <div className="health-pill offline">
              <span className="dot" />
              Backend offline (port 8000)
            </div>
          ) : (
            <div className="health-pill">Checking API…</div>
          )}
        </div>
      </header>

      <main className="workspace">
        <section className="panel panel-left">
          <div className="field">
            <div className="field-header">
              <label className="label" htmlFor="prompt-input">
                CAD Specification
              </label>
              <div className="presets">
                {PRESETS.map((p) => (
                  <button
                    key={p.label}
                    type="button"
                    className="chip"
                    onClick={() => setPrompt(p.text)}
                  >
                    {p.label}
                  </button>
                ))}
              </div>
            </div>
            <textarea
              id="prompt-input"
              rows={5}
              value={prompt}
              onChange={(e) => setPrompt(e.target.value)}
              placeholder="Describe exact millimeter dimensions, holes, cutouts, and fillets..."
            />
          </div>

          <SketchPad onSketchChange={setSketchFile} />

          <div className="controls-row">
            <label className="iter-select">
              <span className="label">Max Iterations</span>
              <select
                value={maxIterations}
                onChange={(e) => setMaxIterations(Number(e.target.value))}
                disabled={isGenerating}
              >
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n} value={n}>
                    {n}
                  </option>
                ))}
              </select>
            </label>

            <button
              type="button"
              className="btn-primary"
              onClick={() => void handleGenerate()}
              disabled={isGenerating}
            >
              {isGenerating ? (
                <>
                  <Loader2 size={16} className="spin" />
                  Running… {elapsedSec}s
                </>
              ) : (
                <>
                  <Sparkles size={16} />
                  Generate 3D CAD
                </>
              )}
            </button>

            {isGenerating && (
              <button
                type="button"
                className="btn-cancel"
                onClick={handleCancel}
                title="Stop listening to stream"
              >
                <Square size={13} />
                Stop
              </button>
            )}
          </div>

          {(streamStatus || timeline.length > 0) && (
            <div className="stream-panel">
              <div className="stream-header">
                <span className="label">
                  <Activity size={13} /> Live Pipeline
                </span>
                {streamStatus && (
                  <span className="stream-status">{streamStatus}</span>
                )}
              </div>
              {timeline.length > 0 && (
                <ul className="stream-list">
                  {timeline.map((item) => (
                    <li key={item.id} className={`stream-row ${item.tone}`}>
                      <span className="stream-dot" />
                      <span className="stream-label">{item.label}</span>
                      {typeof item.elapsed_s === "number" && (
                        <span className="stream-time">{item.elapsed_s}s</span>
                      )}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}

          {error && <div className="error-banner">{error}</div>}

          {result && (
            <div className="logs-section">
              <div className="logs-header">
                <span className="label">
                  Job <code>{result.job_id}</code> · {result.iterations_used} iter
                </span>
                <span
                  className={`badge ${
                    result.passed
                      ? "badge-pass"
                      : isGenerating
                        ? "badge-warn"
                        : "badge-fail"
                  }`}
                >
                  {result.passed
                    ? "PASSED"
                    : isGenerating
                      ? "RUNNING"
                      : "MAX ITERS REACHED"}
                </span>
              </div>

              <div className="logs-list">
                {result.logs.map((log) => {
                  const meta = statusMeta(log.status);
                  const Icon = meta.Icon;
                  return (
                    <button
                      key={log.iteration}
                      type="button"
                      className={`log-card ${selectedIter === log.iteration ? "selected" : ""}`}
                      onClick={() => setSelectedIter(log.iteration)}
                    >
                      <div className="log-card-top">
                        <strong>Iteration {log.iteration}</strong>
                        <span className={`badge ${meta.cls}`}>
                          <Icon size={12} /> {meta.label}
                        </span>
                      </div>
                      {log.dimensions_mm && (
                        <div className="log-dims">
                          {log.dimensions_mm.x} × {log.dimensions_mm.y} ×{" "}
                          {log.dimensions_mm.z} mm
                        </div>
                      )}
                      <p className="log-feedback">{log.feedback}</p>
                    </button>
                  );
                })}
              </div>
            </div>
          )}
        </section>

        <section className="panel panel-right">
          <div className="viewport-header">
            <div className="tabs">
              <button
                type="button"
                className={activeTab === "3d" ? "active" : ""}
                onClick={() => setActiveTab("3d")}
              >
                <Box size={15} /> 3D Viewport (STL)
              </button>
              <button
                type="button"
                className={activeTab === "multiview" ? "active" : ""}
                onClick={() => setActiveTab("multiview")}
              >
                <ImageIcon size={15} /> Multi-View PNG
              </button>
              <button
                type="button"
                className={activeTab === "code" ? "active" : ""}
                onClick={() => setActiveTab("code")}
              >
                <Code2 size={15} /> CadQuery Code
              </button>
            </div>

            <div className="downloads">
              {activeStepUrl && (
                <a className="btn-download" href={activeStepUrl} download>
                  <Download size={14} /> .STEP
                </a>
              )}
              {activeStlUrl && (
                <a className="btn-download" href={activeStlUrl} download>
                  <Download size={14} /> .STL
                </a>
              )}
            </div>
          </div>

          <div className="viewport-body">
            {activeTab === "3d" && <STLViewer stlUrl={activeStlUrl} />}

            {activeTab === "multiview" && (
              <div className="multiview-wrap">
                {activeMultiviewUrl ? (
                  <img
                    src={activeMultiviewUrl}
                    alt={`Iteration ${selectedIter} 2x2 render`}
                  />
                ) : (
                  <div className="viewer-empty">
                    <ImageIcon size={38} strokeWidth={1.3} />
                    <p>No rendered image for this iteration yet.</p>
                  </div>
                )}
              </div>
            )}

            {activeTab === "code" && (
              <div className="code-wrap">
                {result?.final_code ? (
                  <>
                    <button
                      type="button"
                      className="btn-copy"
                      onClick={() => void handleCopyCode()}
                    >
                      {copied ? <Check size={14} /> : <Copy size={14} />}
                      {copied ? "Copied" : "Copy Python"}
                    </button>
                    <pre>
                      <code>{result.final_code}</code>
                    </pre>
                  </>
                ) : (
                  <div className="viewer-empty">
                    <Code2 size={38} strokeWidth={1.3} />
                    <p>Generated CadQuery Python script will appear here.</p>
                  </div>
                )}
              </div>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}
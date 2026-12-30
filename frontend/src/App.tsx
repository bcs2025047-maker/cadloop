
import { useEffect, useState } from "react";
import {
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
  XCircle,
} from "lucide-react";
import { SketchPad } from "./components/SketchPad";
import { STLViewer } from "./components/STLViewer";
import type {
  GenerationResult,
  HealthResponse,
  IterationStatus,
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

export default function App() {
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [healthError, setHealthError] = useState(false);

  const [prompt, setPrompt] = useState(PRESETS[0].text);
  const [maxIterations, setMaxIterations] = useState(3);
  const [sketchFile, setSketchFile] = useState<File | null>(null);

  const [isGenerating, setIsGenerating] = useState(false);
  const [elapsedSec, setElapsedSec] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const [result, setResult] = useState<GenerationResult | null>(null);
  const [selectedIter, setSelectedIter] = useState<number>(1);
  const [activeTab, setActiveTab] = useState<"3d" | "multiview" | "code">("3d");
  const [copied, setCopied] = useState(false);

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

  const handleGenerate = async () => {
    if (prompt.trim().length < 5) {
      setError("Please enter a prompt of at least 5 characters.");
      return;
    }
    setIsGenerating(true);
    setError(null);
    try {
      const form = new FormData();
      form.append("prompt", prompt.trim());
      form.append("max_iterations", String(maxIterations));
      if (sketchFile) {
        form.append("sketch", sketchFile);
      }

      const res = await fetch(`${API_BASE}/api/generate`, {
        method: "POST",
        body: form,
      });
      if (!res.ok) {
        const body = await res.text();
        throw new Error(`HTTP ${res.status}: ${body.slice(0, 240)}`);
      }
      const data = (await res.json()) as GenerationResult;
      setResult(data);
      setSelectedIter(data.iterations_used || 1);
      setActiveTab(data.stl_path ? "3d" : "code");
    } catch (err) {
      setError((err as Error).message || "Generation failed.");
    } finally {
      setIsGenerating(false);
    }
  };

  const handleLoadSample = async () => {
    setError(null);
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
                  Running loop… {elapsedSec}s
                </>
              ) : (
                <>
                  <Sparkles size={16} />
                  Generate 3D CAD
                </>
              )}
            </button>
          </div>

          {error && <div className="error-banner">{error}</div>}

          {result && (
            <div className="logs-section">
              <div className="logs-header">
                <span className="label">
                  Job <code>{result.job_id}</code> · {result.iterations_used}{" "}
                  iter
                </span>
                <span
                  className={`badge ${result.passed ? "badge-pass" : "badge-fail"}`}
                >
                  {result.passed ? "PASSED" : "MAX ITERS REACHED"}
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
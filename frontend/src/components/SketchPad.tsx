import { useCallback, useEffect, useRef, useState } from "react";
import type { ChangeEvent, PointerEvent } from "react";
import { Eraser, Pencil, Trash2, Upload } from "lucide-react";

interface SketchPadProps {
  onSketchChange: (file: File | null) => void;
}

export function SketchPad({ onSketchChange }: SketchPadProps) {
  const [mode, setMode] = useState<"draw" | "upload">("draw");
  const [tool, setTool] = useState<"pen" | "eraser">("pen");
  const [uploadPreview, setUploadPreview] = useState<string | null>(null);
  const [uploadName, setUploadName] = useState<string>("");

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const drawingRef = useRef(false);
  const hasInkRef = useRef(false);

  const resetCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    hasInkRef.current = false;
  }, []);

  useEffect(() => {
    resetCanvas();
  }, [resetCanvas]);

  useEffect(() => {
    return () => {
      if (uploadPreview) URL.revokeObjectURL(uploadPreview);
    };
  }, [uploadPreview]);

  const getPoint = (e: PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current!;
    const rect = canvas.getBoundingClientRect();
    return {
      x: ((e.clientX - rect.left) * canvas.width) / rect.width,
      y: ((e.clientY - rect.top) * canvas.height) / rect.height,
    };
  };

  const handlePointerDown = (e: PointerEvent<HTMLCanvasElement>) => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx) return;
    canvas.setPointerCapture(e.pointerId);
    drawingRef.current = true;
    const { x, y } = getPoint(e);
    ctx.beginPath();
    ctx.moveTo(x, y);
    ctx.lineCap = "round";
    ctx.lineJoin = "round";
    ctx.strokeStyle = tool === "eraser" ? "#ffffff" : "#0f172a";
    ctx.lineWidth = tool === "eraser" ? 18 : 3;
    ctx.lineTo(x + 0.1, y + 0.1);
    ctx.stroke();
    hasInkRef.current = true;
  };

  const handlePointerMove = (e: PointerEvent<HTMLCanvasElement>) => {
    if (!drawingRef.current) return;
    const ctx = canvasRef.current?.getContext("2d");
    if (!ctx) return;
    const { x, y } = getPoint(e);
    ctx.lineTo(x, y);
    ctx.stroke();
  };

  const exportCanvasToFile = () => {
    const canvas = canvasRef.current;
    if (!canvas || !hasInkRef.current) {
      onSketchChange(null);
      return;
    }
    canvas.toBlob((blob) => {
      if (!blob) return;
      onSketchChange(new File([blob], "sketch.png", { type: "image/png" }));
    }, "image/png");
  };

  const handlePointerUp = () => {
    if (!drawingRef.current) return;
    drawingRef.current = false;
    exportCanvasToFile();
  };

  const handleClearDraw = () => {
    resetCanvas();
    onSketchChange(null);
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    if (uploadPreview) URL.revokeObjectURL(uploadPreview);
    setUploadPreview(URL.createObjectURL(file));
    setUploadName(file.name);
    onSketchChange(file);
  };

  const handleClearUpload = () => {
    if (uploadPreview) URL.revokeObjectURL(uploadPreview);
    setUploadPreview(null);
    setUploadName("");
    onSketchChange(null);
  };

  const switchMode = (next: "draw" | "upload") => {
    if (next === mode) return;
    setMode(next);
    if (next === "draw") {
      if (hasInkRef.current) exportCanvasToFile();
      else onSketchChange(null);
    } else {
      handleClearUpload();
    }
  };

  return (
    <div className="sketch-box">
      <div className="sketch-header">
        <span className="label">Optional 2D Sketch</span>
        <div className="segmented">
          <button
            type="button"
            className={mode === "draw" ? "active" : ""}
            onClick={() => switchMode("draw")}
          >
            <Pencil size={13} /> Draw
          </button>
          <button
            type="button"
            className={mode === "upload" ? "active" : ""}
            onClick={() => switchMode("upload")}
          >
            <Upload size={13} /> Upload
          </button>
        </div>
      </div>

      {mode === "draw" ? (
        <>
          <canvas
            ref={canvasRef}
            width={520}
            height={260}
            className="sketch-canvas"
            onPointerDown={handlePointerDown}
            onPointerMove={handlePointerMove}
            onPointerUp={handlePointerUp}
            onPointerCancel={handlePointerUp}
          />
          <div className="sketch-actions">
            <div className="tool-group">
              <button
                type="button"
                className={`btn-mini ${tool === "pen" ? "active" : ""}`}
                onClick={() => setTool("pen")}
              >
                <Pencil size={13} /> Pen
              </button>
              <button
                type="button"
                className={`btn-mini ${tool === "eraser" ? "active" : ""}`}
                onClick={() => setTool("eraser")}
              >
                <Eraser size={13} /> Eraser
              </button>
            </div>
            <button type="button" className="btn-mini" onClick={handleClearDraw}>
              <Trash2 size={13} /> Clear
            </button>
          </div>
        </>
      ) : (
        <div className="upload-area">
          {uploadPreview ? (
            <div className="upload-preview-wrap">
              <img src={uploadPreview} alt="Uploaded sketch" />
              <div className="upload-meta">
                <span>{uploadName}</span>
                <button
                  type="button"
                  className="btn-mini"
                  onClick={handleClearUpload}
                >
                  <Trash2 size={13} /> Remove
                </button>
              </div>
            </div>
          ) : (
            <label className="upload-drop">
              <Upload size={22} />
              <span>Click to choose PNG, JPG, or WEBP (max 10 MB)</span>
              <input
                type="file"
                accept=".png,.jpg,.jpeg,.webp,image/png,image/jpeg,image/webp"
                onChange={handleFileChange}
                hidden
              />
            </label>
          )}
        </div>
      )}
    </div>
  );
}
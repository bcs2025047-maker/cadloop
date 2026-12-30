import { useEffect, useRef, useState } from "react";
import * as THREE from "three";
import { OrbitControls } from "three/examples/jsm/controls/OrbitControls.js";
import { STLLoader } from "three/examples/jsm/loaders/STLLoader.js";
import { Box, RotateCcw } from "lucide-react";

interface STLViewerProps {
  stlUrl: string | null;
}

export function STLViewer({ stlUrl }: STLViewerProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const materialRef = useRef<THREE.MeshStandardMaterial | null>(null);
  const cameraRef = useRef<THREE.PerspectiveCamera | null>(null);
  const controlsRef = useRef<OrbitControls | null>(null);
  const wireframeRef = useRef(false);
  const homeViewRef = useRef<{
    position: THREE.Vector3;
    target: THREE.Vector3;
  }>({
    position: new THREE.Vector3(85, 65, 85),
    target: new THREE.Vector3(0, 20, 0),
  });

  const [wireframe, setWireframe] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [meshDims, setMeshDims] = useState<[number, number, number] | null>(null);

  useEffect(() => {
    wireframeRef.current = wireframe;
    if (materialRef.current) {
      materialRef.current.wireframe = wireframe;
    }
  }, [wireframe]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const scene = new THREE.Scene();
    scene.background = new THREE.Color("#0f172a");

    const width = container.clientWidth || 640;
    const height = container.clientHeight || 480;

    const camera = new THREE.PerspectiveCamera(42, width / height, 0.1, 5000);
    camera.position.copy(homeViewRef.current.position);
    cameraRef.current = camera;

    const renderer = new THREE.WebGLRenderer({ antialias: true });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2));
    renderer.setSize(width, height);
    container.appendChild(renderer.domElement);

    const controls = new OrbitControls(camera, renderer.domElement);
    controls.enableDamping = true;
    controls.dampingFactor = 0.08;
    controls.target.copy(homeViewRef.current.target);
    controls.update();
    controlsRef.current = controls;

    // Studio-style lighting for clean edge and fillet readability
    scene.add(new THREE.AmbientLight(0xffffff, 0.55));
    const keyLight = new THREE.DirectionalLight(0xffffff, 1.0);
    keyLight.position.set(120, 180, 100);
    scene.add(keyLight);
    const fillLight = new THREE.DirectionalLight(0x93c5fd, 0.45);
    fillLight.position.set(-100, 60, -120);
    scene.add(fillLight);

    const grid = new THREE.GridHelper(240, 24, 0x334155, 0x1e293b);
    scene.add(grid);
    const axes = new THREE.AxesHelper(30);
    axes.position.y = 0.05;
    scene.add(axes);

    const activeMesh: { current: THREE.Mesh | null } = { current: null };
    let rafId = 0;

    const animate = () => {
      rafId = requestAnimationFrame(animate);
      controls.update();
      renderer.render(scene, camera);
    };
    animate();

    const resizeObserver = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect || rect.width === 0 || rect.height === 0) return;
      camera.aspect = rect.width / rect.height;
      camera.updateProjectionMatrix();
      renderer.setSize(rect.width, rect.height);
    });
    resizeObserver.observe(container);

    const controller = new AbortController();

    async function loadStl(url: string) {
      setLoading(true);
      setError(null);
      try {
        const res = await fetch(url, { signal: controller.signal });
        if (!res.ok) {
          throw new Error(`HTTP ${res.status} loading STL`);
        }
        const buffer = await res.arrayBuffer();
        const loader = new STLLoader();
        const geometry = loader.parse(buffer);

        if (controller.signal.aborted) {
          geometry.dispose();
          return;
        }

        geometry.computeVertexNormals();
        geometry.computeBoundingBox();

        const box = geometry.boundingBox;
        const size = new THREE.Vector3(40, 40, 40);
        if (box) {
          const center = new THREE.Vector3();
          box.getSize(size);
          box.getCenter(center);
          // Center XY and rest Z=0 bottom face flush on the floor grid
          geometry.translate(-center.x, -center.y, -box.min.z);
          setMeshDims([
            Number(size.x.toFixed(1)),
            Number(size.y.toFixed(1)),
            Number(size.z.toFixed(1)),
          ]);
        }

        const material = new THREE.MeshStandardMaterial({
          color: 0x3b82f6,
          metalness: 0.25,
          roughness: 0.38,
          wireframe: wireframeRef.current,
        });
        materialRef.current = material;

        const mesh = new THREE.Mesh(geometry, material);
        // Convert CadQuery Z-up coordinates to Three.js Y-up
        mesh.rotation.x = -Math.PI / 2;
        scene.add(mesh);
        activeMesh.current = mesh;

        const maxDim = Math.max(size.x, size.y, size.z, 25);
        const dist = maxDim * 1.9;
        const target = new THREE.Vector3(0, size.z * 0.45, 0);
        const pos = new THREE.Vector3(dist * 0.9, dist * 0.72, dist * 0.9);
        homeViewRef.current = { position: pos, target };
        camera.position.copy(pos);
        controls.target.copy(target);
        controls.update();
      } catch (err) {
        if (!(err instanceof DOMException && err.name === "AbortError")) {
          setError(err instanceof Error ? err.message : "Failed to load STL mesh.");
        }
      } finally {
        if (!controller.signal.aborted) {
          setLoading(false);
        }
      }
    }

    if (stlUrl) {
      void loadStl(stlUrl);
    } else {
      setMeshDims(null);
      setError(null);
      setLoading(false);
    }

    return () => {
      controller.abort();
      cancelAnimationFrame(rafId);
      resizeObserver.disconnect();
      controls.dispose();
      if (activeMesh.current) {
        activeMesh.current.geometry.dispose();
        const mat = activeMesh.current.material;
        if (Array.isArray(mat)) {
          mat.forEach((m) => m.dispose());
        } else {
          mat.dispose();
        }
        activeMesh.current = null;
      }
      materialRef.current = null;
      renderer.dispose();
      if (container.contains(renderer.domElement)) {
        container.removeChild(renderer.domElement);
      }
    };
  }, [stlUrl]);

  const handleReset = () => {
    if (!cameraRef.current || !controlsRef.current) return;
    cameraRef.current.position.copy(homeViewRef.current.position);
    controlsRef.current.target.copy(homeViewRef.current.target);
    controlsRef.current.update();
  };

  return (
    <div className="viewer-shell">
      <div ref={containerRef} className="viewer-canvas" />

      {!stlUrl && (
        <div className="viewer-empty">
          <Box size={40} strokeWidth={1.3} />
          <p>
            Generate a CAD part or load sample <code>8b04f420</code> to inspect it in 3D.
          </p>
        </div>
      )}

      {loading && <div className="viewer-badge">Loading STL mesh…</div>}
      {error && <div className="viewer-badge viewer-badge-error">{error}</div>}

      {meshDims && !loading && (
        <div className="viewer-hud-bottom">
          <span>
            {meshDims[0]} × {meshDims[1]} × {meshDims[2]} mm (X × Y × Z)
          </span>
          <span className="muted">Drag to orbit · Scroll to zoom · Right-drag to pan</span>
        </div>
      )}

      {stlUrl && (
        <div className="viewer-toolbar">
          <button
            type="button"
            className={`btn-icon ${wireframe ? "active" : ""}`}
            onClick={() => setWireframe((prev) => !prev)}
            title="Toggle wireframe"
          >
            Wireframe
          </button>
          <button
            type="button"
            className="btn-icon"
            onClick={handleReset}
            title="Reset camera"
          >
            <RotateCcw size={14} />
            Reset
          </button>
        </div>
      )}
    </div>
  );
}
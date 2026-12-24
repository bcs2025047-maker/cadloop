FROM python:3.11-slim

# System dependencies for Open CASCADE (CadQuery) and headless PyVista rendering
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglu1-mesa \
    libxrender1 \
    libxcursor1 \
    libxinerama1 \
    libxi6 \
    xvfb \
    && rm -rf /var/lib/apt/lists/*

# Create non-root user for secure execution
RUN useradd -m -u 1000 sandboxuser
WORKDIR /workspace

RUN pip install --no-cache-dir cadquery trimesh pyvista pillow

COPY runner.py /workspace/runner.py
RUN chown -R sandboxuser:sandboxuser /workspace

USER sandboxuser

# xvfb-run provides a virtual display so PyVista can render PNGs headlessly
ENTRYPOINT ["xvfb-run", "-a", "python", "/workspace/runner.py"]
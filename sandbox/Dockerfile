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

# Software OpenGL + Xvfb utilities (placed after pip install to preserve cache)
RUN apt-get update && apt-get install -y --no-install-recommends \
    xauth \
    libgl1-mesa-dri \
    libosmesa6 \
    && rm -rf /var/lib/apt/lists/*

ENV LIBGL_ALWAYS_SOFTWARE=1
ENV PYVISTA_OFF_SCREEN=true
ENV DISPLAY=:99

COPY runner.py /workspace/runner.py
RUN chown -R sandboxuser:sandboxuser /workspace

USER sandboxuser

ENTRYPOINT ["sh", "-c", "Xvfb :99 -screen 0 1024x1024x24 -ac -nolisten tcp >/dev/null 2>&1 & sleep 1 && python -u /workspace/runner.py \"$@\"", "--"]
# Drone Security Analyst Agent - API service + React operations console (one port)
# Models are served by Ollama outside the container (GPU host); set OLLAMA_URL accordingly.

# ---- stage 1: build the React console (frontend/ -> frontend/dist) ----
FROM node:20-alpine AS console
WORKDIR /console
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# ---- stage 2: Python service ----
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    OLLAMA_URL=http://host.docker.internal:11434 \
    USE_VECTOR_INDEX=1 USE_LLM=1 \
    INCIDENT_DB=/app/runtime/incidents/incidents.db

# libgl/libglib for opencv-python
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY drone_agent/ drone_agent/
COPY config/ config/
COPY data/scenarios/ data/scenarios/
# labelled real frames + cached VLM/YOLO outputs: the console's Live monitoring replays these
COPY data/eval/ data/eval/
# sample clips for "Process a video" (fetched separately; see data/samples/SOURCES.md) and, for the hosted demo
# (DEMO_REPLAY=1), the model outputs recorded on the dev laptop by scripts/record_demo_outputs.py
COPY data/samples/ data/samples/
COPY data/demo/ data/demo/
COPY app.py .
COPY --from=console /console/dist frontend/dist

RUN useradd -m agent && mkdir -p runtime/incidents && chown -R agent /app
USER agent

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fs http://localhost:8000/ready || exit 1
# console: http://localhost:8000/app/   API docs: http://localhost:8000/docs
CMD ["uvicorn", "drone_agent.api:app", "--host", "0.0.0.0", "--port", "8000"]

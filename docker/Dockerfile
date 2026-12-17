# Multimodal Disaster Victim Detection System
# Build from the REPO ROOT:  docker build -t disaster-victim-app -f docker/Dockerfile .
# Run:                       docker run --rm -p 8501:8501 -e GROQ_API_KEY=your_key disaster-victim-app

FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

# System libraries OpenCV needs (same as packages.txt on Streamlit Cloud)
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install dependencies first so Docker can cache this layer.
# CPU-only PyTorch keeps the image much smaller than the default CUDA build.
COPY requirements.txt .
RUN pip install --extra-index-url https://download.pytorch.org/whl/cpu torch torchvision \
    && pip install -r requirements.txt

# Application code, model weights and modules
COPY . .

EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=60s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health')" || exit 1

# Run from dashboard/ so dashboard/.streamlit/config.toml (theme) is picked up
WORKDIR /app/dashboard
CMD ["streamlit", "run", "app.py", \
     "--server.port=8501", "--server.address=0.0.0.0", "--server.headless=true"]
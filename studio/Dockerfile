# SupoClip Studio: motion graphics + subtitles rendered with HyperFrames (Apache-2.0, by HeyGen).
# Node 22 + ffmpeg + Chrome libraries for the renderer, Python + OpenCV for planning and the 9:16 crop.
FROM node:22-bookworm-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
      ffmpeg ca-certificates curl \
      python3 python3-venv \
      libgbm1 libnss3 libatk-bridge2.0-0 libdrm2 libxcomposite1 libxdamage1 libxrandr2 \
      libcups2 libasound2 libpangocairo-1.0-0 libxshmfence1 libgtk-3-0 \
      fonts-liberation fonts-noto-core fonts-noto-color-emoji fonts-dejavu-core fontconfig \
    && rm -rf /var/lib/apt/lists/*

# HyperFrames renderer and GSAP (GSAP's own no-charge licence: https://gsap.com/standard-license).
# Versions are pinned so renders stay the same; bump them together and re-test.
ARG HYPERFRAMES_VERSION=0.9.66
ARG GSAP_VERSION=3.15.1
RUN npm install -g hyperframes@${HYPERFRAMES_VERSION} gsap@${GSAP_VERSION} && npm cache clean --force

# The pinned headless Chrome the renderer expects (linux/amd64; on Apple Silicon Docker runs this
# image under emulation, see docs/studio.md).
RUN hyperframes browser ensure

COPY requirements.txt /tmp/requirements.txt
RUN python3 -m venv /venv && /venv/bin/pip install --no-cache-dir -r /tmp/requirements.txt

ENV PATH="/venv/bin:${PATH}" \
    PRODUCER_LOW_MEMORY_MODE=false \
    PYTHONUNBUFFERED=1 \
    HYPERFRAMES_NO_TELEMETRY=1 \
    DO_NOT_TRACK=1

WORKDIR /studio
COPY engine /studio/engine
COPY server.py /studio/server.py
# styles, fonts and assets are also bind-mounted by docker-compose so you can add your own
COPY styles /studio/styles
COPY fonts /studio/fonts
COPY assets /studio/assets

EXPOSE 9200
HEALTHCHECK --interval=30s --timeout=5s --retries=3 CMD curl -fsS http://localhost:9200/health || exit 1
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "9200"]

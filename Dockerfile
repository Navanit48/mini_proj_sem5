# AidFlow AI: single-origin Railway deployment. Use the repository root as the build context.
FROM node:24-bookworm-slim AS ui
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
# Only these two public values may enter the client bundle.
ARG SUPABASE_URL
ARG SUPABASE_ANON_KEY
RUN node -e 'const k = process.env.SUPABASE_ANON_KEY || ""; let ok = k.startsWith("sb_publishable_"); try { ok ||= JSON.parse(Buffer.from(k.split(".")[1], "base64url").toString()).role === "anon"; } catch {} if (!ok || !(process.env.SUPABASE_URL || "").startsWith("https://")) throw Error("Set SUPABASE_URL and the public SUPABASE_ANON_KEY in Railway before building.");'
RUN VITE_API_BASE_URL=/api/v1 VITE_SUPABASE_URL="$SUPABASE_URL" VITE_SUPABASE_ANON_KEY="$SUPABASE_ANON_KEY" npm run build

# Only public, static CSS and JS. Never compress authenticated responses.
RUN node -e "const fs=require('node:fs'),z=require('node:zlib'); for(const f of fs.globSync('dist/assets/**/*.{css,js}')) fs.writeFileSync(f+'.br', z.brotliCompressSync(fs.readFileSync(f),{params:{[z.constants.BROTLI_PARAM_QUALITY]:6}}))"

FROM python:3.12-slim-bookworm
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/home/aidflow OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
WORKDIR /srv
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 libglib2.0-0 libgomp1 libsm6 libxext6 libxrender1 poppler-utils ca-certificates \
    && rm -rf /var/lib/apt/lists/* && useradd -m -u 10001 aidflow
COPY backend/requirements.txt ./requirements.txt
RUN python -m pip install --no-cache-dir -r requirements.txt && python -m pip check
COPY backend/app/ ./app/
COPY aidflow_server.py ./aidflow_server.py
COPY --from=ui /ui/dist/ ./web/
# Build-time package installers can create root-owned cache directories.
RUN install -d -o aidflow -g aidflow -m 0700 "$HOME/.cache" "$HOME/.cache/paddle"
USER aidflow
RUN python -c 'import cv2, paddle, paddleocr, pypdfium2'
CMD ["sh", "-c", "exec python -m uvicorn aidflow_server:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log"]

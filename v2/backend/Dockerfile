FROM node:22-alpine AS ui-builder
WORKDIR /ui
COPY v2/frontend/package*.json ./
RUN npm ci
COPY v2/frontend ./
RUN npm run build

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/workspace/v2/backend:/workspace/app \
    PORT=7860

RUN useradd -m -u 1000 user

WORKDIR /workspace

COPY v2/backend/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt

# Reuse domain modules + knowledge/maps assets + seed unified DB
COPY app /workspace/app
COPY v2/backend /workspace/v2/backend
COPY v2/data/knowledge /workspace/v2/data/knowledge
COPY v2/data/maps /workspace/v2/data/maps
COPY v2/data/lu4_v2.db /workspace/v2/data/lu4_v2.db
COPY --from=ui-builder /ui/dist /workspace/v2/frontend/dist

RUN chown -R user:user /workspace/v2/data

USER user
WORKDIR /workspace/v2/backend
EXPOSE 7860

CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-7860} --proxy-headers"]

FROM node:20-slim AS web
WORKDIR /w
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ .
RUN npm run build

FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend backend
COPY etl.py .
COPY data data
RUN python etl.py data/data.xlsx
COPY --from=web /w/dist frontend/dist
CMD uvicorn backend.main:app --host 0.0.0.0 --port ${PORT:-8000}

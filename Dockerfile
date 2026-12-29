# For hosts that run a container: Render, Fly.io, Google Cloud Run, Railway, a VPS.
FROM python:3.12-slim
WORKDIR /app
# lightgbm needs the OpenMP runtime
RUN apt-get update && apt-get install -y --no-install-recommends libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt requirements-docker.txt ./
RUN pip install --no-cache-dir -r requirements-docker.txt
COPY . .
ENV PORT=8080
EXPOSE 8080
# One worker with threads: the model and caches live in memory, so workers must share them.
CMD gunicorn app:app --bind 0.0.0.0:${PORT} --workers 1 --threads 4 --timeout 120

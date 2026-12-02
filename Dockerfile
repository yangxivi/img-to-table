FROM python:3.11-slim

WORKDIR /app

COPY backend/requirements.txt ./backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt \
    && apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

COPY backend ./backend
COPY web ./web
COPY serve.py ./serve.py

ENV PORT=8000
EXPOSE 8000

CMD ["python", "serve.py"]

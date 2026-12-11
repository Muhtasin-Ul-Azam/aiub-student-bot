FROM python:3.12-slim

# Install FFmpeg and libopus for Discord voice chat (Edge TTS + DAVE E2EE)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libopus0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1
ENV VERIFY_PORTAL_HOST=0.0.0.0
EXPOSE 8088

CMD ["python", "run.py"]

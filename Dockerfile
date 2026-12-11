FROM python:3.12-slim

# Install FFmpeg, libopus (voice), and DejaVu fonts (Weekly Routine PNG image)
RUN apt-get update && apt-get install -y --no-install-recommends \
    ffmpeg \
    libopus0 \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

ENV PYTHONUNBUFFERED=1
ENV VERIFY_PORTAL_HOST=0.0.0.0
EXPOSE 8088

CMD ["python", "run.py"]

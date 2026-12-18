FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DR_API_ONLY=1 \
    CORS_ALLOW_ORIGINS=* \
    DR_COOKIE_SECURE=1 \
    PORT=8000

WORKDIR /app

RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu \
        torch \
        torchvision && \
    pip install --no-cache-dir \
        "numpy>=1.24.0" \
        "pillow>=10.0.0" \
        "matplotlib>=3.7.0" \
        "scipy>=1.10.0" \
        "timm>=0.9.0"

COPY python_web/ ./python_web/
COPY assets/ ./assets/
COPY models/ ./models/
COPY app/ ./app/
COPY src/ ./src/
RUN mkdir -p /app/reports /app/camp_logs

EXPOSE 8000

CMD ["sh", "-c", "python -u python_web/server.py --host 0.0.0.0 --port ${PORT:-8000} --api-only --no-browser"]

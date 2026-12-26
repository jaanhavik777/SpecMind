FROM python:3.11-slim

WORKDIR /app

# Install system deps needed by faiss / sentence-transformers wheels
RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN useradd -m -u 1000 user \
    && mkdir -p /data /models \
    && chown -R user:user /app /data /models

COPY --chown=user:user *.py ./
COPY --chown=user:user web/ ./web/

USER user

ENV HOME=/home/user \
    HF_HOME=/models \
    PATH=/home/user/.local/bin:$PATH

EXPOSE 8000

CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers"]

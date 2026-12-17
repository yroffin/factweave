# code-ingest: cuts code archives into fragments with tree-sitter (ADR 0013). Stateless:
# no volume, nothing kept between requests. Dependencies come from requirements.txt,
# generated from uv.lock: no uv in the image.
FROM python:3.14-slim

RUN useradd --create-home app
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1
USER app

EXPOSE 5002
CMD ["uvicorn", "code_ingest.app:app", "--host", "0.0.0.0", "--port", "5002"]

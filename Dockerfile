# core: FastAPI + NiceGUI (ADR 0001). Dependencies come from requirements.txt, generated
# from uv.lock: no uv in the image.
FROM python:3.14-slim

# Run as the host user so files written to the projects/ bind mount stay editable.
ARG UID=1000
ARG GID=1000
RUN groupadd --gid "${GID}" app && useradd --uid "${UID}" --gid "${GID}" --create-home app

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ src/
COPY profiles/ profiles/
ENV PYTHONPATH=/app/src \
    PYTHONUNBUFFERED=1 \
    PROJECTS_DIR=/data/projects \
    PROFILES_DIR=/app/profiles

RUN mkdir -p /data/projects && chown app:app /data/projects
USER app

EXPOSE 9000
CMD ["uvicorn", "factweave.main:build_app", "--factory", "--host", "0.0.0.0", "--port", "9000"]

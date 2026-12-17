FROM python:3.11-slim

# libgl/glib are needed since opencv's compiled extensions expect them even
# in the "headless" build.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgl1 \
    libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirement.txt .
RUN pip install --no-cache-dir -r requirement.txt

COPY . .

# The database and registered face data must live on folders you mount from the
# host (see README), otherwise they disappear with the container.
RUN mkdir -p /app/data /app/faces

ENV FLASK_DEBUG=false
# Lets the app notice (and warn about / fix) a database path that would live
# inside the container instead of under /app/data.
ENV AROVA_IN_DOCKER=1
# Refuse to decode absurdly large images (see services/imaging.py).
ENV OPENCV_IO_MAX_IMAGE_PIXELS=16000000
# Without this, print() output is block-buffered and doesn't show up in
# `docker run` / `docker logs` until much later (or never on a crash).
ENV PYTHONUNBUFFERED=1

EXPOSE 5000

CMD ["gunicorn", "--worker-class", "eventlet", "-w", "1", "-b", "0.0.0.0:5000", "--access-logfile", "-", "--error-logfile", "-", "--log-level", "info", "app:app"]

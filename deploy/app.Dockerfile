# syntax=docker/dockerfile:1
# The Python side of ProofLayer Cloud: ONE build stage, TWO images.
#
#   docker build -f deploy/app.Dockerfile --target service -t prooflayer-service:local .
#   docker build -f deploy/app.Dockerfile --target worker  -t prooflayer-worker:local  .
#
# Why one file: the service and the worker are the same Python package started with a
# different command. Building the packages once and copying them into both images keeps the
# two from drifting apart. The worker adds what only it needs: the embedding model and two
# system libraries the OCR package loads.

# ---------------------------------------------------------------- build (thrown away)
FROM python:3.13-slim AS build
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# A virtual environment in one folder, so the final image can copy that folder and nothing
# else (no compiler, no pip cache, no source tree).
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH
WORKDIR /src
COPY pyproject.toml README.md ./
# The list of packages comes from pyproject.toml, the same file the tests install from, so
# there is no second list to forget. Three packages of the core list are left out: they
# draw PatentFlow's own pages (Streamlit) and nothing in the service or the worker imports
# them. Leaving them out is most of the difference in image size.
RUN python - <<'EOF' > /tmp/requirements.txt
import tomllib

project = tomllib.load(open("pyproject.toml", "rb"))["project"]
not_needed = ("pandas", "plotly", "streamlit")
wanted = [d for d in project["dependencies"] if not d.startswith(not_needed)]
wanted += project["optional-dependencies"]["prooflayer"]
wanted += project["optional-dependencies"]["cloud"]
print("\n".join(wanted))
EOF
RUN pip install -r /tmp/requirements.txt
COPY src ./src
# --no-deps: the packages are in already; this adds our own code only.
RUN pip install --no-deps . \
    # What exactly was installed, kept inside the image so it can be read later:
    # docker run --rm prooflayer-service:local cat /opt/venv/installed.txt
    && pip freeze > /opt/venv/installed.txt

# ---------------------------------------------------------------- service
FROM python:3.13-slim AS service
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/home/app \
    PROOFLAYER_CLOUD_HOST=0.0.0.0 \
    PROOFLAYER_CLOUD_PORT=8641 \
    PROOFLAYER_CLOUD_DATA_DIR=/data
# A user with a fixed NUMBER. A number (not a name) lets Docker and Kubernetes check "this
# is not root" without reading the image's /etc/passwd. /data is where uploads are written;
# it is made here, owned by that user, so a new volume mounted there starts with the same owner.
RUN useradd --uid 10001 --user-group --create-home --home-dir /home/app app \
    && mkdir /data && chown 10001:10001 /data
COPY --from=build /opt/venv /opt/venv
COPY --chmod=0755 deploy/init.sh /usr/local/bin/prooflayer-init
USER 10001:10001
WORKDIR /home/app
EXPOSE 8641
# Asks the server's own /health route, from inside the container. It shows the process
# answers HTTP; /health itself says whether the database answers.
HEALTHCHECK --interval=10s --timeout=4s --start-period=20s --retries=6 \
  CMD ["python", "-c", "import sys, urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8641/health', timeout=3).status == 200 else 1)"]
# `python -m prooflayer_cloud serve` (not a bare `uvicorn ...`): it is the command that sets
# up JSON logs and tracing and refuses forwarded headers from strangers.
CMD ["python", "-m", "prooflayer_cloud", "serve"]

# ---------------------------------------------------------------- worker
FROM service AS worker
USER root
# The OCR package loads OpenCV, and OpenCV loads these two system libraries when imported.
# Without them a scanned page (one with no text layer) would fail in the worker.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
# The embedding model. The engine never downloads a model by itself: it reads the Hugging
# Face cache folder. So the two files are fetched HERE, at build time, at one named
# revision, and Docker refuses the build when a file's SHA-256 is not the one written below
# (the hashes of the files the tests were run with on the development machine).
ARG MODEL_REVISION=5c38ec7c405ec4b44b94cc5a9bb96e735b38267a
ARG MODEL_DIR=/home/app/.cache/huggingface/hub/models--BAAI--bge-small-en-v1.5/snapshots/${MODEL_REVISION}
ADD --chown=10001:10001 \
    --checksum=sha256:828e1496d7fabb79cfa4dcd84fa38625c0d3d21da474a00f08db0f559940cf35 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/${MODEL_REVISION}/onnx/model.onnx \
    ${MODEL_DIR}/onnx/model.onnx
ADD --chown=10001:10001 \
    --checksum=sha256:d241a60d5e8f04cc1b2b3e9ef7a4921b27bf526d9f6050ab90f9267a1f9e5c66 \
    https://huggingface.co/BAAI/bge-small-en-v1.5/resolve/${MODEL_REVISION}/tokenizer.json \
    ${MODEL_DIR}/tokenizer.json
# ADD made the folders above as root; hand them to the user the worker runs as.
# (No --chmod on the ADD lines: it would be put on the FOLDERS too, and a folder without
# the "enter" bit cannot be read even by its owner. docs/cloud/DEBUGGING-NOTES.md note 29.)
RUN chown -R 10001:10001 /home/app/.cache
USER 10001:10001
# Proof at build time, as the user the worker runs as: the engine can load the model. If it
# cannot, the build stops here. Without this line a worker that cannot read its model still
# starts and still answers: it quietly searches by keyword only.
RUN python -c "from prooflayer.retrieve.embedder import OnnxEmbedder; OnnxEmbedder(); print('the embedding model loads')"
# The worker serves no HTTP, so its check is: can this container still reach the database
# the queue lives in? It does NOT show that the loop is taking jobs; a worker that died is
# restarted by Docker (restart policy), and a job it held is put back by the sweeper.
HEALTHCHECK --interval=15s --timeout=6s --start-period=30s --retries=4 \
  CMD ["python", "-c", "import os, sqlalchemy as sa; e = sa.create_engine(os.environ['PROOFLAYER_CLOUD_DATABASE_URL']); c = e.connect(); c.execute(sa.text('select 1')); c.close()"]
CMD ["python", "-m", "prooflayer_cloud", "worker"]

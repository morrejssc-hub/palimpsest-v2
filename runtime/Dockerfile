FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    git \
    openssh-client \
    bash \
    curl \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

WORKDIR /opt/runtime
COPY . /opt/runtime
RUN uv pip install --system .

WORKDIR /workspace
ENTRYPOINT ["python", "-m", "palimpsest_runtime", "run"]

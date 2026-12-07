# Multi-stage Dockerfile for Aegis Production Services (v0.2.0)
# Stage 1: Build the Rust extensions and Python wheel
FROM python:3.11-slim-bookworm AS builder

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    curl \
    pkg-config \
    libssl-dev \
    ca-certificates \
 && curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y --default-toolchain stable \
 && rm -rf /var/lib/apt/lists/*

ENV PATH="/root/.cargo/bin:${PATH}"

WORKDIR /build
COPY pyproject.toml Cargo.toml Cargo.lock README.md LICENSE ./
COPY crates/ ./crates/
COPY python/ ./python/

RUN pip install --no-cache-dir maturin \
 && maturin build --release --out dist

# Stage 2: Minimal runtime image
FROM python:3.11-slim-bookworm AS runtime

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install compiled Aegis wheel and required dependencies
COPY --from=builder /build/dist/*.whl /tmp/
RUN pip install --no-cache-dir /tmp/*.whl prometheus_client \
 && rm -rf /tmp/*.whl

# Create non-root user and state directories
RUN groupadd --system aegis \
 && useradd --system --gid aegis --no-create-home --shell /usr/sbin/nologin aegis \
 && mkdir -p /var/lib/aegis/state /etc/aegis \
 && chown -R aegis:aegis /var/lib/aegis /etc/aegis /app

# Expose ports:
# 8181 - Iceberg REST Catalog Proxy Gateway
# 9102 - Aegis Prometheus Metrics Exporter
EXPOSE 8181 9102

USER aegis

ENTRYPOINT ["aegis"]
CMD ["--help"]

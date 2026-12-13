FROM rust:1-slim AS builder
WORKDIR /build
COPY Cargo.toml ./
RUN mkdir -p src && echo "fn main() {}" > src/main.rs && cargo build --release --jobs 1 && rm -rf src
COPY src ./src
RUN touch src/main.rs && cargo build --release --jobs 1

FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/* \
    && groupadd --system --gid 10001 appgroup && useradd --system --uid 10001 --gid appgroup appuser
WORKDIR /app
COPY --from=builder /build/target/release/finanzas_bot /app/finanzas_bot
COPY templates ./templates
RUN mkdir -p /app/data && chown -R appuser:appgroup /app
USER appuser
EXPOSE 8001
CMD ["/app/finanzas_bot"]

FROM golang:1.23-alpine AS builder
WORKDIR /build
COPY go.mod ./
COPY cmd ./cmd
COPY internal ./internal
RUN go mod tidy && CGO_ENABLED=0 GOOS=linux go build -ldflags="-s -w" -o /build/finanzas-bot ./cmd/server

FROM alpine:3.21
RUN apk add --no-cache ca-certificates curl tzdata \
    && addgroup -S -g 10001 appgroup && adduser -S -u 10001 -G appgroup appuser
WORKDIR /app
COPY --from=builder /build/finanzas-bot /app/finanzas-bot
COPY templates ./templates
RUN mkdir -p /app/data && chown -R appuser:appgroup /app
USER appuser
EXPOSE 8001
CMD ["/app/finanzas-bot"]

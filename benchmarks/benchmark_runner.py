"""Benchmark controlado (Escenarios A y B) para comparar v1-go, v2-rust y v3-python."""

import argparse
import asyncio
import json
import statistics
import time
from pathlib import Path
from typing import Any, Dict, List

import httpx
import websockets


def _percentile(sorted_vals: List[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int(round((pct / 100.0) * (len(sorted_vals) - 1)))))
    return sorted_vals[idx]


async def _measure_http_load(
    client: httpx.AsyncClient,
    method: str,
    path: str,
    total_requests: int,
    concurrency: int,
    payload_fn=None,
) -> Dict[str, float]:
    sem = asyncio.Semaphore(concurrency)
    latencies_ms: List[float] = []
    errors = 0

    async def one_req(i: int) -> None:
        nonlocal errors
        async with sem:
            t0 = time.perf_counter()
            try:
                if method == "GET":
                    resp = await client.get(path)
                else:
                    resp = await client.post(path, json=payload_fn(i))
                if resp.status_code >= 400:
                    errors += 1
            except Exception:
                errors += 1
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)

    # Warmup
    for i in range(min(10, total_requests)):
        if method == "GET":
            await client.get(path)
        else:
            await client.post(path, json=payload_fn(100000 + i))

    t_start = time.perf_counter()
    await asyncio.gather(*(one_req(i) for i in range(total_requests)))
    elapsed = max(1e-6, time.perf_counter() - t_start)

    latencies_ms.sort()
    return {
        "requests": total_requests,
        "concurrency": concurrency,
        "errors": errors,
        "rps": round(total_requests / elapsed, 2),
        "p50_ms": round(_percentile(latencies_ms, 50), 2),
        "p95_ms": round(_percentile(latencies_ms, 95), 2),
        "p99_ms": round(_percentile(latencies_ms, 99), 2),
        "mean_ms": round(statistics.mean(latencies_ms), 2),
    }


async def _measure_ws_broadcast(base_url: str, clients_count: int = 30) -> Dict[str, float]:
    ws_url = base_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
    connections = [await websockets.connect(ws_url) for _ in range(clients_count)]
    try:
        async with httpx.AsyncClient(base_url=base_url, timeout=15.0, trust_env=False) as client:
            t0 = time.perf_counter()
            resp = await client.post(
                "/transacciones",
                json={
                    "monto": 19.5,
                    "tipo": "egreso",
                    "categoria": "Comida",
                    "descripcion": "WS fanout bench",
                    "fecha": "2026-12-12",
                },
            )
            assert resp.status_code == 201
            await asyncio.gather(*(asyncio.wait_for(ws.recv(), timeout=10.0) for ws in connections))
            fanout_ms = (time.perf_counter() - t0) * 1000.0
    finally:
        await asyncio.gather(*(ws.close() for ws in connections), return_exceptions=True)
    return {"ws_clients": clients_count, "broadcast_all_ms": round(fanout_ms, 2)}


async def benchmark_target(base_url: str) -> Dict[str, Any]:
    limits = httpx.Limits(max_connections=100, max_keepalive_connections=50)
    async with httpx.AsyncClient(base_url=base_url, timeout=30.0, limits=limits, trust_env=False) as client:
        resumen = await _measure_http_load(client, "GET", "/resumen", total_requests=300, concurrency=30)
        list_500 = await _measure_http_load(client, "GET", "/transacciones?limit=500", total_requests=150, concurrency=20)
        write_tx = await _measure_http_load(
            client,
            "POST",
            "/transacciones",
            total_requests=120,
            concurrency=12,
            payload_fn=lambda i: {
                "monto": 15.0 + (i % 20),
                "tipo": "egreso",
                "categoria": "Comida",
                "descripcion": f"Bench write {i}",
                "fecha": "2026-12-12",
            },
        )
        export_xlsx = await _measure_http_load(
            client, "GET", "/transacciones/exportar?formato=xlsx", total_requests=20, concurrency=4
        )
    ws_fanout = await _measure_ws_broadcast(base_url, clients_count=30)
    return {
        "get_resumen": resumen,
        "get_transacciones_500": list_500,
        "post_transacciones": write_tx,
        "export_xlsx": export_xlsx,
        "ws_broadcast_30": ws_fanout,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()
    report = asyncio.run(benchmark_target(args.url.rstrip("/")))
    text = json.dumps(report, indent=2)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")

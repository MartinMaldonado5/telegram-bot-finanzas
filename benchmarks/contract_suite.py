"""Suite de verificación de paridad 1:1 agnóstica al lenguaje (Go, Rust y Python)."""

import argparse
import asyncio
import hashlib
import io
import json
import sys
from pathlib import Path
from typing import Dict

import httpx
from openpyxl import load_workbook
import websockets


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


async def run_contract_checks(base_url: str, expected_html_hash: str) -> Dict[str, bool]:
    ws_url = base_url.replace("http://", "ws://").replace("https://", "wss://") + "/ws"
    results: Dict[str, bool] = {}

    async with httpx.AsyncClient(base_url=base_url, timeout=15.0, trust_env=False) as client:
        # 1. Health + Security headers
        r_health = await client.get("/health")
        assert r_health.status_code == 200, f"/health status={r_health.status_code}"
        assert r_health.json() == {"status": "ok"}
        assert r_health.headers.get("x-content-type-options") == "nosniff"
        assert r_health.headers.get("x-frame-options") == "DENY"
        assert "content-security-policy" in {k.lower() for k in r_health.headers.keys()}
        results["health_and_headers"] = True

        # 2. Exact UI HTML parity
        r_home = await client.get("/")
        assert r_home.status_code == 200
        actual_hash = hashlib.sha256(r_home.content).hexdigest()
        assert actual_hash == expected_html_hash, f"index.html hash mismatch: {actual_hash} != {expected_html_hash}"
        r_fav = await client.get("/favicon.ico")
        assert r_fav.status_code == 200
        results["ui_exact_parity"] = True

        # 3. Origin CSRF check
        r_origin = await client.post(
            "/transacciones",
            json={"monto": 10, "tipo": "egreso", "categoria": "Comida"},
            headers={"Origin": "https://evil.example"},
        )
        assert r_origin.status_code == 403, f"expected 403 for foreign origin, got {r_origin.status_code}"
        results["origin_csrf_guard"] = True

        # 4. Validation parity
        r_bad_date = await client.post(
            "/transacciones",
            json={"monto": 10, "tipo": "egreso", "categoria": "Comida", "fecha": "12-12-2026"},
        )
        assert r_bad_date.status_code == 422, f"bad date expected 422, got {r_bad_date.status_code}"
        r_bad_limit = await client.get("/transacciones?limit=501")
        assert r_bad_limit.status_code == 422, f"limit>500 expected 422, got {r_bad_limit.status_code}"
        results["validation_parity"] = True

        # 5. WebSocket realtime broadcast + Transactions CRUD + Trash archive/restore
        async with websockets.connect(ws_url) as ws:
            r_post = await client.post(
                "/transacciones",
                json={
                    "monto": 42.5,
                    "tipo": "egreso",
                    "categoria": "comida",
                    "descripcion": "=TEST_CSV_INJECTION",
                    "fecha": "2026-12-12",
                },
            )
            assert r_post.status_code == 201, r_post.text
            tx = r_post.json()
            assert tx["categoria"] == "Comida"
            tx_id = tx["id"]

            ws_msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=5.0))
            assert ws_msg["event"] == "transactions_updated"
            assert ws_msg["data"]["id"] == tx_id

            # Edit
            r_put = await client.put(
                f"/transacciones/{tx_id}",
                json={
                    "monto": 55.0,
                    "tipo": "egreso",
                    "categoria": "Hogar",
                    "descripcion": "=TEST_CSV_INJECTION_EDIT",
                    "fecha": "2026-12-12",
                },
            )
            assert r_put.status_code == 200
            assert r_put.json()["monto"] == 55.0
            _ = await asyncio.wait_for(ws.recv(), timeout=5.0)

            # Archive (soft delete) & restore
            r_del = await client.delete(f"/transacciones/{tx_id}")
            assert r_del.status_code == 200
            assert r_del.json()["resultado"] == "archived"

            r_trash = await client.get("/transacciones/eliminadas")
            assert r_trash.status_code == 200
            assert any(item["id"] == tx_id for item in r_trash.json())

            r_res = await client.post(f"/transacciones/eliminadas/{tx_id}/restaurar")
            assert r_res.status_code == 200
            assert r_res.json()["resultado"] == "restaurado"
        results["ws_crud_and_trash"] = True

        # 6. Summary + Search + CSV/XLSX Export
        r_sum = await client.get("/resumen")
        assert r_sum.status_code == 200
        summary = r_sum.json()
        assert {"total_ingresos", "total_egresos", "balance_neto", "categorias", "alerta"} <= set(summary.keys())

        r_search = await client.get("/transacciones/buscar?texto=TEST_CSV_INJECTION_EDIT")
        assert r_search.status_code == 200
        assert len(r_search.json()) == 1

        r_csv = await client.get("/transacciones/exportar?formato=csv")
        assert r_csv.status_code == 200
        csv_text = r_csv.content.decode("utf-8-sig")
        assert "'=TEST_CSV_INJECTION_EDIT" in csv_text

        r_xlsx = await client.get("/transacciones/exportar?formato=xlsx")
        assert r_xlsx.status_code == 200
        wb = load_workbook(io.BytesIO(r_xlsx.content))
        assert "Transacciones" in wb.sheetnames
        assert "Resumen" in wb.sheetnames
        results["summary_search_export"] = True

        # 7. Debts & Reminders
        r_debt = await client.post("/deudas", json={"persona": "Ana", "monto": 80, "tipo": "me_deben", "descripcion": "Cena"})
        assert r_debt.status_code == 201
        debt_id = r_debt.json()["id"]
        assert any(d["id"] == debt_id for d in (await client.get("/deudas")).json())
        assert (await client.delete(f"/deudas/{debt_id}")).status_code == 200

        r_rem = await client.post("/recordatorios", json={"titulo": "Internet", "fecha": "2026-12-30", "descripcion": "Fibra"})
        assert r_rem.status_code == 201
        rem_id = r_rem.json()["id"]
        assert any(r["id"] == rem_id for r in (await client.get("/recordatorios")).json())
        assert (await client.delete(f"/recordatorios/{rem_id}")).status_code == 200
        results["debts_and_reminders"] = True

        # 8. Subscriptions + Idempotent payment
        r_sub = await client.post(
            "/suscripciones",
            json={
                "service_name": "Spotify Parity",
                "plan_name": "Duo",
                "amount": 25.0,
                "currency": "PEN",
                "billing_interval": 1,
                "billing_unit": "month",
                "next_due": "2026-01-31",
                "start_date": "2026-01-01",
                "category": "Entretenimiento",
                "reminder_days_before": 3,
                "notes": "parity test",
            },
        )
        assert r_sub.status_code == 201, r_sub.text
        sub = r_sub.json()
        sub_id = sub["id"]

        r_pay1 = await client.post(f"/suscripciones/{sub_id}/pagar", json={"cycle_due_date": "2026-01-31", "paid_date": "2026-01-31"})
        assert r_pay1.status_code == 200
        pay1 = r_pay1.json()
        assert pay1["status"] == "paid"
        assert pay1["subscription"]["next_due"] == "2026-02-28"

        r_pay2 = await client.post(f"/suscripciones/{sub_id}/pagar", json={"cycle_due_date": "2026-01-31", "paid_date": "2026-01-31"})
        assert r_pay2.status_code == 200
        assert r_pay2.json()["status"] == "already_paid"

        r_hist = await client.get(f"/suscripciones/{sub_id}/pagos")
        assert r_hist.status_code == 200
        assert len(r_hist.json()) == 1

        r_sub_sum = await client.get("/suscripciones/resumen")
        assert r_sub_sum.status_code == 200
        assert r_sub_sum.json()["active_count"] >= 1
        results["subscriptions_parity"] = True

    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True)
    parser.add_argument("--html", type=Path, required=True)
    args = parser.parse_args()
    res = asyncio.run(run_contract_checks(args.url.rstrip("/"), _sha256(args.html)))
    print(json.dumps(res, indent=2))
    assert all(res.values())

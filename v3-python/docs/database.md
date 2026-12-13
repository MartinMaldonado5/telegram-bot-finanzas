# Modelo de datos SQLite

La aplicación usa una base SQLite local (`data/finanzas.db`) con modo WAL y claves foráneas habilitadas. El esquema se inicializa de forma idempotente al arrancar.

## Tablas principales

- `transactions`: movimientos activos en PEN, con importe y moneda originales cuando hubo conversión. `deleted_at` marca los archivados y los excluye de consultas y balances.
- `deleted_transactions`: copia recuperable de cada movimiento archivado, con fecha y motivo; no se agrega a resúmenes ni exportaciones.
- `debts`, `reminders`: deudas y recordatorios existentes.
- `chat_history`, `user_profile`, `app_settings`: memoria acotada, preferencias y configuración local.
- `pending_actions`: vistas previas de acciones de Telegram que requieren confirmación.
- `subscriptions`: servicio, plan, importe, moneda (PEN/USD/EUR), frecuencia, próxima fecha, ancla mensual, categoría, días de aviso, estado y notas.
- `subscription_payments`: un pago por ciclo, con fecha real pagada, importe original, conversión a PEN y referencia al egreso.
- `subscription_notifications`: registro de avisos enviados por suscripción, ciclo y etapa (`upcoming` o `due`).

## Integridad de pagos

`subscription_payments` tiene una restricción única sobre `(subscription_id, cycle_due_date)` y sobre `transaction_id`. El registro de pago, la transacción asociada y el avance de `next_due` se confirman dentro de una sola transacción SQLite. Si el mismo callback llega otra vez, se devuelve el pago ya existente sin crear otro egreso.

La recurrencia mensual conserva el día de ancla y los cobros que caen al final de un mes continúan al final de los meses siguientes (por ejemplo, 31 de enero → último día de febrero → 31 de marzo). Cancelar no elimina datos históricos.

## Papelera de transacciones

Eliminar un movimiento es un **archivo lógico**, no un `DELETE` físico. La transacción conserva su ID en `transactions` para mantener relaciones como `subscription_payments`, se copia a `deleted_transactions` y recibe `deleted_at`. Todas las consultas de movimientos activos filtran `deleted_at IS NULL`; restaurar limpia esa marca y retira la copia de la papelera dentro de una transacción SQLite.

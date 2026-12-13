# Guía de uso

## Telegram

Puedes enviar texto, nota de voz, imagen o PDF. Las fotos y PDFs recibidos por Telegram se analizan con GPT-6 Luna Vision; el PDF se procesa completo, incluidas páginas escaneadas. Las operaciones de transacción se muestran como vista previa antes de guardarse.

### Suscripciones

Ejemplos:

- “Agrega Netflix por 39.90 soles al mes, próximo cobro el 12 de enero”.
- “¿Qué suscripciones tengo?”
- “¿Cuánto representan al mes mis suscripciones?”
- “Pausa Spotify” o “Cancela iCloud”.
- “Ya pagué Netflix”.

Al crear una suscripción, el bot pide los datos que falten y muestra una vista previa con botones para confirmar o cancelar. Acepta PEN, USD y EUR; las frecuencias son semanal, mensual, trimestral y anual. Recibirás un aviso 3 días antes (configurable) y otro en la fecha de cobro.

Cuando pulses **Ya pagué** en el aviso, se crea un egreso con el importe guardado y categoría asociada, se registra el ciclo como pagado y se calcula la siguiente fecha. Si pulsas el botón repetidamente, el mismo ciclo no crea egresos adicionales. No hay cargos automáticos.

## Panel web

La sección **Suscripciones** permite agregarlas, editarlas, filtrarlas por estado, pausarlas, reanudarlas o cancelarlas. También muestra el equivalente mensual y la proyección anual por moneda, los próximos cobros y el historial de pagos. El botón **Ya pagué** registra el pago y su egreso; al cambiar el precio, edita primero la suscripción.

En **Movimientos**, el icono de papelera archiva el movimiento en vez de borrarlo físicamente. El movimiento sale de balances, gráficos, búsquedas y exportaciones, y queda en **Papelera** para que puedas restaurarlo; al restaurarlo, vuelve a contar en los resúmenes.

Las operaciones del panel requieren una sesión cuando se configuran las variables de autenticación web. El panel se actualiza en tiempo real con WebSockets.

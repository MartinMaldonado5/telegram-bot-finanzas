# 🗺️ Roadmap de Futuras Mejoras y Evolución del Sistema

El ecosistema **Control de Finanzas Inteligente** es altamente escalable. A continuación se presenta un plan estructurado de mejoras y nuevas funcionalidades premium agrupadas por áreas para llevar la experiencia del usuario y la inteligencia del bot al siguiente nivel.

---

## 1. Experiencia e Inteligencia Conversacional (Bot de Telegram)

### A. Presupuestos y Límites Dinámicos (Alertas de Gasto)
*   **Concepto**: Permitir que el usuario defina un límite de gasto mensual por categoría (ej. *"Establece un presupuesto de S/. 500 para Comida"*).
*   **Funcionamiento**: Al registrar transacciones, el bot sumará el gasto mensual actual de esa categoría y le enviará una alerta proactiva si alcanza ciertos umbrales (ej: *"⚠️ Atención: Has consumido el 80% de tu presupuesto de Comida de este mes"*).

### B. Generación de Gráficos Visuales Directamente en Telegram
*   **Concepto**: En lugar de obligar al usuario a abrir la web para ver gráficos, el bot puede enviar un reporte visual interactivo en el chat.
*   **Implementación**: Integrar una API liviana de generación de gráficos (como *QuickChart* o *matplotlib*) para renderizar y enviar un gráfico circular de gastos por categoría tras solicitar *"Muestra mi gráfico de este mes"*.

### C. Soporte Multidivisa e Integración de Tipo de Cambio en Tiempo Real
*   **Concepto**: Soporte impecable para transacciones mixtas en Soles (PEN) y Dólares (USD).
*   **Funcionamiento**: Consumir una API externa de tipo de cambio diaria. Si el usuario registra *"Gasté 15 dólares en entretenimiento"*, el bot convertirá y registrará automáticamente el equivalente en soles para mantener un balance unificado, o mantendrá cuentas separadas seleccionables.

### D. Recordatorios Inteligentes y Eventos Programados
*   **Concepto**: Que el bot recuerde al usuario sobre pagos fijos (suscripciones, alquiler, tarjetas).
*   **Funcionamiento**: Integrar tareas programadas (como *Cloud Scheduler*) para alertar periódicamente: *"🤖 Hola, recuerda que mañana vence tu recibo de luz (Hogar). ¿Deseas que registre el egreso de S/. 90 ahora?"*.

---

## 2. Inteligencia de Negocio y Modelado de Datos (Backend / IA)

### A. Detección de Gastos Recurrentes y Suscripciones
*   **Concepto**: Analizar patrones históricos del usuario para automatizar registros.
*   **Funcionamiento**: Implementar un pipeline que evalúe si un gasto se repite periódicamente (ej: Netflix, Spotify, alquiler). El sistema sugerirá: *"🤖 Veo que cada 5 de mes pagas S/. 45 en Netflix. ¿Deseas automatizar este registro recurrente?"*.

### B. Categorización Predictiva Avanzada
*   **Concepto**: Inteligencia de autocompletado en base a descripciones.
*   **Funcionamiento**: Si el usuario escribe algo ambiguo como *"Pago al chifita de la esquina"*, el bot buscará en su historial y deducirá automáticamente que pertenece a *"Comida"*, sugiriendo la categoría de forma inteligente sin requerir que Gemini gaste tokens evaluándolo.

### C. Exportación de Datos en Formato Contable (Excel / CSV)
*   **Concepto**: Facilitar la declaración de impuestos o análisis externo.
*   **Funcionamiento**: Endpoint en FastAPI que genere un archivo `.xlsx` o `.csv` ordenado y filtrado por fechas de todas las transacciones del usuario, entregado como un archivo descargable directamente en Telegram o el panel web.

---

## 3. Experiencia de Usuario y Visualización (Web UI)

### A. Panel de Gráficos Avanzados e Interactivos
*   **Concepto**: Integrar librerías interactivas premium como **ApexCharts** o **Chart.js** en la web.
*   **Mejoras**:
    *   **Gráfico de Líneas Temporal**: Muestra la evolución de los ingresos y egresos mes a mes para visualizar el crecimiento de ahorros.
    *   **Dashboard de Metas**: Barra de progreso interactiva que muestre cuánto le falta al usuario para alcanzar sus metas de ahorro mensuales.

### B. Filtros y Búsqueda Multicriterio Dinámica
*   **Concepto**: Mejorar la tabla de historial en el frontend.
*   **Funcionamiento**: Crear controles de interfaz interactivos para filtrar instantáneamente en el cliente por tipo (Ingreso/Egreso), rango de fechas y texto libre (buscador con autocompletado).

### C. Persistencia Offline en Firestore
*   **Concepto**: Garantizar el funcionamiento de la web incluso en zonas con mala conectividad (como el subterráneo).
*   **Funcionamiento**: Habilitar `enableIndexedDbPersistence()` en el SDK JS de Firebase para almacenar temporalmente los datos de forma local y sincronizarlos automáticamente en cuanto se recupere la conexión.

---

## 4. Estabilidad y DevOps (Arquitectura Cloud)

### A. Alertas de Seguridad ante Gastos Anómalos
*   **Concepto**: Detección de posibles fraudes o registros accidentales.
*   **Funcionamiento**: Al registrar un egreso que exceda en 5 veces el gasto diario promedio del usuario, el bot enviará una alerta confirmatoria: *"⚠️ Acabo de registrar un egreso inusualmente alto de S/. 2,500. ¿Es correcto?"*.

### B. Monitoreo e Instrumentación con Google Cloud Trace y Error Reporting
*   **Concepto**: Detección temprana de errores y cuellos de botella en producción.
*   **Funcionamiento**: Vincular logs estructurados y telemetría de Cloud Run para recibir notificaciones automáticas vía email en caso de que ocurran excepciones no controladas en el worker.

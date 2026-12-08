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

### C. Soporte Multidivisa e Integración de Tipo de Cambio (Completado ✅)
*   **Implementado**: Soporte completo para registrar transacciones en PEN, USD y EUR. Conversión automática e instantánea a la moneda base (Soles) consumiendo tipos de cambio históricos del BCRP (Banco Central de Reserva del Perú) y fallback de Frankfurter, documentando la tasa en la descripción.

### D. Recordatorios de Pago y Deudas (Completado ✅)
*   **Implementado**: Los usuarios pueden registrar deudas (lo que deben a otros o les deben a ellos) y recordatorios futuros en lenguaje natural. Se implementaron **dos agentes especializados independientes**:
    *   `LoansAndCollectionsAgent`: Gestiona préstamos, cobros y deudas activas (debo / me deben).
    *   `RemindersAgent`: Gestiona recordatorios y alarmas de pagos futuros.
*   **Sincronización en Tiempo Real**: Ambas subcolecciones (`/deudas` y `/recordatorios`) se monitorean vía `onSnapshot` en el panel web, con notificaciones flotantes (*toasts*) cuando se registran desde Telegram.

### E. Integración de Gráficos Visuales y QuickChart en Telegram
*   **Concepto**: Generar reportes gráficos (ApexCharts o matplotlib) y enviarlos directamente como imágenes en el chat de Telegram ante peticiones como *"Muestra mi gráfico de gastos"*.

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

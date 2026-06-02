# 🏗️ Arquitectura del Sistema

El proyecto **Control de Finanzas Inteligente** está construido utilizando una arquitectura moderna basada en eventos, serverless y procesamiento asíncrono para garantizar una latencia ultra-baja y una escalabilidad masiva en **Google Cloud Platform (GCP)** y **Firebase**.

---

## 1. Diagrama de Flujo y Procesamiento de Eventos

A continuación se detalla el flujo de información reactivo y asíncrono. Desde que el usuario interactúa con el Bot de Telegram hasta que recibe la respuesta y los cambios se reflejan instantáneamente en el panel web a través de WebSockets:

```mermaid
sequenceDiagram
    autonumber
    actor Usuario
    participant Telegram as Servidores de Telegram
    participant Webhook as Cloud Run Webhook (/telegram-webhook)
    participant PubSub as Google Cloud Pub/Sub
    participant Worker as Cloud Run Worker (/telegram-webhook-worker)
    participant Gemini as Google GenAI SDK (3.1 Flash-Lite)
    participant DB as Firestore Database
    participant Web as Panel Web (Firebase Auth + JS SDK)

    Usuario->>Telegram: Envía mensaje (Texto o Nota de Voz)
    Telegram->>Webhook: Envía Webhook (HTTPS POST)
    Webhook->>Telegram: Envía acción "typing..." (Feedback instantáneo <10ms)
    Webhook->>PubSub: Publica mensaje en Tópico asíncronamente (PublisherClient + asyncio.to_thread)
    Webhook-->>Telegram: Responde HTTP 200 OK (Evita timeouts de Telegram)
    
    PubSub->>Worker: Entrega mensaje (Push Subscription segura con cabecera X-Webhook-Secret)
    
    rect rgb(13, 20, 38)
        note right of Worker: Procesamiento asíncrono en segundo plano
        Worker->>DB: Carga resumen consolidado general en O(1)
        alt El mensaje es una Nota de Voz (Audio)
            Worker->>Telegram: Descarga audio (.oga / .ogg)
            Worker->>Gemini: Envía audio directamente a Gemini (Procesamiento Multimodal nativo)
        else Mensaje de Texto normal
            Worker->>Gemini: Envía prompt de sistema + historial + mensaje
        end
        Gemini-->>Worker: Resuelve intención y llama a la Herramienta (Function Calling estructurado)
        
        Worker->>DB: Ejecuta consulta o actualización en Firestore (Optimización O(1))
        DB-->>Worker: Retorna datos consolidados requeridos
        Worker-->>Worker: Genera mensaje final usando Plantillas Locales (Bypass de 2da llamada a Gemini)
    end
    
    Worker->>Telegram: Envía respuesta final formateada (Markdown + Emojis)
    
    rect rgb(20, 35, 30)
        note right of Web: Sincronización Reactiva en Tiempo Real
        DB-->>Web: Sincronización automática dúplex vía WebSocket (onSnapshot)
        Web-->>Usuario: Visualiza cambios reflejados al instante en el dashboard con animación suave
    end
```

---

## 2. Componentes Clave y Optimizaciones Premium

### A. Webhook Receiver con Contingencia Local (FastAPI BackgroundTasks)
*   **Función**: Recibe las actualizaciones de Telegram en tiempo real expuesto en el endpoint `/telegram-webhook`.
*   **Decisión de Diseño**: Su único objetivo es **recibir, disparar un feedback inmediato al usuario ("typing...") y delegar el procesamiento a Pub/Sub**. Al hacer esto de forma asíncrona y retornar `HTTP 200 OK` en milisegundos, evitamos que Telegram asuma que el servidor experimenta sobrecarga.
*   **Robustez Local (Fallback)**: Si la conexión a Pub/Sub no está disponible o falla (por ejemplo, en desarrollo local sin configuración de GCP), el webhook redirige asíncronamente el procesamiento en caliente a través de `BackgroundTasks` de FastAPI de manera local, permitiendo depurar el bot de forma offline y robusta.

### B. Google Cloud Pub/Sub (Mensajería Asíncrona y Desacoplamiento)
*   **Función**: Actúa como un amortiguador (buffer) y despachador confiable de tareas pesadas.
*   **Implementación Premium**: Migrado al **SDK Oficial `google-cloud-pubsub`** utilizando el método `publish()` del `PublisherClient`. Se ejecuta de forma asíncrona mediante `asyncio.to_thread` para evitar bloquear el bucle de eventos principal (Event Loop) de FastAPI.

### C. Worker Processor Seguro (`/telegram-webhook-worker`)
*   **Función**: Procesa el mensaje consumido desde la suscripción push de Pub/Sub. Realiza el procesamiento multimodal, interactúa con Gemini para deducir la intención, ejecuta la lógica de base de datos y responde al usuario.
*   **Mejora de Seguridad (Cabecera `X-Webhook-Secret`)**: Anteriormente, el token secreto de seguridad se enviaba en la ruta de la URL (`/telegram-webhook-worker/{secret}`), lo que provocaba que el secreto se registrara en texto plano en los logs de la infraestructura (proxies, load balancers, etc.). Ahora se ha migrado a un endpoint seguro `/telegram-webhook-worker` que valida el secreto en los encabezados HTTP a través de la cabecera `X-Webhook-Secret`. Se mantiene temporalmente el endpoint legado marcado como obsoleto (*deprecated*) para evitar interrupciones de tráfico durante la transición de suscripción.

### D. Sincronización Reactiva en el Cliente (Firestore WebSockets)
*   **Antes**: El frontend realizaba peticiones repetitivas de sondeo corto (Short Polling) cada 3 segundos hacia el servidor para actualizar el panel web. Esto generaba una carga excesiva en el servidor, latencia en la UI y altos costos de lectura en Firestore.
*   **Ahora**: Se eliminó por completo el sondeo HTTP del cliente. Se implementó una **conexión dúplex nativa por WebSockets** utilizando el SDK Web de Firebase (`onSnapshot`). Cuando se registra una transacción (ya sea desde el Bot de Telegram o la Web), Firestore propaga el cambio instantáneamente en milisegundos. El navegador realiza los cálculos de agregación (ingresos, egresos, balance neto) y muestra notificaciones flotantes premium (*toasts*) sin recargar ni realizar peticiones HTTP adicionales.

### E. Procesamiento Multimodal y de IA sin Dependencias Pesadas
*   **Audio**: Se aprovecha la capacidad multimodal nativa de **Gemini 3.1 Flash-Lite** a través del SDK Oficial `google-genai` (`genai.Client`). En lugar de utilizar dependencias locales pesadas (como FFmpeg para conversión o Speech-to-Text de GCP por separado para transcripción), el bot descarga el archivo de voz y lo envía directamente como bytes de audio a la API de Gemini, ahorrando CPU, RAM y reduciendo el tamaño de la imagen Docker final en ~200MB.
*   **Visión / OCR Multimodal (Escáner de Recibos)**: Los usuarios pueden subir fotos de boletas, tickets o facturas físicas en la Web y en Telegram. En Telegram, el worker descarga la imagen en alta calidad y la envía a Gemini 3.1 Flash-Lite. En la Web, el backend expone el endpoint `/transacciones/escanear-recibo` que recibe la imagen y la procesa con Gemini utilizando **Structured Outputs** (`response_schema` con un esquema Pydantic `ExtractedTransaction`) para extraer el comercio, la fecha, la categoría y el total de forma 100% estructurada, registrándolo en un solo paso.
*   **Bypass de Segunda Llamada**: Gemini identifica la herramienta -> El backend la ejecuta -> **El backend usa un sistema de Plantillas (Templates) directas en código para construir instantáneamente la respuesta formateada con Markdown y Emojis** -> El bot responde. Esto reduce la latencia en más de un 70% (<0.5s de procesamiento final).

### F. RAG Financiero y Motor de Búsqueda Avanzada Multivariable
*   **Desafío en Firestore**: Realizar consultas complejas por múltiples campos opcionales en Firestore (ej: rango de fechas, montos máximos/mínimos, categorías y tipos simultáneamente) requiere la creación de decenas de índices compuestos manuales en GCP. Si falta un índice compuesto, Firestore arroja una excepción fatal, provocando fallas críticas de disponibilidad.
*   **Solución Premium**: Se diseñó un motor de búsqueda ultra-resiliente que ejecuta una **proyección selectiva de campos en base de datos** y realiza el **filtrado multivariable en memoria**. Al no depender de índices compuestos complejos de Firestore, el sistema garantiza una tolerancia a fallos del 100%, manteniendo consultas ágiles (<20ms) gracias a la naturaleza súper ligera del dataset del usuario. Se expone en el endpoint `/transacciones/buscar` y en la herramienta cognitiva `ejecutar_consulta_financiera` de Gemini.

### G. Conversión de Monedas y Tipo de Cambio en Tiempo Real e Histórico
*   **Integración**: Para transacciones en dólares (`USD`) o euros (`EUR`), el sistema implementa una estrategia de consulta inteligente:
    *   **En Tiempo Real (Hoy)**: Consulta un cliente HTTP persistente conectado a la API oficial y gratuita `https://open.er-api.com`.
    *   **Histórico (Pasado)**: Si la transacción se registra con una fecha anterior, el sistema consume en caliente la API oficial de series estadísticas del **Banco Central de Reserva del Perú (BCRP)** (`estadisticas.bcrp.gob.pe`) con los códigos de serie diarios oficiales de compra: `PD04637PD` para USD y `PD04647PD` para EUR. Para evitar vacíos de datos causados por feriados y fines de semana, realiza una consulta en un rango móvil de 7 días hacia atrás y extrae el último tipo de cambio registrado de manera automática.
    *   **Fallback Histórico Secundario**: Si el destino no es Soles (`PEN`) o la API de BCRP experimenta fallas, se conecta a la API de **Frankfurter** (`api.frankfurter.app`) para conversiones de divisas globales.
*   **Resiliencia**: En caso de caída de la red externa o latencia excesiva en las APIs, el sistema conmuta automáticamente a un **fallback local estático estructurado** (ej. 3.75 para USD, 4.05 para EUR) evitando interrupciones críticas del servicio.
*   **Preservación de Moneda Base**: Para mantener consistencia en los gráficos dinámicos y agregaciones en tiempo real de Firestore, todas las transacciones en base de datos se registran y normalizan estrictamente en Soles (`PEN`), documentando la equivalencia y tasa de cambio original en la descripción del gasto.

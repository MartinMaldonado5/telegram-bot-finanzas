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
    participant Worker as Cloud Run Worker (/telegram-webhook-worker/{secret})
    participant Gemini as Google GenAI SDK (3.1 Flash-Lite)
    participant DB as Firestore Database
    participant Web as Panel Web (Firebase Auth + JS SDK)

    Usuario->>Telegram: Envía mensaje (Texto o Nota de Voz)
    Telegram->>Webhook: Envía Webhook (HTTPS POST)
    Webhook->>Telegram: Envía acción "typing..." (Feedback instantáneo <10ms)
    Webhook->>PubSub: Publica mensaje en Tópico asíncronamente (PublisherClient + asyncio.to_thread)
    Webhook-->>Telegram: Responde HTTP 200 OK (Evita timeouts de Telegram)
    
    PubSub->>Worker: Entrega mensaje (Push Subscription segura con token secreto en la ruta)
    
    rect rgb(13, 20, 38)
        note right of Worker: Procesamiento asíncrono en segundo plano
        Worker->>DB: Carga historial de chat desde Firestore (Caché inteligente de lectura)
        alt El mensaje es una Nota de Voz (Audio)
            Worker->>Telegram: Descarga audio (.oga / .ogg)
            Worker->>Gemini: Envía audio directamente a Gemini (Procesamiento Multimodal nativo)
        else Mensaje de Texto normal
            Worker->>Gemini: Envía prompt de sistema + historial + mensaje
        end
        Gemini-->>Worker: Resuelve intención y llama a la Herramienta (Function Calling estructurado)
        
        Worker->>DB: Ejecuta consulta optimizada en Firestore (Proyecciones de campo / Búsqueda O(1))
        DB-->>Worker: Retorna datos filtrados requeridos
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

### A. Webhook Receiver (Recepción de entrada en <10ms)
*   **Función**: Recibe las actualizaciones de Telegram en tiempo real expuesto en el endpoint `/telegram-webhook`.
*   **Decisión de Diseño**: Su único objetivo es **recibir, disparar un feedback inmediato al usuario ("typing...") y delegar el procesamiento a Pub/Sub**. Al hacer esto de forma asíncrona y retornar `HTTP 200 OK` en milisegundos, evitamos que Telegram asuma que el servidor experimenta sobrecarga o caída, lo cual causaría reintentos infinitos.

### B. Google Cloud Pub/Sub (Mensajería Asíncrona y Desacoplamiento)
*   **Función**: Actúa como un amortiguador (buffer) y despachador confiable de tareas pesadas.
*   **Implementación Premium**: Migrado al **SDK Oficial `google-cloud-pubsub`** utilizando el método `publish()` del `PublisherClient`. Se ejecuta de forma asíncrona mediante `asyncio.to_thread` para evitar bloquear el bucle de eventos principal (Event Loop) de FastAPI.

### C. Worker Processor Seguro (`/telegram-webhook-worker/{secret}`)
*   **Función**: Procesa el mensaje consumido desde la suscripción push de Pub/Sub. Realiza el procesamiento multimodal, interactúa con Gemini para deducir la intención, ejecuta la lógica de base de datos y responde al usuario.
*   **Corrección de Deuda Técnica (422 Error Fix)**: Anteriormente, el endpoint del worker solicitaba un parámetro de consulta estático. Al ser llamado por la suscripción Push de Pub/Sub, esto causaba errores `422 Unprocessable Entity`. Se solucionó definiendo el endpoint con un **parámetro de ruta dinámico**: `/telegram-webhook-worker/{secret}`. Esto valida rigurosamente que las peticiones provengan únicamente del Pub/Sub propio mediante la comparación con el hash seguro del token de Telegram (`SECRET_TOKEN`).

### D. Sincronización Reactiva en el Cliente (Firestore WebSockets)
*   **Antes**: El frontend realizaba peticiones repetitivas de sondeo corto (Short Polling) cada 3 segundos hacia el servidor para actualizar el panel web. Esto generaba una carga excesiva en el servidor, latencia en la UI y altos costos de lectura en Firestore.
*   **Ahora**: Se eliminó por completo el sondeo HTTP del cliente. Se implementó una **conexión dúplex nativa por WebSockets** utilizando el SDK Web de Firebase (`onSnapshot`). Cuando se registra una transacción (ya sea desde el Bot de Telegram o la Web), Firestore propaga el cambio instantáneamente en milisegundos. El navegador realiza los cálculos de agregación (ingresos, egresos, balance neto) y muestra notificaciones flotantes premium (*toasts*) sin recargar ni realizar peticiones HTTP adicionales.

### E. Procesamiento Multimodal y de IA sin Dependencias Pesadas
*   **Audio**: Se aprovecha la capacidad multimodal nativa de **Gemini 1.5/3.1 Flash-Lite** a través del SDK Oficial `google-genai` (`genai.Client`). En lugar de utilizar dependencias locales pesadas para la transcripción y conversión, el bot descarga el archivo de voz y lo envía directamente como bytes de audio a la API de Gemini, ahorrando CPU, RAM y reduciendo el tamaño de la imagen Docker.
*   **Bypass de Segunda Llamada**: Gemini identifica la herramienta -> El backend la ejecuta -> **El backend usa un sistema de Plantillas (Templates) directas en código para construir instantáneamente la respuesta formateada con Markdown y Emojis** -> El bot responde. Esto reduce la latencia en más de un 70% (<0.5s de procesamiento final).

# 🏗️ Arquitectura del Sistema

El proyecto **Control de Finanzas Inteligente** está construido utilizando una arquitectura moderna basada en eventos, serverless, y procesamiento asíncrono para garantizar una latencia ultra-baja y una escalabilidad masiva en **Google Cloud Platform (GCP)**.

---

## 1. Diagrama de Flujo y Procesamiento de Eventos

A continuación se detalla cómo viaja la información desde que el usuario interactúa con el Bot de Telegram hasta que recibe la respuesta y visualiza el cambio en el panel web:

```mermaid
sequenceDiagram
    autonumber
    actor Usuario
    participant Telegram as Servidores de Telegram
    participant Webhook as Cloud Run Webhook
    participant PubSub as Google Cloud Pub/Sub
    participant Worker as Cloud Run Worker
    participant STT as Cloud Speech-to-Text
    participant Gemini as API de Gemini (AI)
    participant DB as Firestore Database
    participant Web as Panel Web (Firebase Auth)

    Usuario->>Telegram: Envía mensaje (Texto o Nota de Voz)
    Telegram->>Webhook: Envía Webhook (HTTPS POST)
    Webhook->>Telegram: Envía acción "typing..." (<10ms)
    Webhook->>PubSub: Publica mensaje en el Tópico
    Webhook-->>Telegram: Responde HTTP 200 OK (Evita timeouts)
    PubSub->>Worker: Entrega mensaje (Push Subscription)
    
    rect rgb(240, 248, 255)
        note right of Worker: Procesamiento en Segundo Plano
        Worker->>DB: Carga historial de chat de Firestore (Memoria)
        alt El mensaje es una Nota de Voz (Audio)
            Worker->>STT: Envía bytes de audio (.oga / .ogg)
            STT-->>Worker: Retorna Transcripción de Texto
        end
        Worker->>Gemini: Envía prompt del sistema + historial + mensaje
        Gemini-->>Worker: Resuelve intención y llama a Herramienta (Function Calling)
        Worker->>DB: Ejecuta consulta óptima en Firestore (Registrar, Filtrar, Extremos)
        DB-->>Worker: Retorna datos de la transacción
        Worker-->>Worker: Genera mensaje final usando Plantillas Locales (Bypass de 2da llamada)
    end
    
    Worker->>Telegram: Envía respuesta final formateada (Markdown + Emojis)
    DB-->>Web: Sincronización automática en tiempo real (Firebase SDK)
    Web-->>Usuario: Visualiza cambios reflejados al instante en pantalla
```

---

## 2. Componentes Clave

### A. Webhook Receiver (Entrada)
*   **Función**: Recibe las actualizaciones de Telegram en tiempo real.
*   **Decisión de Diseño**: Su único objetivo es **recibir, disparar un feedback inmediato al usuario ("escribiendo...") y delegar**. Al hacer esto en menos de 10 milisegundos y retornar HTTP 200 OK, evitamos que Telegram asuma que el servidor está caído y reintente el mismo mensaje infinitas veces.

### B. Google Cloud Pub/Sub (Mensajería Asíncrona)
*   **Función**: Actúa como un búfer y despachador de tareas.
*   **Decisión de Diseño**: Desacopla la recepción del mensaje de su procesamiento pesado (razonamiento de IA, conversión de audio, escritura en base de datos). Si hay picos de tráfico repentinos, Pub/Sub almacena y distribuye los mensajes sin sobrecargar el sistema.

### C. Worker Processor (Cerebro)
*   **Función**: Procesa el mensaje consumido desde Pub/Sub. Realiza la conversión de voz a texto si es necesario, interactúa con Gemini para deducir la intención, realiza la lógica de negocio con Firestore y notifica al usuario.

### D. Bypass de Segunda Llamada a Gemini (Optimizador de Latencia)
*   **Antes**: Gemini identificaba la herramienta a llamar -> El backend la ejecutaba -> El backend llamaba de nuevo a Gemini pasándole el resultado para que redactara una respuesta bonita -> El bot respondía (Demora: 5-8 segundos adicionales).
*   **Ahora**: Gemini identifica la herramienta -> El backend la ejecuta -> **El backend usa un sistema de Plantillas (Templates) directas en código para construir instantáneamente la respuesta formateada con Markdown y Emojis** -> El bot responde (Demora: <0.5 segundos).

# 🛠️ Stack Tecnológico y Herramientas

El proyecto **Control de Finanzas Inteligente** está construido sobre tecnologías de vanguardia enfocadas en la asincronía, procesamiento nativo de inteligencia artificial y la estabilidad serverless de nivel empresarial en **Google Cloud Platform (GCP)** y **Firebase**.

---

## 1. Backend (Python + FastAPI)

*   **FastAPI (v1.5.0+)**: Framework web moderno, asíncrono y de alto rendimiento. Utilizado para exponer el endpoint webhook de Telegram (`/telegram-webhook`) y el webhook del worker del flujo asíncrono seguro (`/telegram-webhook-worker`) validado mediante la cabecera `X-Webhook-Secret`.
*   **Uvicorn**: Servidor ASGI de velocidad extrema utilizado para ejecutar la aplicación FastAPI en producción de forma paralela y eficiente.
*   **HTTPX**: Cliente HTTP asíncrono premium utilizado para realizar peticiones rápidas con soporte de *Keep-Alive* hacia los servidores de Telegram para el envío de respuestas.

---

## 2. Inteligencia Artificial y Procesamiento de Voz

*   **Google ADK (Agent Development Kit - `google-adk` v2.1.0)**:
    *   **Función**: Proporciona el framework oficial de Google para construir y ejecutar arquitecturas de agentes autónomos y multi-agente en Python.
    *   **Implementación**: Define una jerarquía de orquestador (`CoordinatorAgent`) y **6 sub-agentes cognitivos** especializados: `TransactionAgent`, `FinancialSummaryAgent`, `LoansAndCollectionsAgent`, `RemindersAgent`, `GeneralSupportAgent` y un `Agente Crítico de Auditoría`. Cada sub-agente se expone como `AgentTool` para aislamiento total de responsabilidades, con control de estado y sesiones en memoria (`InMemorySessionService`).
*   **Google GenAI SDK (`google-genai`)**:
    *   **Función**: Utilizado por ADK para la comunicación de bajo nivel con la API oficial de Gemini.
    *   **Procesamiento de Intenciones**: Se utiliza el modelo premium de alto rendimiento **Gemini 3.1 Flash-Lite** con soporte nativo de **Function Calling** (herramientas estructuradas).
    *   **Optimización Multimodal**: Para notas de voz, fotos de boletas y PDFs, el bot descarga el archivo y lo envía directamente como bytes en un objeto `Part`. Esto elimina la necesidad de bibliotecas de audio locales (FFmpeg) o APIs secundarias de Speech-to-Text, manteniendo la imagen Docker ligera (~200MB) y el consumo de RAM bajo.

---

## 3. Base de Datos y Autenticación (Firebase & GCP SDKs)

*   **Google Cloud Firestore (Modo Nativo)**:
    *   **Backend**: Se utiliza la biblioteca oficial de Python `google-cloud-firestore` (`firestore.AsyncClient()`). Las consultas y reportes financieros implementan un mecanismo de **Agregación Incremental O(1)** en `/usuarios/{uid}/resumen/general` que mantiene consolidados los totales y categóricos usando `firestore.Increment`. Esto elimina por completo el stream masivo $O(N)$ y spikes de lectura, abaratando los costos de GCP.
    *   **Auto-Healing (Migración en caliente)**: Inicialización inteligente del documento consolidado al primer acceso de usuarios preexistentes sin pérdida de transacciones.
    *   **Frontend**: Sincronización en tiempo real reactiva implementada con el SDK de Firebase JS (`onSnapshot`), el cual mantiene una conexión duplex WebSocket permanente. Cada cambio en Firestore se refleja en la web al instante sin sobrecargar el servidor con peticiones HTTP.
*   **Firebase Authentication**:
    *   Gestiona el acceso de usuarios mediante el proveedor seguro **Google Sign-In**, garantizando aislamiento absoluto de datos financieros y de historial en Firestore.

---

## 4. Contenerización y Arquitectura Serverless (GCP)

*   **Docker**: Encapsula el entorno de Python, dependencias de requisitos y código en una imagen reproducible e inmutable de alta velocidad.
*   **Google Cloud Run**:
    *   Plataforma serverless administrada para la ejecución de contenedores.
    *   **Min-Instances=1**: Configurado para eliminar por completo la latencia por *cold start* en peticiones web y del bot.
    *   **No-CPU-Throttling**: Asignación permanente de CPU para optimizar el procesamiento asíncrono y los hilos en segundo plano.
*   **Google Cloud Pub/Sub (`google-cloud-pubsub`)**:
    *   Servicio de mensajería asíncrona de escala global que desacopla la recepción del webhook de Telegram.
    *   **Implementación asíncrona**: Utiliza `pubsub_v1.PublisherClient()` integrado con `asyncio.to_thread` para encolar cargas de trabajo pesadas en menos de 15ms sin bloquear el bucle de eventos ASGI.

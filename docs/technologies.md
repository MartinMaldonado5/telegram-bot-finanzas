# 🛠️ Stack Tecnológico y Herramientas

El proyecto **Control de Finanzas Inteligente** está construido sobre tecnologías líderes del mercado enfocadas en el desarrollo rápido, el procesamiento nativo de inteligencia artificial y la estabilidad serverless de nivel empresarial.

---

## 1. Backend (Python + FastAPI)

*   **FastAPI**: Framework web moderno, asíncrono y de alto rendimiento. Utilizado para exponer los endpoints webhook de Telegram y webhook workers del flujo asíncrono.
*   **HTTPX**: Cliente HTTP asíncrono premium. Utilizado para realizar llamadas eficientes y rápidas con soporte de *Keep-Alive* hacia las APIs de Telegram y Google Gemini.
*   **Uvicorn**: Servidor ASGI de velocidad ultrarrápida utilizado para correr la aplicación FastAPI en producción dentro de contenedores Docker.

---

## 2. Inteligencia Artificial y Servicios de Voz

*   **Google Gemini AI API (Gemini 1.5 / 3.1 Flash-Lite)**:
    *   **Procesamiento de Intenciones**: Se utiliza el modelo premium Flash con capacidades de **Function Calling** nativo (herramientas).
    *   **Función**: Gemini analiza el texto libre o la nota de voz transcrita, interpreta qué acción desea hacer el usuario (registrar, consultar saldo, filtrar extrema, etc.) y retorna los argumentos estructurados de la función a ejecutar de forma exacta.
*   **Google Cloud Speech-to-Text API**:
    *   **Función**: Convierte los archivos de voz de Telegram (formato de audio comprimido Opus/OGG en base64) a texto limpio en milisegundos con alta precisión y reconocimiento del acento local.

---

## 3. Base de Datos y Autenticación (Firebase & GCP)

*   **Google Cloud Firestore**:
    *   Base de datos documental NoSQL altamente escalable. Su tecnología nativa móvil permite sincronizar en tiempo real los registros de transacciones con la web mediante listeners WebSocket (`onSnapshot`).
*   **Firebase Authentication**:
    *   Gestiona el acceso de usuarios mediante el proveedor de identidad **Google Sign-In**, garantizando que cada usuario cuente con un aislamiento total y seguro de sus datos financieros en Firestore.

---

## 4. Contenerización y Nube (GCP Serverless)

*   **Docker**: Encapsula el entorno de Python, dependencias y código en un contenedor portátil reproducible.
*   **Google Cloud Run**:
    *   Plataforma de cómputo serverless completamente administrada que escala de manera automática.
    *   **Min-Instances=1**: Configurado para eliminar la latencia por *cold start* en peticiones de usuarios.
    *   **No-CPU-Throttling**: CPU permanentemente asignada para optimizar los tiempos de respuesta asíncronos y cargas paralelas de voz.
*   **Google Cloud Pub/Sub**:
    *   Servicio de mensajería asíncrona distribuidor de carga global. Desacopla la recepción del webhook y distribuye la carga pesada al worker de forma segura para evitar timeouts de Telegram.

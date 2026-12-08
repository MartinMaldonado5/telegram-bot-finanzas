# 📊 Control de Finanzas Inteligente (Telegram Bot + Web App)

Un sistema moderno, premium y ultra-rápido para la gestión de finanzas personales. Integra un **Bot de Telegram orquestado por una Arquitectura Multi-Agente de IA (Google ADK + Gemini 3.1 Flash-Lite)** con soporte multimodal (texto, voz, fotos y PDFs) y un **Panel Web Interactivo en Tiempo Real** conectado a Google Cloud Firestore vía WebSockets.

---

## 🚀 Arquitectura General y Flujo de Datos (Google ADK Multi-Agente)

El sistema está diseñado bajo principios de alto rendimiento, escalabilidad y procesamiento asíncrono en Google Cloud Platform (GCP), utilizando **Google Agent Development Kit (ADK)** para orquestar una jerarquía de agentes de IA especializados.

```
[Usuario] ────(Texto/Audio/Foto/PDF)───► [Telegram Bot]
                                              │
                                              ▼
[Cloud Run Webhook] ◄────(HTTPS)──── [Telegram Servers]
        │
        ├──► Envía inmediato "typing..." a Telegram (Feedback en <10ms)
        └──► Publica evento en [Google Cloud Pub/Sub]
                                              │
                                              ▼ (Push Subscription Segura)
                             [Cloud Run Worker] (Procesa en segundo plano)
                                              │
                                              ├──► Carga historial desde [Firestore]
                                              ├──► Inicializa ADK Runner con sesión en memoria
                                              │
                    ┌─────────────────────────┼─────────────────────────┐
                    │     CoordinatorAgent (Orquestador Principal)      │
                    │     Evalúa intención y delega al sub-agente      │
                    │                 especializado                     │
                    └────────────────────┬────────────────────────────-─┘
                                         │
              ┌──────────┬───────────┬───┴────┬──────────────┐
              ▼          ▼           ▼        ▼              ▼
     [Transaction] [Financial]  [Loans&]  [Reminders] [General
       Agent       Summary     Collections  Agent     Support
                    Agent       Agent                  Agent]
              │          │           │        │              │
              └──────────┴───────────┴────┬───┴──────────────┘
                                          ▼
                                   [Firestore DB]
                                          │
              ┌───────────────────────────┤
              ▼                           ▼
     [Agente Crítico]            [Panel Web Reactivo]
     (Auditoría de               (onSnapshot / WebSockets)
      Calidad)                    Actualización instantánea
              │
              ▼
     [Telegram Servers] ◄─── Respuesta final formateada (Markdown + Emojis)
```

---

## 🤖 Arquitectura Multi-Agente (6 Sub-Agentes + Auditor)

| Agente | Responsabilidad | Herramientas |
|--------|-----------------|-------------|
| **CoordinatorAgent** | Orquestador principal. Analiza la intención del usuario y delega al sub-agente especializado. | Todos los sub-agentes como `AgentTool` |
| **TransactionAgent** | Registrar ingresos y egresos. Procesar fotos de boletas, PDFs y notas de voz. | `registrar_transaccion` |
| **FinancialSummaryAgent** | Balance neto, historial, búsquedas avanzadas, desgloses y auditoría de datos. | `consultar_balance_actual`, `listar_movimientos_recientes`, `buscar_transaccion_extrema`, `buscar_transacciones_por_categoria`, `obtener_resumen_por_categorias`, `ejecutar_consulta_financiera`, `verificar_consistencia_datos`, `reparar_balances_desalineados` |
| **LoansAndCollectionsAgent** | Registrar y consultar préstamos, cobros y deudas activas (debo / me deben). | `registrar_deuda`, `listar_deudas` |
| **RemindersAgent** | Registrar y consultar recordatorios y alarmas de pagos futuros. | `registrar_recordatorio`, `listar_recordatorios` |
| **GeneralSupportAgent** | Tipo de cambio, cálculos de fechas relativas y soporte de la plataforma web. | `calcular_fecha_relativa`, `consultar_tipo_cambio` |
| **Agente Crítico** | Audita la respuesta final antes de entregarla. Si detecta omisiones, solicita corrección automática. | Gemini directo (JSON) |

---

## 🛠️ Mejoras y Optimizaciones Clave

### 1. ⚡ Respuestas en 3-5 Segundos (~90% de Reducción en Latencia)
*   **Procesamiento Asíncrono con Pub/Sub**: El webhook recibe el mensaje, envía `typing...` al usuario en <10ms, publica en Pub/Sub y responde `200 OK` de inmediato.
*   **Min-Instances=1**: Cloud Run mantiene un contenedor caliente eliminando cold starts.
*   **Fallback Local**: Si Pub/Sub no está disponible (desarrollo local), el webhook redirige el procesamiento vía `BackgroundTasks` de FastAPI.

### 2. 🧠 Procesamiento Multimodal Nativo
*   **Fotos de boletas/tickets**: Gemini 3.1 Flash-Lite analiza la imagen, extrae comercio, fecha, monto y categoría, y registra la transacción autónomamente.
*   **Notas de voz**: Transcripción nativa sin dependencias externas (FFmpeg eliminado).
*   **PDFs de comprobantes**: Lectura directa de documentos PDF con OCR inteligente.

### 3. 🔄 Sincronización en Tiempo Real (WebSockets)
*   **Transacciones, Deudas y Recordatorios**: El panel web se actualiza instantáneamente vía `onSnapshot` de Firestore cuando se registran movimientos desde Telegram.
*   **Notificaciones Flotantes (Toasts)**: Alertas premium en el dashboard cuando se detectan cambios desde Telegram.

### 4. 💰 Conversión de Monedas (Tiempo Real e Histórico)
*   **En Tiempo Real**: API de `open.er-api.com` para tasas del día.
*   **Histórico**: API oficial del Banco Central de Reserva del Perú (BCRP) con fallback a Frankfurter.
*   **Fallback Estático**: Tasas locales de respaldo ante caída de APIs externas.

### 5. 🛡️ Resiliencia y Seguridad
*   **Agregación Incremental O(1)**: Balance consolidado en `/resumen/general` con `firestore.Increment`.
*   **Cabecera `X-Webhook-Secret`**: Token SHA-256 en headers HTTP para proteger el worker.
*   **Fallback de Markdown**: Re-envío automático sin formato si Telegram rechaza el Markdown.
*   **Auto-Healing**: Migración en caliente del documento consolidado para usuarios preexistentes.

---

## 💻 Panel Web en Tiempo Real

La interfaz web ofrece una experiencia premium e interactiva:
*   **Sincronización Reactiva**: Gráficos y listas actualizados instantáneamente vía WebSockets (`onSnapshot`).
*   **Escáner de Recibos con IA**: Sube fotos de boletas con drag-and-drop para registro automático.
*   **Búsqueda Avanzada RAG**: Filtros multivariables por fecha, monto, categoría y tipo.
*   **Gestión de Deudas y Recordatorios**: Secciones dedicadas con actualización en tiempo real.
*   **Seguridad**: Autenticación integrada a través de **Firebase Auth (Google Login)**.
*   **Diseño Premium**: CSS moderno con gradientes, glassmorphism, micro-animaciones y responsive.

---

## ⚙️ Guía de Instalación y Despliegue

### Requisitos Previos
*   Python 3.10 o superior.
*   Una cuenta de **Google Cloud Platform (GCP)** con CLI de `gcloud` configurado.
*   Un proyecto de **Firebase** configurado con Firestore y Google Auth habilitados.
*   Un token de bot de Telegram provisto por **@BotFather**.

---

### Pasos para el Despliegue

#### 1. Clonar el repositorio e instalar dependencias
```bash
git clone https://github.com/MartinMaldo592/control-finanzas-inteligente.git
cd control-finanzas-inteligente
pip install -r requirements.txt
```

#### 2. Configurar Variables de Entorno
Crea un archivo `.env` en la raíz del proyecto:

```env
GEMINI_API_KEY=tu_clave_api_de_gemini
TELEGRAM_BOT_TOKEN=tu_token_de_bot_telegram
```

> [!IMPORTANT]
> Nunca comités ni subas el archivo `.env` a repositorios públicos. El archivo `.gitignore` ya está preconfigurado para evitar esto.

#### 3. Pruebas Locales con ADK Web
```bash
adk web
```
Abre `http://127.0.0.1:8000/dev-ui/` para interactuar con los agentes en la interfaz de desarrollo de ADK.

#### 4. Despliegue en Cloud Run
```bash
gcloud run deploy control-finanzas \
  --source . \
  --region us-east1 \
  --min-instances=1 \
  --no-cpu-throttling \
  --allow-unauthenticated
```

#### 5. Configurar el Webhook de Telegram
```bash
curl -X POST "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/setWebhook?url=https://<TU_URL_CLOUD_RUN>/telegram-webhook"
```

---

## 📚 Documentación Completa

| Documento | Descripción |
|-----------|-------------|
| [Arquitectura](docs/architecture.md) | Diagrama de flujo, componentes y optimizaciones premium |
| [Base de Datos](docs/database.md) | Modelo de datos, colecciones, índices y reglas de seguridad |
| [Tecnologías](docs/technologies.md) | Stack tecnológico completo (ADK, Gemini, Firestore, etc.) |
| [Guía de Uso](docs/usage.md) | Guía de interacción con el bot y el panel web |
| [Despliegue](docs/deployment.md) | Guía paso a paso para producción en GCP |
| [Roadmap](docs/roadmap.md) | Plan de mejoras futuras |

---

## 📄 Licencia

Este proyecto está distribuido bajo la licencia MIT. Siéntete libre de clonarlo, mejorarlo y distribuirlo.

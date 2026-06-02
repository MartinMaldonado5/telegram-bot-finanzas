# 📊 Control de Finanzas Inteligente (Telegram Bot + Web App)

Un sistema moderno, premium y ultra-rápido para la gestión de finanzas personales. Integra un **Bot de Telegram asistido por Inteligencia Artificial (Gemini 1.5/3.1)** con soporte para notas de voz y un **Panel Web Interactivo en Tiempo Real** conectado a Google Cloud Firestore.

---

## 🚀 Arquitectura General y Flujo de Datos

El sistema está diseñado bajo principios de alto rendimiento, escalabilidad y procesamiento asíncrono en Google Cloud Platform (GCP).

```
[Usuario] ────(Mensaje/Audio)───► [Telegram Bot]
                                      │
                                      ▼
[Cloud Run Webhook] ◄──(HTTPS)─── [Telegram Servers]
        │
        ├──► Envia inmediato "typing..." a Telegram (Feedback en <10ms)
        └──► Publica evento en [Google Cloud Pub/Sub]
                                      │
                                      ▼ (Push Subscription)
                         [Cloud Run Worker] (Procesa en segundo plano)
                                      │
                                      ├──► Carga historial desde [Firestore]
                                      ├──► (Si es audio) Convierte voz a texto con [Cloud Speech-to-Text]
                                      ├──► Razona intención/herramienta con [Gemini API] (Single-path)
                                      │
                                      ├──► [Firestore DB] (Ejecuta herramientas óptimas)
                                      │       ├── Registrar Transacción
                                      │       ├── Consultar Balance
                                      │       ├── Historial Reciente
                                      │       └── Consultas Inteligentes Especializadas
                                      │
                                      ├──► Formatea respuesta instantánea (Bypass de 2da llamada)
                                      ▼
                             [Telegram Servers] ◄─── (Envía respuesta formateada)
```

---

## 🛠️ Mejoras y Optimizaciones Clave Realizadas

### 1. ⚡ Respuestas en Segundos (~90% de Reducción en Latencia)
*   **Antes**: El bot tardaba entre 30 y 60 segundos por mensaje debido a la arquitectura síncrona, cold starts frecuentes de Cloud Run, y una doble llamada redundante a Gemini (una para entender la herramienta y otra para redactar la respuesta bonita).
*   **Ahora (3-5 segundos)**:
    *   **Procesamiento Asíncrono con Pub/Sub**: El webhook de Telegram recibe el mensaje, envía la acción `typing...` al usuario en menos de 10ms, publica el evento en Pub/Sub y responde con `200 OK` de inmediato. Esto evita timeouts y reintentos infinitos de Telegram.
    *   **Bypass de Segunda Llamada (Templates Instantáneos)**: Eliminamos la segunda llamada a Gemini. Una vez que la herramienta de Firestore se ejecuta, el backend formatea la respuesta en un template premium enriquecido con Markdown y emojis directamente, ahorrando de 3 a 5 segundos de latencia de red.
    *   **Min-Instances=1**: Configurado en Cloud Run para mantener el contenedor tibio y eliminar por completo la demora por *cold start*.

### 2. 🧠 Nuevas Herramientas Inteligentes (Filtros Finos en Firestore)
En lugar de traer todo el historial de movimientos y forzar a Gemini a procesarlo:
*   `buscar_transaccion_extrema`: Encuentra el mayor ingreso, el gasto más alto, o la transacción más pequeña aplicando filtros directamente a nivel de base de datos.
*   `buscar_transacciones_por_categoria`: Obtiene transacciones específicas asociadas a categorías fijas (ej. *Comida, Transporte, Sueldo, Hogar, Entretenimiento, Otros*).
*   `obtener_resumen_por_categorias`: Retorna un desglose ordenado y consolidado de los egresos y de los ingresos acumulados por cada categoría.

### 3. 🛡️ Resiliencia ante Errores de Formato en Telegram
*   Implementamos un sistema de **Fallback Automático** en la entrega de mensajes: si Gemini genera texto enriquecido con caracteres especiales que rompen las directrices de parseo de `MarkdownV2` de Telegram (causando un error 400 Bad Request), el sistema captura el error y reenvía el mensaje de inmediato sin formato para asegurar que el usuario **nunca** experimente silencio por parte del bot.

### 4. 🚀 Arquitectura Robusta, Firestore O(1) y Seguridad Avanzada
*   **Agregación Incremental O(1) en Firestore (Lectura Instantánea)**: Migramos el cálculo del balance general y los resúmenes categóricos desde consultas pesadas de streaming $O(N)$ a consultas optimizadas en $O(1)$. Los totales globales y los desgloses por categoría se actualizan de forma incremental en caliente utilizando `firestore.Increment` en el documento consolidado `/usuarios/{uid}/resumen/general`. Incluye inicialización en caliente (*auto-healing*) y migración transparente para bases de datos existentes.
*   **Seguridad del Webhook (Header `X-Webhook-Secret`)**: Fortalecimos el endpoint del worker de Telegram migrando el token de seguridad desde la ruta de la URL (que suele filtrarse en logs corporativos e infraestructura de proxies) a cabeceras HTTP a través de `X-Webhook-Secret`. Se mantiene compatibilidad transitoria con el endpoint legado para evitar interrupciones de despliegue.
*   **Robustez de Desarrollo Local (Fallback en Webhook)**: Si el encolado en Pub/Sub falla o no está disponible (caso común en desarrollo local), el webhook `/telegram-webhook` redirige el procesamiento asíncronamente en segundo plano local mediante `BackgroundTasks` de FastAPI. Esto permite pruebas rápidas sin dependencias obligatorias de GCP Pub/Sub.
*   **Limpieza de Contenedor y Dependencias Muertas**: Eliminamos empaquetamiento y dependencias innecesarias de FFmpeg del `Dockerfile` y librerías clientes de audio (`google-cloud-speech`) en `requirements.txt` y `main.py`, reduciendo en ~200MB el tamaño de la imagen Docker en Artifact Registry y minimizando la superficie de ataque del contenedor.

---

## 💻 Panel Web en Tiempo Real

La interfaz web ofrece una experiencia premium e interactiva:
*   **Visualización Dinámica**: Gráficos interactivos y listas actualizadas al instante conforme registras movimientos desde Telegram.
*   **Seguridad**: Autenticación integrada a través de **Firebase Auth (Google Login)**.
*   **Avanzado**: Estilizado con CSS vanilla moderno aplicando gradientes sofisticados, microanimaciones de carga, interactividad viva y diseño totalmente adaptativo a dispositivos móviles.

---

## ⚙️ Guía de Instalación y Despliegue

### Requisitos Previos
*   Python 3.10 o superior.
*   Una cuenta de **Google Cloud Platform (GCP)** con CLI de `gcloud` configurado.
*   Un proyecto de **Firebase** configurado con Firestore y Google Auth habilitados.
*   Un token de bot de Telegram provisto por **@BotFather**.

---

### Pasos para el Despliegue en GCP (Cloud Run)

#### 1. Clonar el repositorio e instalar dependencias locales
```bash
git clone <URL_DE_TU_REPOSITORIO>
cd proyectoGCP1
pip install -r requirements.txt
```

#### 2. Configurar las Variables de Entorno
Crea un archivo `.env` en la raíz del proyecto para desarrollo local o añade las siguientes variables en la sección de configuración de tu servicio en **Google Cloud Run**:

```env
GEMINI_API_KEY=tu_clave_api_de_gemini
TELEGRAM_BOT_TOKEN=tu_token_de_bot_telegram
# Las credenciales de Firebase se inyectan automáticamente en GCP si el servicio tiene el rol de Service Account adecuado
```

> [!IMPORTANT]
> Nunca comités ni subas el archivo `.env` o credenciales privadas a repositorios públicos de GitHub. El archivo `.gitignore` ya está preconfigurado para evitar esto.

#### 3. Despliegue en Cloud Run
Ejecuta el siguiente comando para compilar e implementar el backend a producción:

```bash
gcloud run deploy control-finanzas \
  --source . \
  --region us-east1 \
  --project tu-proyecto-gcp-id \
  --min-instances=1 \
  --no-cpu-throttling \
  --allow-unauthenticated
```

#### 4. Configurar el Webhook de Telegram
Una vez desplegado en Cloud Run, obtendrás una URL de servicio (ej. `https://control-finanzas-xxxxx.run.app`). Configura el webhook de tu bot apuntando a esa dirección usando `curl` o tu navegador:

```bash
curl -X POST "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/setWebhook?url=https://control-finanzas-xxxxx.run.app/telegram-webhook"
```

---

## 📄 Licencia

Este proyecto está distribuido bajo la licencia MIT. Siéntete libre de clonarlo, mejorarlo y distribuirlo.

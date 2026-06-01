# 🚀 Guía de Despliegue en Producción (GCP & Firebase)

Esta guía detalla el proceso completo para implementar el proyecto **Control de Finanzas Inteligente** en tu propia infraestructura de Google Cloud Platform y Firebase.

---

## 1. Configuración de Firebase y Frontend

### Paso 1: Crear Proyecto en Firebase
1. Ve a la consola de [Firebase](https://console.firebase.google.com/) y crea un nuevo proyecto.
2. Habilita **Cloud Firestore** en el modo de base de datos nativo.
3. Habilita la autenticación (**Authentication**) en la sección "Sign-in method" y activa el proveedor **Google** (Google Sign-In).

### Paso 2: Habilitar Firebase Hosting e implementar el Frontend
1. Instala las herramientas globales de Firebase en tu computadora:
   ```bash
   npm install -g firebase-tools
   ```
2. Inicia sesión en Firebase CLI:
   ```bash
   firebase login
   ```
3. Inicializa Firebase en la carpeta raíz del proyecto (`control-finanzas-inteligente`):
   ```bash
   firebase init hosting
   ```
   *   Elige tu proyecto existente de Firebase.
   *   Define la carpeta pública como `templates/` (donde reside el archivo `index.html`).
   *   Configura la aplicación como una Single Page Application (SPA).
4. Despliega la web:
   ```bash
   firebase deploy --only hosting
   ```
   *   Copia la URL pública proporcionada por Firebase Hosting (ej: `https://finanzaslima.online` o `https://proyecto1-xxxx.web.app`).

---

## 2. Configuración en Google Cloud Platform (GCP)

### Paso 1: Habilitar APIs Requeridas
Asegúrate de tener habilitadas las siguientes APIs de Google Cloud en tu proyecto usando la consola de GCP o ejecutando los comandos `gcloud` en tu terminal:

```bash
gcloud services enable run.googleapis.com \
                       pubsub.googleapis.com \
                       speech.googleapis.com \
                       firestore.googleapis.com \
                       cloudbuild.googleapis.com
```

### Paso 2: Crear el Tópico en Pub/Sub
Crea el tópico que recibirá asíncronamente los mensajes desde el webhook de entrada de Telegram:

```bash
gcloud pubsub topics create telegram-updates-topic
```

### Paso 3: Desplegar el Backend en Google Cloud Run
Ejecuta el despliegue serverless de la aplicación FastAPI. Cloud Run compilará automáticamente el código utilizando Cloud Build de acuerdo con el `Dockerfile` del proyecto:

```bash
gcloud run deploy control-finanzas \
  --source . \
  --region us-east1 \
  --min-instances=1 \
  --no-cpu-throttling \
  --allow-unauthenticated \
  --set-env-vars TELEGRAM_BOT_TOKEN="<TU_TELEGRAM_BOT_TOKEN>",GEMINI_API_KEY="<TU_GEMINI_API_KEY>"
```

*   **`--min-instances=1`**: Mantiene un contenedor caliente en todo momento para eliminar la latencia por *cold starts* en las interacciones de los usuarios.
*   **`--no-cpu-throttling`**: Mantiene la CPU activa continuamente para garantizar que los hilos asíncronos y llamadas en segundo plano no se congelen.
*   Copia la URL pública generada por Cloud Run (ej: `https://control-finanzas-xxxxx.run.app`).

> [!WARNING]
> **Compatibilidad con Windows (PowerShell / CMD):**
> Al desplegar o actualizar variables de entorno en Cloud Run desde la terminal de Windows, es **fundamental** rodear el argumento `--set-env-vars` o `--update-env-vars` con comillas dobles, por ejemplo:
> `"--set-env-vars GEMINI_API_KEY=...,TELEGRAM_BOT_TOKEN=..."`
> Si no se usan las comillas, PowerShell puede interpretar la coma como un separador de parámetros de comando y concatenar incorrectamente la clave de Telegram al valor de Gemini como un único string. Esto provocará que falte la variable `TELEGRAM_BOT_TOKEN` y generará un error `401 Unauthorized` en el worker.

### Paso 4: Crear la Suscripción Push Segura en Pub/Sub (Worker Fix)
Para proteger el endpoint del worker e impedir que terceros envíen peticiones maliciosas, el backend implementa una validación por **Ruta con Token Secreto**. 

1. **Obtener el token secreto**: El servidor FastAPI autogenera el token secreto calculando el hash SHA-256 del `TELEGRAM_BOT_TOKEN`. Puedes ver el hash generado en los logs de Cloud Run al arrancar el contenedor, o calcularlo localmente en Python:
   ```python
   import hashlib
   hashlib.sha256(b"<TU_TELEGRAM_BOT_TOKEN>").hexdigest()
   ```
   *(Ejemplo de Token Hash: `a1b2c3d4e5...`)*

2. **Crear la Suscripción Push**: Configura una suscripción Push en Pub/Sub para que dirija los mensajes hacia la ruta del worker, inyectando el token en el path:
   ```bash
   gcloud pubsub subscriptions create telegram-updates-worker-sub \
     --topic telegram-updates-topic \
     --push-endpoint="https://control-finanzas-xxxxx.run.app/telegram-webhook-worker/<TU_SECRET_TOKEN_HASH>" \
     --ack-deadline=60
   ```

---

## 3. Configurar el Webhook de Telegram

Una vez que el backend de Cloud Run está en vivo, debes indicarle a los servidores de Telegram que desvíen todos los mensajes entrantes hacia el endpoint principal de tu webhook público (`/telegram-webhook`):

```bash
curl -X POST "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/setWebhook?url=https://control-finanzas-xxxxx.run.app/telegram-webhook"
```

### Verificar el estado y configuración del Webhook:
```bash
curl "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/getWebhookInfo"
```

---

## 4. Resumen de Variables de Entorno Requeridas

Asegúrate de que tu servicio en Cloud Run tenga configuradas las siguientes variables de entorno en la consola de Google Cloud -> pestaña **Variables de Entorno**:

*   `TELEGRAM_BOT_TOKEN`: El token exclusivo proporcionado por `@BotFather`.
*   `GEMINI_API_KEY`: Tu clave de API de Gemini (obtenida gratis en Google AI Studio).
*   `GOOGLE_CLOUD_PROJECT`: El ID del proyecto de Google Cloud (inyectado automáticamente por el entorno de Cloud Run para conectar a Firestore y Pub/Sub).

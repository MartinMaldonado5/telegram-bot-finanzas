# 🚀 Guía de Despliegue en Producción (GCP & Firebase)

Esta guía detalla el proceso completo para implementar el proyecto **Control de Finanzas Inteligente** en tu propia infraestructura de Google Cloud Platform y Firebase.

---

## 1. Configuración de Firebase

### Paso 1: Crear Proyecto en Firebase
1. Ve a la consola de [Firebase](https://console.firebase.google.com/) y crea un nuevo proyecto.
2. Habilita **Cloud Firestore** en el modo de base de datos nativo.
3. Habilita la autenticación (**Authentication**) en la sección "Sign-in method" y activa el proveedor **Google** (Google Sign-In).

### Paso 2: Habilitar Firebase Hosting
1. Instala las herramientas de Firebase en tu computadora:
   ```bash
   npm install -g firebase-tools
   ```
2. Inicia sesión en Firebase CLI:
   ```bash
   firebase login
   ```
3. Inicializa Firebase en la carpeta del proyecto:
   ```bash
   firebase init hosting
   ```
   *   Elige tu proyecto existente de Firebase.
   *   Define la carpeta pública como `templates/` (o la carpeta donde resida tu `index.html`).
   *   Configura la aplicación como una Single Page Application (SPA).
4. Despliega la web:
   ```bash
   firebase deploy --only hosting
   ```

---

## 2. Configuración en Google Cloud Platform (GCP)

### Paso 1: Configurar APIs Requeridas
Asegúrate de tener habilitadas las siguientes APIs en tu proyecto de GCP desde la consola o usando el CLI de `gcloud`:

```bash
gcloud services enable run.googleapis.com \
                       pubsub.googleapis.com \
                       speech.googleapis.com \
                       firestore.googleapis.com \
                       cloudbuild.googleapis.com
```

### Paso 2: Crear el Tópico y Suscripción en Pub/Sub

1. **Crear el Tópico**:
   ```bash
   gcloud pubsub topics create telegram-updates
   ```

2. **Desplegar el servicio de Cloud Run (Paso Inicial)**:
   Antes de crear la suscripción, debes tener la URL de tu servicio de Cloud Run. Ejecuta el despliegue del código:
   ```bash
   gcloud run deploy control-finanzas \
     --source . \
     --region us-east1 \
     --min-instances=1 \
     --no-cpu-throttling \
     --allow-unauthenticated
   ```
   *   Copia la URL generada (ej: `https://control-finanzas-xxxxx.run.app`).

3. **Crear la Suscripción Push en Pub/Sub**:
   Configura una suscripción para que Pub/Sub empuje los mensajes automáticamente al worker del bot en Cloud Run incluyendo el token secreto en la ruta:
   ```bash
   gcloud pubsub subscriptions create telegram-updates-worker-sub \
     --topic telegram-updates \
     --push-endpoint="https://control-finanzas-xxxxx.run.app/telegram-webhook-worker/<SECRET_TOKEN>" \
     --ack-deadline=60
   ```

---

## 3. Configurar el Webhook de Telegram

Debes indicarle a los servidores de Telegram que desvíen todos los mensajes que reciba tu Bot hacia el endpoint receptor (`/telegram-webhook`) de tu Cloud Run:

```bash
curl -X POST "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/setWebhook?url=https://control-finanzas-xxxxx.run.app/telegram-webhook"
```

### Verificar Estado del Webhook:
```bash
curl "https://api.telegram.org/bot<TU_TELEGRAM_BOT_TOKEN>/getWebhookInfo"
```

---

## 4. Gestión de Variables de Entorno en Cloud Run

Para que el backend funcione, debes configurar las siguientes variables de entorno en la consola de Google Cloud Run -> pestaña **Variables de Entorno** (o inyectarlas en el comando de despliegue):

*   `GEMINI_API_KEY`: Tu API key del Gemini AI (obtenida desde Google AI Studio).
*   `TELEGRAM_BOT_TOKEN`: El token proporcionado por `@BotFather`.

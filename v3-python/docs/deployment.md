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
   *   Copia la URL pública proporcionada por Firebase Hosting (ej: `https://finanzaslima.online` o `https://proyecto1-xxxx.web.## 2. Configuración en Google Cloud Platform (GCP)

### Paso 1: Habilitar APIs Requeridas
Asegúrate de tener habilitadas las siguientes APIs de Google Cloud en tu proyecto usando la consola de GCP o ejecutando los comandos `gcloud` en tu terminal:

```bash
gcloud services enable run.googleapis.com \
                       pubsub.googleapis.com \
                       speech.googleapis.com \
                       firestore.googleapis.com \
                       cloudbuild.googleapis.com \
                       secretmanager.googleapis.com
```

### Paso 2: Crear el Tópico en Pub/Sub
Crea el tópico que recibirá asíncronamente los mensajes desde el webhook de entrada de Telegram:

```bash
gcloud pubsub topics create telegram-updates-topic
```

### Paso 3: Configurar Google Cloud Secret Manager
En lugar de almacenar credenciales sensibles en texto plano en las variables de entorno, el proyecto utiliza **GCP Secret Manager**:

1. **Crear secreto para Telegram:**
   ```bash
   gcloud secrets create TELEGRAM_BOT_TOKEN --replication-policy="automatic"
   ```
2. **Añadir el token de Telegram como versión:**
   En PowerShell (Windows):
   ```powershell
   "TU_TELEGRAM_BOT_TOKEN" | gcloud secrets versions add TELEGRAM_BOT_TOKEN --data-file=-
   ```
   En Bash (Linux/macOS):
   ```bash
   printf "TU_TELEGRAM_BOT_TOKEN" | gcloud secrets versions add TELEGRAM_BOT_TOKEN --data-file=-
   ```
3. **Crear secreto para Gemini:**
   ```bash
   gcloud secrets create GEMINI_API_KEY --replication-policy="automatic"
   ```
4. **Añadir la clave de Gemini como versión:**
   En PowerShell (Windows):
   ```powershell
   "TU_GEMINI_API_KEY" | gcloud secrets versions add GEMINI_API_KEY --data-file=-
   ```
   En Bash (Linux/macOS):
   ```bash
   printf "TU_GEMINI_API_KEY" | gcloud secrets versions add GEMINI_API_KEY --data-file=-
   ```
5. **Otorgar acceso a la cuenta de servicio de Cloud Run:**
   Obtén la cuenta de servicio usada por tu servicio (normalmente es la predeterminada de Compute Engine: `<ID_PROYECTO>-compute@developer.gserviceaccount.com`). Concédeles acceso de lectura:
   ```bash
   gcloud secrets add-iam-policy-binding TELEGRAM_BOT_TOKEN \
     --member="serviceAccount:<ID_PROYECTO>-compute@developer.gserviceaccount.com" \
     --role="roles/secretmanager.secretAccessor"

   gcloud secrets add-iam-policy-binding GEMINI_API_KEY \
     --member="serviceAccount:<ID_PROYECTO>-compute@developer.gserviceaccount.com" \
     --role="roles/secretmanager.secretAccessor"
   ```

### Paso 4: Desplegar el Backend en Google Cloud Run
Ejecuta el despliegue serverless de la aplicación FastAPI enlazando los secretos directamente como variables de entorno seguras:

```bash
gcloud run deploy control-finanzas \
  --source . \
  --region us-east1 \
  --min-instances=1 \
  --no-cpu-throttling \
  --allow-unauthenticated \
  --set-secrets=TELEGRAM_BOT_TOKEN=TELEGRAM_BOT_TOKEN:latest,GEMINI_API_KEY=GEMINI_API_KEY:latest
```

*   **`--min-instances=1`**: Mantiene un contenedor caliente en todo momento para eliminar la latencia por *cold starts* en las interacciones de los usuarios.
*   **`--no-cpu-throttling`**: Mantiene la CPU activa continuamente para garantizar que los hilos asíncronos y llamadas en segundo plano no se congelen.
*   **`--set-secrets`**: Vincula los secretos a variables de entorno dentro del contenedor de manera segura.

### Paso 5: Crear la Suscripción Push Segura en Pub/Sub (Worker Security)
Para proteger el endpoint del worker e impedir que terceros envíen peticiones maliciosas, el backend implementa una validación mediante la cabecera HTTP **`X-Webhook-Secret`**.

1. **Obtener el token secreto**: El servidor FastAPI autogenera el token secreto calculando el hash SHA-256 del `TELEGRAM_BOT_TOKEN`. Puedes ver el hash generado en los logs de Cloud Run al arrancar el contenedor, o calcularlo localmente en Python:
   ```python
   import hashlib
   hashlib.sha256(b"<TU_TELEGRAM_BOT_TOKEN>").hexdigest()
   ```
   *(Ejemplo de Token Hash: `a1b2c3d4e5...`)*

2. **Crear la Suscripción Push**: Configura una suscripción Push en Pub/Sub para que dirija los mensajes hacia la ruta del worker, incluyendo la cabecera de autenticación personalizada:
   ```bash
   gcloud pubsub subscriptions create telegram-updates-worker-sub \
     --topic telegram-updates-topic \
     --push-endpoint="https://control-finanzas-xxxxx.run.app/telegram-webhook-worker" \
     --push-custom-header="X-Webhook-Secret=<TU_SECRET_TOKEN_HASH>" \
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

Asegúrate de que tu servicio en Cloud Run tenga configuradas las siguientes variables mediante Secret Manager en la pestaña **Seguridad / Secretos**:

*   `TELEGRAM_BOT_TOKEN`: Enlazado a la referencia `TELEGRAM_BOT_TOKEN:latest`.
*   `GEMINI_API_KEY`: Enlazado a la referencia `GEMINI_API_KEY:latest`.
*   `GOOGLE_CLOUD_PROJECT`: El ID del proyecto de Google Cloud (inyectado automáticamente por el entorno de Cloud Run para conectar a Firestore y Pub/Sub).

---

## 5. Despliegue Continuo (CI/CD) Automático con Git Push y Cloud Build

Para optimizar el flujo de desarrollo y evitar tener que ejecutar comandos `gcloud` manuales localmente, el proyecto implementa un pipeline de **Integración y Despliegue Continuo (CI/CD)** a través de **Google Cloud Build**.

### El Archivo de Configuración de Compilación (`cloudbuild.yaml`)
En la raíz del repositorio se encuentra el archivo `cloudbuild.yaml` que le indica de forma exacta e inalterable a la nube de Google cómo compilar y desplegar tu aplicación en cada cambio, inyectando de forma nativa la vinculación a los secretos de Secret Manager:
* **Paso 1**: Compila la imagen de Docker utilizando el `Dockerfile` de producción y la etiqueta con el SHA del commit único de Git.
* **Paso 2**: Sube la imagen a tu repositorio privado en **Artifact Registry**.
* **Paso 3**: Despliega la imagen compilada a **Cloud Run** inyectando de forma segura la bandera `--set-secrets`.

### Cómo Habilitarlo en la Consola de Google Cloud (Una Sola Vez)
1. Ve a la consola de [Cloud Run](https://console.cloud.google.com/run).
2. Haz clic en tu servicio **`control-finanzas`**.
3. En la barra superior, haz clic en **Set Up Continuous Deployment** *(Configurar despliegue continuo)*.
4. Selecciona **GitHub** como proveedor de repositorio y autoriza tu cuenta.
5. Selecciona el repositorio: **`MartinMaldo592/control-finanzas-inteligente`**.
6. En la configuración de compilación, especifica:
   * **Rama**: `^main$` *(para que solo compile ante commits empujados a la rama principal)*.
   * **Configuración**: Elige la opción **Cloud Build Configuration file (yaml or json)** e ingresa la ruta del archivo: `/cloudbuild.yaml`.
7. Haz clic en **Save** *(Guardar)*.

### Flujo de Trabajo del Desarrollador / Agentes de IA
A partir de este punto, cualquier desarrollador humano o **Agente de IA** que realice cambios en el código local no debe ejecutar comandos de despliegue manual. Simplemente debe empujar sus commits a la rama `main` en GitHub:

```bash
git add .
git commit -m "feat: mi nueva característica"
git push origin main
```

**Google Cloud detectará el commit al instante, compilará la aplicación en la nube de forma transparente y redesplegará el backend en menos de 2 minutos.** Puedes monitorear el progreso de cada compilación en la consola de **Cloud Build -> History**.


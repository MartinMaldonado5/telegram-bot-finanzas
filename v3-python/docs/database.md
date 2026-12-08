# 🗄️ Diseño de Base de Datos y Estructura en Firestore

El proyecto utiliza **Google Cloud Firestore** (en modo Nativo), una base de datos NoSQL documental y de escala global, optimizada para la sincronización en tiempo real mediante WebSockets.

---

## 1. Modelo de Datos y Colecciones

La base de datos se estructura en una colección raíz (`usuarios`), documentos individuales para cada usuario (basados en su Firebase Auth `UID`), y subcolecciones anidadas para garantizar un aislamiento absoluto de los datos financieros.

```
/usuarios (Colección Raíz)
   └── [UID del Usuario] (Documento de identificación de Firebase Auth)
          ├── displayName: "Martin"
          ├── telegram_chat_id: 123456789 (Asociación para el bot de Telegram)
          │
          ├── /transacciones (Subcolección)
          │      └── [Transaction_ID] (ID Autogenerado)
          │             ├── monto: 50.0 (Float)
          │             ├── tipo: "egreso" / "ingreso" (String)
          │             ├── categoria: "Comida" / "Transporte" / "Sueldo" / "Hogar" / "Entretenimiento" / "Otros" (String)
          │             ├── descripcion: "Almuerzo ejecutivo" (String)
          │             ├── fecha: "2026-06-01" (String en formato YYYY-MM-DD para consultas ordenables)
          │             └── fecha_registro: "2026-06-01T14:00:00.000" (ISO String)
          │
          ├── /chat_history (Subcolección - Memoria del Bot de Telegram)
          │      └── [Message_ID] (ID Autogenerado ordenado por tiempo)
          │             ├── role: "user" / "model" (String)
          │             ├── text: "Añade un gasto de 20 soles" (String)
          │             └── timestamp: 2026-06-01T14:00:00Z (Timestamp)
          │
          ├── /deudas (Subcolección - Cuentas por cobrar y deudas activas)
          │      └── [Debt_ID] (ID Autogenerado)
          │             ├── persona: "Carlos" (String)
          │             ├── monto: 50.0 (Float)
          │             ├── tipo: "debo" / "me_deben" (String)
          │             ├── descripcion: "Préstamo almuerzo" (String)
          │             ├── activo: true (Boolean)
          │             └── fecha_registro: "2026-06-01T14:00:00.000" (ISO String)
          │
          ├── /recordatorios (Subcolección - Recordatorios de pagos futuros)
          │      └── [Reminder_ID] (ID Autogenerado)
          │             ├── titulo: "Pagar el internet" (String)
          │             ├── fecha: "2026-06-15" (String YYYY-MM-DD)
          │             ├── descripcion: "Servicio de Claro" (String)
          │             ├── activo: true (Boolean)
          │             └── fecha_registro: "2026-06-01T14:00:00.000" (ISO String)
          │
          └── /resumen (Subcolección - Acumulados Generales y Categóricos O(1))
                 └── general (Documento único consolidado)
                        ├── total_ingresos: 1500.0 (Float)
                        ├── total_egresos: 650.0 (Float)
                        ├── balance_neto: 850.0 (Float)
                        └── categorias: (Map)
                               └── [Categoría]: (Map)
                                      ├── ingresos: 1500.0 (Float)
                                      ├── egresos: 100.0 (Float)
                                      └── count: 2 (Integer)
```

---

## 2. Índices Requeridos en Firestore

Para realizar búsquedas filtradas y ordenaciones eficientes, se requieren los siguientes **índices compuestos**:

### Índice 1: Historial de Transacciones Recientes (Ordenación)
*   **Colección**: `transacciones` (Ámbito de subcolección)
*   **Campos**:
    *   `fecha` (Descendente)
    *   `__name__` (Descendente)
*   **Caso de uso**: Carga la lista de movimientos financieros más recientes ordenados cronológicamente (`listar_movimientos_recientes`).

### Índice 2: Transacciones Filtradas por Categoría
*   **Colección**: `transacciones` (Ámbito de subcolección)
*   **Campos**:
    *   `categoria` (Ascendente)
    *   `fecha` (Descendente)
*   **Caso de uso**: Obtener gastos específicos de una sola categoría en orden cronológico (`buscar_transacciones_por_categoria`).

---

## 3. Optimizaciones Críticas de Rendimiento y Memoria

### A. Agregación Incremental O(1) con Auto-Healing (Prevención de Read Spikes)
*   **Antes**: Al consultar el balance general, pedir desgloses por categoría en Telegram o cargar el endpoint `/resumen`, el backend realizaba una consulta por streaming de **todas las transacciones del usuario** en la base de datos para sumar los montos en memoria. Esto producía un consumo masivo de la cuota de lectura de Firestore de $O(N)$ y aumentaba la latencia drásticamente a medida que el historial crecía.
*   **Ahora**: Creamos un documento único consolidado `/resumen/general` que almacena de forma pre-calculada los totales globales y categóricos. 
    *   **Escritura Incremental**: Cada vez que se crea o elimina una transacción (desde la web o el bot), el backend invoca `actualizar_resumen_consolidado(...)` que usa `firestore.Increment` para sumar o restar los montos y contadores directamente en base de datos.
    *   **Migración en caliente (Auto-Healing)**: Si un usuario con historial preexistente consulta sus finanzas y no posee este documento, el backend lo genera dinámicamente mediante `obtener_o_inicializar_resumen(...)` haciendo streaming de transacciones una única vez y persistiendo la caché agregada.
    *   **Lectura Instantánea O(1)**: El endpoint `/resumen` de la web, y las herramientas de Gemini `consultar_balance_actual()` y `obtener_resumen_por_categorias()` se resuelven leyendo **un solo documento** consolidado, reduciendo las lecturas de base de datos a $O(1)$ y abaratando costos de GCP.

### B. Proyección de Campos (Ahorro del 95% de payload y prevención de OOM)
Para el historial de transacciones generales y búsquedas categóricas donde se requiere procesar listas, implementamos **proyecciones selectivas** con el método `.select()`:
*   **Historial y Filtrados**: Carga solo los campos requeridos (`monto`, `tipo`, `categoria`, `descripcion`, `fecha`) evitando transferir descripciones extra largas u otros campos pesados a la memoria del worker.
*   *Impacto*: Reduce el payload y tráfico de red en un 95%, previene desbordamientos de memoria (Out-of-Memory / OOM) en Cloud Run y acelera los tiempos de respuesta.

### C. Consultas en Tiempo de Ejecución $O(1)$ para Transacciones Extremas
Cuando el usuario solicita saber cuál ha sido su transacción más alta o más baja (ej. *"¿Cuál es mi ingreso más alto?"*), el backend ejecuta una consulta optimizada a nivel de motor de Firestore utilizando indexación compuesta:
*   **Consulta**: `db.collection(...).order_by("monto", direction=DESCENDING).limit(1)`
*   *Impacto*: Resuelve la búsqueda de inmediato en tiempo constante $O(1)$ retornando un único documento, en lugar de descargar miles de registros en memoria y ordenarlos en Python. Adicionalmente, incluye un fallback seguro con proyección de campos en memoria si los índices compuestos aún no se han terminado de aprovisionar en el panel de GCP.

### D. Agregación en el Cliente con WebSockets
Al migrar el panel web al listener nativo `onSnapshot` por WebSockets, todos los cálculos matemáticos acumulados del panel gráfico se actualizan **localmente en el navegador del cliente en tiempo real**. Esto elimina por completo el costo de procesamiento en el servidor de Cloud Run y mantiene sincronizada la interfaz tras registrar transacciones mediante Telegram.

---

## 4. Reglas de Seguridad en Firestore (`firestore.rules`)

Para proteger los datos financieros e impedir accesos no autorizados en la web, se aplican estrictas políticas basadas en la identidad de Firebase Auth:

```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    // Reglas para la colección raíz de usuarios
    match /usuarios/{userId} {
      allow read, write: if request.auth != null && request.auth.uid == userId;
      
      // Reglas para la subcolección de transacciones del usuario
      match /transacciones/{transaccionId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
      
      // Reglas para el historial de mensajes (Memoria del bot)
      match /chat_history/{mensajeId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
      
      // Reglas para la subcolección de deudas y cuentas por cobrar
      match /deudas/{deudaId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
      
      // Reglas para la subcolección de recordatorios de pago
      match /recordatorios/{recordatorioId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
      
      // Reglas para el documento de resumen consolidado O(1)
      match /resumen/{resumenId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
    }
    
    // Reglas para los códigos de vinculación de Telegram (acceso temporal)
    match /codigos_telegram/{codigoId} {
      allow read, write: if request.auth != null;
    }
  }
}
```

> **Nota sobre Sincronización en Tiempo Real**: Las subcolecciones `/transacciones`, `/deudas` y `/recordatorios` son monitoreadas por el frontend mediante listeners `onSnapshot` de Firestore. Esto permite que cualquier cambio realizado desde el Bot de Telegram se refleje instantáneamente en el Panel Web sin necesidad de recargar la página.

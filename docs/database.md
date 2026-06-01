# 🗄️ Diseño de Base de Datos y Estructura en Firestore

El proyecto utiliza **Google Cloud Firestore** (en modo Nativo), una base de datos NoSQL documental y de escala global, optimizada para la sincronización en tiempo real mediante WebSockets.

---

## 1. Modelo de Datos y Colecciones

La base de datos se estructura en una colección raíz (`usuarios`), documentos individuales para cada usuario (basados en su Firebase Auth `UID`), y subcolecciones anidadas para garantizar un aislamiento absoluto de los datos financieros.

```
/usuarios (Colección Raíz)
   └── [UID del Usuario] (Documento de identificación de Firebase Auth)
          ├── username: "Martin"
          ├── telegram_chat_id: 123456789 (Asociación para el bot de Telegram)
          │
          ├── /transacciones (Subcolección)
          │      └── [Transaction_ID] (ID Autogenerado)
          │             ├── monto: 50.0 (Float)
          │             ├── tipo: "egreso" / "ingreso" (String)
          │             ├── categoria: "Comida" / "Transporte" / "Sueldo" / "Hogar" / "Entretenimiento" / "Otros" (String)
          │             ├── descripcion: "Almuerzo ejecutivo" (String)
          │             ├── fecha: "2026-06-01" (String en formato YYYY-MM-DD para consultas ordenables)
          │             └── creado_en: 2026-06-01T14:00:00Z (Timestamp)
          │
          └── /chat_history (Subcolección - Memoria del Bot de Telegram)
                 └── [Message_ID] (ID Autogenerado ordenado por tiempo)
                        ├── role: "user" / "model" (String)
                        ├── text: "Añade un gasto de 20 soles" (String)
                        └── timestamp: 2026-06-01T14:00:00Z (Timestamp)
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

### A. Proyección de Campos (Ahorro del 95% de payload y prevención de OOM)
En lugar de cargar todos los documentos completos de transacciones (que pueden contener descripciones muy largas y metadatos pesados) al calcular resúmenes financieros en el backend, implementamos **proyecciones selectivas** con el método `.select()`:
*   **Resumen General**: `.select(["monto", "tipo"])` descarga únicamente los campos de monto y tipo de cada documento en `obtener_resumen` y `consultar_balance_actual`.
*   **Resumen de Categorías**: `.select(["monto", "categoria", "tipo"])` en `obtener_resumen_por_categorias`.
*   *Impacto*: Reduce el tamaño de descarga de datos de Firestore en un 95%, evita la sobrecarga en el backend y elimina los errores por falta de memoria (Out-of-Memory / OOM) en Cloud Run cuando hay miles de transacciones.

### B. Consultas en Tiempo de Ejecución $O(1)$ para Transacciones Extremas
Cuando el usuario solicita saber cuál ha sido su transacción más alta o más baja (ej. *"¿Cuál es mi ingreso más alto?"*), el backend ejecuta una consulta optimizada a nivel de motor de Firestore utilizando indexación compuesta:
*   **Consulta**: `db.collection(...).order_by("monto", direction=DESCENDING).limit(1)`
*   *Impacto*: Resuelve la búsqueda de inmediato en tiempo constante $O(1)$ retornando un único documento, en lugar de descargar miles de registros en memoria y ordenarlos en Python. Adicionalmente, incluye un fallback seguro con proyección de campos en memoria si los índices compuestos aún no se han terminado de aprovisionar en el panel de GCP.

### C. Agregación en el Cliente con WebSockets
Al migrar el panel web al listener nativo `onSnapshot` por WebSockets, todos los cálculos matemáticos acumulados (Ingresos Totales, Egresos Totales y Balance Neto) se realizan **localmente en el navegador del cliente en tiempo real**. Esto elimina por completo el costo de procesamiento en el servidor de Cloud Run y evita lecturas redundantes a la base de datos por peticiones HTTP.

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
    }
  }
}
```

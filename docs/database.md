# 🗄️ Diseño de Base de Datos y Estructura en Firestore

El proyecto utiliza **Google Cloud Firestore** (en modo Nativo), una base de datos NoSQL documental y orientada al tiempo real, ideal para la sincronización inmediata con la interfaz web.

---

## 1. Modelo de Datos y Colecciones

La base de datos se estructura en una colección raíz (`usuarios`) y subcolecciones anidadas para mantener un aislamiento absoluto de los datos de cada usuario y garantizar consultas ultra rápidas.

```
/usuarios (Colección Raíz)
   └── [UID del Usuario] (Documento de identificación de Firebase Auth)
          ├── username: "Martin"
          ├── telegram_chat_id: 123456789 (Usado para asociar la cuenta)
          │
          ├── /transacciones (Subcolección)
          │      └── [Transaction_ID] (ID Autogenerado)
          │             ├── monto: 50.0 (Float)
          │             ├── tipo: "egreso" / "ingreso" (String)
          │             ├── categoria: "Comida" / "Transporte" / "Sueldo" / "Hogar" / "Entretenimiento" / "Otros" (String)
          │             ├── descripcion: "Almuerzo ejecutivo" (String)
          │             ├── fecha: "2026-06-01" (String en formato YYYY-MM-DD para consultas deterministas)
          │             └── creado_en: 2026-06-01T14:00:00Z (Timestamp)
          │
          └── /historial (Subcolección - Memoria del Chat)
                 └── [Message_ID] (ID Autogenerado ordenado por tiempo)
                        ├── role: "user" / "model" (String)
                        ├── text: "Añade un gasto de 20 soles" (String)
                        └── timestamp: 2026-06-01T14:00:00Z (Timestamp)
```

---

## 2. Índices Requeridos en Firestore

Para realizar consultas filtradas y búsquedas en tiempo real eficientemente, se requieren los siguientes **índices compuestos**:

### Índice 1: Historial de Transacciones Recientes (Ordenación)
*   **Colección**: `transacciones` (Ámbito de subcolección)
*   **Campos**:
    *   `fecha` (Descendente)
    *   `__name__` (Descendente)
*   **Caso de uso**: Carga la lista de movimientos financieros más recientes ordenados cronológicamente (`listar_movimientos_recientes`).

### Índice 2: Transacciones Filtradas por Categoría (Búsqueda fina)
*   **Colección**: `transacciones` (Ámbito de subcolección)
*   **Campos**:
    *   `categoria` (Ascendente)
    *   `fecha` (Descendente)
*   **Caso de uso**: Obtener gastos específicos de una sola categoría en orden cronológico (`buscar_transacciones_por_categoria`).

---

## 3. Reglas de Seguridad en Firestore (`firestore.rules`)

Para mantener la base de datos segura y permitir que los usuarios solo accedan a su propia información desde la web, se aplican las siguientes reglas:

```javascript
rules_version = '2';
service cloud.firestore {
  match /databases/{database}/documents {
    // Reglas para la colección de usuarios
    match /usuarios/{userId} {
      allow read, write: if request.auth != null && request.auth.uid == userId;
      
      // Reglas para la subcolección de transacciones del usuario
      match /transacciones/{transaccionId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
      
      // Reglas para el historial de mensajes (Memoria del bot)
      match /historial/{mensajeId} {
        allow read, write: if request.auth != null && request.auth.uid == userId;
      }
    }
  }
}
```

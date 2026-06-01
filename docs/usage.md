# 📱 Guía de Uso del Sistema (Bot + Web)

El ecosistema de **Control de Finanzas Inteligente** une la agilidad conversacional de un bot de Telegram con la claridad visual de un panel de control web interactivo.

---

## 1. Guía de Interacción con el Bot de Telegram

Puedes comunicarte con el bot mediante texto o enviándole cómodas notas de voz. Gemini entenderá de forma inteligente la intención, procesará la acción y te responderá con formatos premium.

### A. Registro de Transacciones (Texto y Voz)
*   **Comando de texto libre**: *"Registra un gasto de 25 soles en comida por un almuerzo ejecutivo hoy"*
*   **Nota de Voz**: 🎤 *(Diciendo)*: *"Hola, acabo de pagar 15 soles de transporte por un taxi de regreso a casa"*
    *   **Respuesta del bot**:
        > 📝 **Entendí:** *"Hola acabo de pagar 15 soles de transporte por un taxi de regreso a casa"*
        >
        > ✨ *¡Transacción Registrada!* ✨
        >
        > 💸 *Tipo:* Egreso
        > 💰 *Monto:* S/. 15.00
        > 🏷️ *Categoría:* Transporte
        > 💬 *Detalle:* Taxi de regreso a casa
        > 📅 *Fecha:* 2026-06-01
        >
        > 🤖 *¡Tu panel web ya está actualizado en tiempo real!*

### B. Consulta de Saldos e Historial
*   **Consulta de Balance**: *"¿Cómo va mi cuenta?"* o *"¿Cuál es mi balance?"*
    *   **Respuesta**: Devuelve un resumen exacto con tus ingresos totales, egresos totales y tu balance neto actual.
*   **Historial**: *"Muéstrame mis últimos movimientos"* o *"Qué transacciones hice ayer"*
    *   **Respuesta**: Devuelve una lista limpia cronológica de los últimos 5 movimientos financieros registrados.

### C. Consultas Inteligentes Especializadas (Filtro Fino)
*   **Transacciones Extremas**: *"¿Cuál ha sido mi mayor gasto?"* o *"Dime cuál fue mi ingreso más alto"*
    *   El bot busca y devuelve **únicamente** la transacción que cumple con ese criterio, mostrándote el monto exacto, su categoría y su fecha.
*   **Filtros de Categoría**: *"¿Cuánto he gastado en comida?"*
    *   Retorna el total neto acumulado en la categoría solicitada junto a un listado de los movimientos vinculados a ella.
*   **Resumen de Categorías**: *"En qué categoría estoy gastando más?"* o *"Dame un desglose"*
    *   Genera y envía un reporte ordenado de tus gastos agrupados por cada categoría en formato visual con emojis.

---

## 2. Guía de Uso de la Interfaz Web

El panel de control web está optimizado para darte claridad visual instantánea:

1.  **Inicio de Sesión Seguro**: Al entrar a la web, haz clic en **"Iniciar Sesión con Google"**.
2.  **Sincronización Automática**: No necesitas recargar la página. Gracias al SDK de tiempo real de Firestore, en el momento exacto en el que el Bot de Telegram confirma que registró una transacción, verás cómo se añade la fila a tu tabla y los gráficos circulares/de barras se actualizan instantáneamente.
3.  **Filtrado Visual**: Puedes ordenar tus gastos por categoría, fecha o montos directamente desde la interfaz de usuario interactiva.

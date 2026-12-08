# 📱 Guía de Uso del Sistema (Bot + Web Panel)

El ecosistema **Control de Finanzas Inteligente** une la agilidad conversacional de un bot premium de Telegram orquestado por **6 agentes de IA especializados** (Google ADK + Gemini 3.1 Flash-Lite) con la claridad visual instantánea de un panel de control web reactivo en tiempo real vía WebSockets.

---

## 1. Guía de Interacción con el Bot de Telegram

Puedes comunicarte con el bot enviando mensajes de texto libre, notas de voz, fotos de boletas o documentos PDF. El Orquestador (`CoordinatorAgent`) analizará tu mensaje y lo derivará automáticamente al sub-agente especializado más adecuado.

### A. Registro de Transacciones Inteligente (Texto y Voz)
*   **Agente responsable**: `TransactionAgent`
*   **Comando de texto libre**: *"Registra un gasto de 25 soles en comida por un almuerzo ejecutivo hoy"*
*   **Nota de Voz**: 🎤 *(Diciendo)*: *"Hola, acabo de pagar 15 soles de transporte por un taxi de regreso a casa"*
    *   **Respuesta Multimodal del Bot**:
        > 📝 **Entendí:** *"Hola acabo de pagar 15 soles de transporte por un taxi de regreso a casa"*
        >
        > ✨ *¡Transacción Registrada!* ✨
        >
        > 💸 *Tipo:* Egreso
        > 💰 *Monto:* S/. 15.00
        > 🏷️ *Categoría:* Transporte
        > 💬 *Detalle:* taxi de regreso a casa
        > 📅 *Fecha:* 2026-06-01
        >
        > 🤖 *¡Tu panel web ya está actualizado en tiempo real!*

### B. Memoria Conversacional Inteligente
Si dejas una transacción incompleta o envías información por partes, el bot recordará el contexto de tus últimos mensajes para completar la acción:
*   *Usuario*: *"Registra un egreso en comida"*
*   *Bot*: *"Entiendo que quieres registrar un gasto en Comida. ¿Podrías indicarme el monto exacto?"*
*   *Usuario*: *"Fueron 35 soles"*
*   *Bot*: *(Llama a la herramienta e introduce los 35.00 soles bajo la categoría 'Comida' en base al contexto anterior).*

### C. Consultas de Saldo e Historial Reciente
*   **Agente responsable**: `FinancialSummaryAgent`
*   **Consulta de Balance**: *"¿Cuál es mi saldo actual?"* o *"¿Cómo van mis finanzas?"*
    *   **Respuesta**: Retorna ingresos totales, egresos totales, saldo neto actual y alertas dinámicas si estás en saldo negativo.
*   **Historial General**: *"Muéstrame mis últimos movimientos"*
    *   **Respuesta**: Lista limpia cronológica de los últimos 5 movimientos registrados.

### D. Consultas de Búsqueda Fina y Reportes Especializados
*   **Agente responsable**: `FinancialSummaryAgent`
*   **Consultar Transacciones Extremas (Exclusivo en $O(1)$)**:
    *   *Pregunta*: *"¿Cuál ha sido la transacción más alta que tuve?"* o *"Dime el ingreso más alto que he registrado"*
    *   *Comportamiento Inteligente*: El bot invoca la herramienta específica de búsqueda de extremos. En lugar de inundar tu pantalla con un reporte general de todas tus transacciones, **te responde única y estrictamente con la transacción que coincide con tu criterio**, detallando su tipo, monto exacto, categoría, fecha y comentario de registro.
*   **Filtros de Categoría**: *"¿Cuánto he gastado en comida?"* o *"Muestra mis gastos de entretenimiento"*
    *   **Respuesta**: Calcula el total acumulado en dicha categoría y enumera los últimos movimientos vinculados a ella.
*   **Resumen de Desglose por Categorías**: *"¿En qué categoría estoy gastando más?"* o *"Dame un resumen de categorías"*
    *   **Respuesta**: Genera un desglose detallado de los ingresos y egresos de cada categoría ordenados de mayor a menor gasto con emojis.

### E. Gestión de Préstamos, Cobros y Deudas
*   **Agente responsable**: `LoansAndCollectionsAgent`
*   **Registrar una deuda que debes**:
    *   *"Carlos me prestó 50 soles para el almuerzo"*
    *   *"Registra que le debo 100 soles a María por la cena de ayer"*
    *   **Respuesta**: Confirma el registro con el tipo (debo/me deben), persona, monto y descripción.
*   **Registrar una cuenta por cobrar**:
    *   *"Luis me debe 30 soles del taxi"*
    *   *"Registra que Pedro me debe 200 soles"*
*   **Listar deudas activas**:
    *   *"¿Cuáles son mis deudas?"* o *"¿Quién me debe dinero?"*
    *   **Respuesta**: Lista completa de deudas activas con etiquetas claras de "Debes a..." o "Te debe...".

### F. Gestión de Recordatorios y Alarmas de Pago
*   **Agente responsable**: `RemindersAgent`
*   **Registrar un recordatorio**:
    *   *"Recuérdame pagar el internet el 15 de junio"*
    *   *"Registra un recordatorio para pagar el agua el próximo lunes"*
    *   **Respuesta**: Confirma el recordatorio con fecha calculada, título y descripción.
*   **Listar recordatorios pendientes**:
    *   *"¿Qué recordatorios tengo?"* o *"¿Qué pagos me faltan?"*
    *   **Respuesta**: Lista cronológica de recordatorios activos con fecha y descripción.

### G. Soporte General y Tipo de Cambio
*   **Agente responsable**: `GeneralSupportAgent`
*   **Tipo de cambio**: *"¿A cuánto está el dólar hoy?"* o *"¿Cuánto es 100 dólares en soles?"*
*   **Fechas relativas**: *"¿Qué fecha fue hace 5 días?"* o *"¿Qué fecha fue el fin de semana pasado?"*
*   **Soporte de la plataforma**: *"¿Cómo funciona la web?"* o *"¿Cómo vinculo mi cuenta de Telegram?"*

### H. Consultas Multi-Agente (Orquestación Compleja)
El bot puede procesar consultas complejas que involucren múltiples agentes en secuencia:
*   *"Registra que hoy gasté 25 soles en comida por un almuerzo, y luego dime cuál es mi balance actual convertido a dólares"*
*   El `CoordinatorAgent` delegará primero al `TransactionAgent` para registrar el gasto, luego al `FinancialSummaryAgent` para consultar el balance convertido a USD, y finalmente entregará una respuesta unificada.

---

## 2. Guía de Uso del Panel Web Interactivo

El panel de control web está optimizado para darte claridad visual instantánea y responder con micro-animaciones premium:

### A. Autenticación Robusta y Segura
1.  **Inicio de Sesión**: Haz clic en **"Iniciar Sesión con Google"**.
2.  **Manejo de Cancelación**: Si cierras el popup de Google Sign-In o cancelas la autenticación, el botón se desbloquea automáticamente y vuelve a su estado normal.
3.  **Cierre de Sesión Seguro**: Al hacer clic en **"Salir"**, todos los datos financieros sensibles, listeners en tiempo real y notificaciones flotantes se limpian por completo e instantáneamente de la pantalla.

### B. Sincronización Reactiva vía WebSockets
*   **Cero Recargas**: Gracias a la integración de Firestore WebSockets (`onSnapshot`), el navegador mantiene una conexión en tiempo real para **transacciones**, **deudas** y **recordatorios**.
*   **Notificaciones de Telegram Integradas**: Si registras una transacción, deuda o recordatorio desde Telegram, verás aparecer un banner flotante premium (*toast*) en la esquina inferior del panel web:
    > 🤖 *¡Telegram detectado! Movimiento de Comida: - S/. 45.50 (Almuerzo ejecutivo)*
    > 🤖 *¡Nueva deuda registrada desde Telegram! Carlos te debe S/. 50.00*
    > 🤖 *¡Nuevo recordatorio desde Telegram! Pagar internet - 2026-06-15*
*   **Actualización de Totales**: Las tarjetas de "Balance Neto", "Ingresos Totales" y "Egresos Totales" se recalculan con animaciones fluidas en milisegundos en el frontend de forma automática.

### C. Escáner de Recibos con IA 📸
*   **Web Panel**: Sube una foto de tu boleta, ticket o recibo físico utilizando la sección **"Escáner de Recibos con IA 📸"** (con soporte drag-and-drop). Gemini 3.1 Flash Lite analizará la imagen y registrará el egreso instantáneamente.
*   **Bot de Telegram**: Envía una foto directa de tu recibo al bot. El bot la procesará por visión artificial y registrará la transacción de forma autónoma.

### D. Gestión de Deudas y Recordatorios en Tiempo Real 📋
*   **Deudas**: Visualiza todas tus deudas activas (lo que debes y lo que te deben) en la sección dedicada. Se actualizan en tiempo real cuando registras deudas desde Telegram.
*   **Recordatorios**: Visualiza todos tus recordatorios pendientes con fecha y descripción. Se actualizan en tiempo real cuando registras recordatorios desde Telegram.

### E. Búsqueda Avanzada y RAG Multivariable 🔍
*   **Web Panel**: Expande la sección **"Búsqueda Avanzada / Filtros RAG"** en tu historial reciente. Filtra por rangos de fechas, montos, categorías y tipos.
*   **Bot de Telegram**: Hazle preguntas multivariables complejas como: *"¿Cuánto gasté en Comida el mes pasado que superara los 30 soles?"*

### F. Conversión de Monedas y Tipo de Cambio 💱
*   **Web Panel**: Desplegable de **Monedas (PEN, USD, EUR)** con cálculo en tiempo real del equivalente en Soles.
*   **Bot de Telegram**: Registra montos en USD/EUR con conversión automática y documentación de la tasa aplicada.

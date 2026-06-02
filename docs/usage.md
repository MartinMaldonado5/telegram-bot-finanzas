# 📱 Guía de Uso del Sistema (Bot + Web Panel)

El ecosistema **Control de Finanzas Inteligente** une la agilidad conversacional de un bot premium de Telegram con la claridad visual instantánea de un panel de control web reactivo en tiempo real.

---

## 1. Guía de Interacción con el Bot de Telegram

Puedes comunicarte con el bot enviando mensajes de texto libre o cómodas notas de voz. Gemini procesará e interpretará tus intenciones de manera inteligente y responderá con formatos premium en Markdown.

### A. Registro de Transacciones Inteligente (Texto y Voz)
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
*   **Consulta de Balance**: *"¿Cuál es mi saldo actual?"* o *"¿Cómo van mis finanzas?"*
    *   **Respuesta**: Retorna ingresos totales, egresos totales, saldo neto actual y alertas dinámicas si estás en saldo negativo.
*   **Historial General**: *"Muéstrame mis últimos movimientos"*
    *   **Respuesta**: Lista limpia cronológica de los últimos 5 movimientos registrados.

### D. Consultas de Búsqueda Fina y Reportes Especializados
*   **Consultar Transacciones Extremas (Exclusivo en $O(1)$)**:
    *   *Pregunta*: *"¿Cuál ha sido la transacción más alta que tuve?"* o *"Dime el ingreso más alto que he registrado"*
    *   *Comportamiento Inteligente*: El bot invoca la herramienta específica de búsqueda de extremos. En lugar de inundar tu pantalla con un reporte general de todas tus transacciones, **te responde única y estrictamente con la transacción que coincide con tu criterio**, detallando su tipo, monto exacto, categoría, fecha y comentario de registro.
*   **Filtros de Categoría**: *"¿Cuánto he gastado en comida?"* o *"Muestra mis gastos de entretenimiento"*
    *   **Respuesta**: Calcula el total acumulado en dicha categoría y enumera los últimos movimientos vinculados a ella.
*   **Resumen de Desglose por Categorías**: *"¿En qué categoría estoy gastando más?"* o *"Dame un resumen de categorías"*
    *   **Respuesta**: Genera un desglose detallado de los ingresos y egresos de cada categoría ordenados de mayor a menor gasto con emojis.

---

## 2. Guía de Uso del Panel Web Interactiva

El panel de control web está optimizado para darte claridad visual instantánea y responder con micro-animaciones premium:

### A. Autenticación Robusta y Segura
1.  **Inicio de Sesión**: Haz clic en **"Iniciar Sesión con Google"**.
2.  **Manejo de Cancelación (Bug Solucionado)**: Si cierras el popup de Google Sign-In o cancelas la autenticación, el botón se desbloquea automáticamente y vuelve a su estado normal de forma fluida (ya no se queda colgado en estado "Conectando..." infinitamente).
3.  **Cierre de Sesión Seguro (Bug Solucionado)**: Al hacer clic en **"Salir"**, todos los datos financieros sensibles, notificaciones en pantalla y notificaciones flotantes de la sesión activa **se limpian por completo e instantáneamente de la pantalla**. Esto evita fugas visuales de información financiera si otra persona utiliza el mismo navegador.

### B. Sincronización Reactiva vía WebSockets
*   **Cero Recargas**: Gracias a la integración de Firestore WebSockets (`onSnapshot`), el navegador mantiene una conexión en tiempo real.
*   **Notificaciones de Telegram Integradas**: Si registras una transacción enviando un mensaje de voz o texto al bot de Telegram, verás aparecer un banner flotante premium (*toast*) en la esquina inferior del panel web alertando:
    > 🤖 *¡Telegram detectado! Movimiento de Comida: - S/. 45.50 (Almuerzo ejecutivo)*
*   **Actualización de Totales**: Las tarjetas de "Balance Neto", "Ingresos Totales" y "Egresos Totales" se recalculan con animaciones fluidas en milisegundos en el frontend de forma automática.

### C. Escáner de Recibos con IA 📸
*   **Web Panel**: Sube una foto de tu boleta, ticket o recibo físico utilizando la nueva sección **"Escáner de Recibos con IA 📸"** (con soporte drag-and-drop o explorando tus archivos locales). Gemini 3.1 Flash Lite analizará la imagen y extraerá la información estructurada, registrando el egreso en 1 segundo y actualizando el dashboard reactivamente.
*   **Bot de Telegram**: Envía una foto directa de tu recibo al bot. El bot la procesará de inmediato por visión artificial e invocará la herramienta de registro de forma autónoma, notificándote el resultado con un formato Markdown premium.

### D. Búsqueda Avanzada y RAG Multivariable 🔍
*   **Web Panel**: Expande la sección **"Búsqueda Avanzada / Filtros RAG"** en tu historial reciente. Podrás filtrar tus transacciones por rangos de fechas (Desde/Hasta), rangos de montos (Mínimo/Máximo), categorías y tipos específicos. Al hacer clic en "Filtrar", los datos se consultarán de forma ultra-resiliente y se listarán en pantalla de inmediato sin interferir con la sincronización en tiempo real. Para regresar al historial general, haz clic en "Limpiar".
*   **Bot de Telegram (Consultas Complejas)**: Hazle preguntas multivariables complejas a tu bot, tales como: *"¿Cuánto gasté en Comida el mes pasado que superara los 30 soles?"* o *"Muéstrame mis gastos de Transporte entre el 15 y el 25 de mayo"*. Gemini invocará de forma inteligente la herramienta `ejecutar_consulta_financiera` y te dará un reporte estructurado y amigable al instante.

### E. Conversión de Monedas y Tipo de Cambio (Tiempo Real e Histórico) 💱
*   **Web Panel (Conversión Dinámica)**: En el formulario de registro, dispones de un desplegable de **Monedas (PEN, USD, EUR)**. Al seleccionar `USD` o `EUR` e ingresar el monto, el formulario inyectará automáticamente un texto de ayuda con el cálculo equivalente en Soles (PEN) en tiempo real. Al hacer clic en "Registrar", el sistema utilizará el tipo de cambio oficial de la fecha de la transacción (consultando la tasa histórica al BCRP si es una fecha pasada), guardará el monto convertido a Soles y documentará la tasa exacta aplicada en la descripción de la transacción.
*   **Bot de Telegram (Soporte Histórico)**: Pídele al bot registrar montos en otras monedas especificando una fecha pasada, por ejemplo: *"El 10 de mayo gasté 25 dólares en Netflix"*. El bot calculará la fecha correcta, consultará a la API histórica del BCRP la tasa oficial del 10 de mayo de 2026, calculará el equivalente en Soles y registrará la transacción indicando la tasa aplicada para esa fecha exacta en la descripción. También puedes hacer consultas del tipo: *"¿A cuánto estaba el dólar el 1 de mayo?"*, y el bot consultará la tasa oficial correspondiente.

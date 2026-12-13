import { initPeruModules, mpBadgeClass, setMpChips } from './peru.js?v=9';

const CATEGORY_ICONS = {
  Comida: 'fa-utensils',
  Mercado: 'fa-basket-shopping',
  Transporte: 'fa-bus',
  Hogar: 'fa-house',
  Servicios: 'fa-bolt',
  Salud: 'fa-pills',
  Educación: 'fa-graduation-cap',
  Salidas: 'fa-champagne-glasses',
  Compras: 'fa-bag-shopping',
  Entretenimiento: 'fa-film',
  Tarjetas: 'fa-credit-card',
  Ahorro: 'fa-piggy-bank',
  Sueldo: 'fa-briefcase',
  Extras: 'fa-coins',
  Otros: 'fa-layer-group',
};

const UNIT_LABELS = {
  day: ['día', 'días'],
  week: ['semana', 'semanas'],
  month: ['mes', 'meses'],
  year: ['año', 'años'],
};

const state = {
  authEnabled: true,
  authMode: 'login',
  activeSection: 'sec-dashboard',
  navToken: 0,
  username: 'Usuario',
  email: '',
  telegramLinked: false,
  aiLimit: 25,
  aiUsed: 0,
  aiRemaining: 25,
  monthScope: 'all',
  editTransactionId: null,
  editSubscriptionId: null,
  selectedSubHistoryId: null,
  trashVisible: false,
  transactions: [],
  deletedTransactions: [],
  debts: [],
  reminders: [],
  subscriptions: [],
  subscriptionSummary: null,
  peruInsights: null,
  budgets: [],
  goals: [],
  cardsData: null,
  peruMod: null,
  ws: null,
  wsReconnectDelay: 1500,
  charts: { bar: null, line: null },
  lenis: null,
  lenisRafId: null,
};

function initLenis() {
  if (state.lenis) return;
  if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) return;
  if (window.matchMedia?.('(pointer: coarse)').matches) return;
  if (typeof window.Lenis !== 'function') return;

  const instance = new window.Lenis({
    duration: 1.05,
    easing: (t) => Math.min(1, 1.001 - Math.pow(2, -10 * t)),
    smoothWheel: true,
    syncTouch: false,
    wheelMultiplier: 0.95,
    prevent: (node) =>
      Boolean(node?.closest?.('.items-list, .ios-sheet, .sheet-backdrop, .apexcharts-canvas, [data-lenis-prevent]')),
  });
  state.lenis = instance;

  const raf = (time) => {
    if (!state.lenis) return;
    state.lenis.raf(time);
    state.lenisRafId = requestAnimationFrame(raf);
  };
  state.lenisRafId = requestAnimationFrame(raf);
}

function pauseLenis() {
  try {
    state.lenis?.stop();
  } catch {}
}

function resumeLenis() {
  try {
    state.lenis?.start();
    state.lenis?.resize();
  } catch {}
}

function smoothScrollTo(target = 0, opts = {}) {
  if (state.lenis) {
    try {
      state.lenis.scrollTo(target, { duration: 0.65, ...opts });
      return;
    } catch {}
  }
  if (typeof target === 'number') {
    window.scrollTo({ top: target, behavior: 'smooth' });
  } else if (target && typeof target.scrollIntoView === 'function') {
    target.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }
}

const $ = (id) => document.getElementById(id);

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v === undefined || v === null) continue;
    if (k === 'className') {
      node.className = v;
    } else if (k === 'textContent') {
      node.textContent = v;
    } else if (k === 'dataset') {
      Object.assign(node.dataset, v);
    } else if (k.startsWith('on') && typeof v === 'function') {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else {
      node.setAttribute(k, String(v));
    }
  }
  const list = Array.isArray(children) ? children : [children];
  for (const child of list) {
    if (child === undefined || child === null) continue;
    node.appendChild(typeof child === 'string' ? document.createTextNode(child) : child);
  }
  return node;
}

function clearNode(node) {
  while (node.firstChild) {
    node.removeChild(node.firstChild);
  }
}

function fechaHoyLima() {
  const formatter = new Intl.DateTimeFormat('en-CA', {
    timeZone: 'America/Lima',
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
  });
  return formatter.format(new Date());
}

function currencySymbol(code) {
  const c = String(code || 'PEN').toUpperCase();
  if (c === 'USD') return '$';
  if (c === 'EUR') return '€';
  return 'S/';
}

function fmtMoney(amount, currency = 'PEN') {
  const num = Number(amount || 0);
  const formatted = num.toLocaleString('es-PE', {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${currencySymbol(currency)} ${formatted}`;
}

function formatTotalsMap(totalsObj) {
  if (!totalsObj || typeof totalsObj !== 'object') return '—';
  const entries = Object.entries(totalsObj).filter(([, val]) => Number(val) > 0);
  if (entries.length === 0) return 'S/ 0.00';
  return entries.map(([curr, val]) => fmtMoney(val, curr)).join(' + ');
}

function showToast(message, type = 'info') {
  const container = $('toast-container');
  const iconMap = {
    success: 'fa-circle-check',
    error: 'fa-circle-xmark',
    warning: 'fa-triangle-exclamation',
    info: 'fa-circle-info',
  };
  const toast = el('div', { className: `toast toast-${type}` }, [
    el('i', { className: `fa-solid ${iconMap[type] || iconMap.info} toast-icon`, 'aria-hidden': 'true' }),
    el('span', { textContent: String(message) }),
  ]);
  container.appendChild(toast);
  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(-10px) scale(0.96)';
    toast.style.transition = 'opacity 0.22s ease, transform 0.22s ease';
    setTimeout(() => toast.remove(), 230);
  }, 3400);
}

async function apiFetch(url, options = {}) {
  const opts = {
    credentials: 'same-origin',
    ...options,
  };
  const resp = await fetch(url, opts);
  if (resp.status === 401 && state.authEnabled) {
    handleSessionExpired();
    throw new Error('Sesión expirada.');
  }
  return resp;
}

async function parseErrorDetail(resp, fallback) {
  try {
    const data = await resp.json();
    return data.detail || fallback;
  } catch {
    return fallback;
  }
}

function handleSessionExpired() {
  if (state.ws) {
    try {
      state.ws.close();
    } catch {}
    state.ws = null;
  }
  state.transactions = [];
  state.deletedTransactions = [];
  state.debts = [];
  state.reminders = [];
  state.subscriptions = [];
  state.subscriptionSummary = null;
  state.peruInsights = null;
  state.budgets = [];
  state.goals = [];
  state.cardsData = null;
  state.email = '';
  state.telegramLinked = false;
  if ($('tg-code-box')) $('tg-code-box').hidden = true;
  pauseLenis();
  $('app-screen').hidden = true;
  $('login-screen').hidden = false;
  $('loading-overlay').classList.add('is-hidden');
}

function setupSegmented(containerId, hiddenInputId, onChange) {
  const root = $(containerId);
  if (!root) return;
  const hidden = hiddenInputId ? $(hiddenInputId) : null;
  root.addEventListener('click', (ev) => {
    const btn = ev.target.closest('.seg-btn');
    if (!btn) return;
    root.querySelectorAll('.seg-btn').forEach((b) => b.classList.remove('active'));
    btn.classList.add('active');
    const val = btn.dataset.value ?? btn.dataset.month ?? btn.dataset.mode ?? '';
    if (hidden) hidden.value = val;
    if (onChange) onChange(val, btn);
  });
}

function setSegmentedValue(containerId, attr, val, hiddenInputId) {
  const root = $(containerId);
  if (!root) return;
  root.querySelectorAll('.seg-btn').forEach((b) => {
    b.classList.toggle('active', b.dataset[attr] === val);
  });
  if (hiddenInputId && $(hiddenInputId)) {
    $(hiddenInputId).value = val;
  }
}

function renderChartSkeletonBar(container) {
  if (!container) return;
  if (state.charts.bar) {
    try { state.charts.bar.destroy(); } catch {}
    state.charts.bar = null;
  }
  clearNode(container);
  container.appendChild(
    el('div', { className: 'sk-chart-box' }, [
      el('div', { className: 'sk-bone sk-chart-bar', style: 'height:42%;' }),
      el('div', { className: 'sk-bone sk-chart-bar', style: 'height:78%;' }),
      el('div', { className: 'sk-bone sk-chart-bar', style: 'height:58%;' }),
      el('div', { className: 'sk-bone sk-chart-bar', style: 'height:90%;' }),
      el('div', { className: 'sk-bone sk-chart-bar', style: 'height:46%;' }),
    ])
  );
}

function renderChartSkeletonWave(container) {
  if (!container) return;
  if (state.charts.line) {
    try { state.charts.line.destroy(); } catch {}
    state.charts.line = null;
  }
  clearNode(container);
  container.appendChild(
    el('div', { className: 'sk-chart-wave' }, [
      el('div', { className: 'sk-bone sk-line', style: 'width:94%; height:14px;' }),
      el('div', { className: 'sk-bone sk-line', style: 'width:76%; height:14px;' }),
      el('div', { className: 'sk-bone sk-line', style: 'width:88%; height:14px;' }),
      el('div', { className: 'sk-bone sk-line', style: 'width:66%; height:14px;' }),
    ])
  );
}

function clearModuleCardMasks() {
  document.querySelectorAll('.sk-card-mask').forEach((node) => node.remove());
}

function attachCardMask(cardEl, rows = 3) {
  if (!cardEl) return;
  const mask = el('div', { className: 'sk-card-mask', 'aria-hidden': 'true' }, [
    el('div', { className: 'sk-bone sk-line', style: 'width:48%; height:18px; margin-bottom:0.25rem;' }),
    ...Array.from({ length: rows }, (_, i) =>
      el('div', { className: 'sk-bone sk-line', style: `width:${i % 2 === 0 ? '92%' : '74%'}; height:40px; border-radius:14px;` })
    ),
  ]);
  cardEl.appendChild(mask);
}

function showModuleSkeleton(sectionId) {
  clearModuleCardMasks();
  if (sectionId === 'sec-dashboard') {
    setSummarySkeletonLoading(true, '#sec-dashboard');
    renderChartSkeletonBar($('bar-chart'));
    renderChartSkeletonWave($('line-chart'));
    renderSkeletonRows($('recent-transactions-container'), 4);
  } else if (sectionId === 'sec-transactions') {
    attachCardMask($('finance-form-card'), 4);
    renderSkeletonRows($('transactions-container'), 5);
    if (state.trashVisible) renderSkeletonRows($('deleted-container'), 2);
  } else if (sectionId === 'sec-debts') {
    document.querySelectorAll('#sec-debts .section-card').forEach((card) => attachCardMask(card, 3));
    renderSkeletonRows($('debts-container'), 3);
    renderSkeletonRows($('reminders-container'), 3);
  } else if (sectionId === 'sec-subscriptions') {
    setSummarySkeletonLoading(true, '#sec-subscriptions');
    attachCardMask(document.querySelector('#sec-subscriptions .section-card'), 4);
    renderSkeletonRows($('subscriptions-container'), 4);
  } else if (sectionId === 'sec-settings') {
    document.querySelectorAll('#sec-settings .section-card').forEach((card) => attachCardMask(card, 3));
  }
}

async function switchSection(sectionId) {
  const isDifferent = state.activeSection !== sectionId;
  state.activeSection = sectionId;

  document.querySelectorAll('.app-section').forEach((sec) => {
    sec.classList.toggle('active', sec.id === sectionId);
  });
  document.querySelectorAll('.sidebar-menu-btn').forEach((btn) => {
    const active = btn.dataset.section === sectionId;
    btn.classList.toggle('active', active);
    if (active) {
      btn.setAttribute('aria-current', 'page');
      $('page-title').textContent = btn.dataset.title || 'Finanzas';
      $('page-kicker').textContent = btn.dataset.kicker || 'Panel';
    } else {
      btn.removeAttribute('aria-current');
    }
  });
  smoothScrollTo(0, { immediate: !isDifferent });
  if (!isDifferent) return;

  const token = ++state.navToken;
  showModuleSkeleton(sectionId);
  const minDelay = new Promise((resolve) => setTimeout(resolve, 460));
  const refreshPromise = sectionId === 'sec-settings' ? refreshAuthProfile() : cargarDatos({ silentIfStaleToken: token, deferRender: true });
  await Promise.all([minDelay, refreshPromise]);
  if (token !== state.navToken) return;

  clearModuleCardMasks();
  setSummarySkeletonLoading(false);
  if (sectionId === 'sec-dashboard') {
    renderDashboard(state.lastResumen);
  } else if (sectionId === 'sec-transactions') {
    renderTransactions();
    renderTrash();
    state.peruMod?.renderBudgets();
  } else if (sectionId === 'sec-debts') {
    renderDebtsAndReminders();
  } else if (sectionId === 'sec-subscriptions') {
    renderSubscriptions();
    state.peruMod?.renderGoals();
    state.peruMod?.renderCards();
  }
  requestAnimationFrame(() => state.lenis?.resize());
}

function applySessionData(data) {
  state.authEnabled = Boolean(data.auth_enabled ?? true);
  state.username = data.display_name || data.username || 'Usuario';
  state.email = data.email || '';
  state.telegramLinked = Boolean(data.telegram_linked);
  state.aiLimit = Number(data.ai_limit ?? 25);
  state.aiUsed = Number(data.ai_used ?? 0);
  state.aiRemaining = Number(data.ai_remaining ?? 25);

  $('sidebar-user-label').textContent = state.email ? `${state.username} · ${state.email}` : `${state.username} · Go`;

  const pill = $('tg-link-status-pill');
  if (pill) {
    pill.textContent = state.telegramLinked ? 'Vinculado' : 'Sin vincular';
    pill.className = `pill-badge ${state.telegramLinked ? 'active' : 'paused'}`;
  }
  if ($('tg-unlinked-pane')) $('tg-unlinked-pane').hidden = state.telegramLinked;
  if ($('tg-linked-pane')) $('tg-linked-pane').hidden = !state.telegramLinked;
  if ($('tg-linked-desc') && state.email) {
    $('tg-linked-desc').textContent = `Conectado (${state.email}): todo lo que envíes a @MistikitoBot va directo a tu panel privado.`;
  }
  if ($('ai-quota-pill')) {
    $('ai-quota-pill').textContent = state.aiLimit > 0 ? `${state.aiUsed} / ${state.aiLimit}` : `${state.aiUsed} hoy`;
  }
  if ($('settings-user-name')) $('settings-user-name').textContent = state.username || 'Usuario';
  if ($('settings-user-email')) $('settings-user-email').textContent = state.email || 'Sin correo';
  if ($('settings-user-avatar')) {
    const initials = (state.username || 'U')
      .trim()
      .split(/\s+/)
      .slice(0, 2)
      .map((w) => w[0]?.toUpperCase() || '')
      .join('');
    $('settings-user-avatar').textContent = initials || 'U';
  }
  if ($('ai-quota-detail')) {
    $('ai-quota-detail').textContent =
      state.aiLimit > 0 ? `${Math.max(0, state.aiRemaining)} disponibles` : 'Ilimitado';
  }
  if ($('ai-quota-bar-fill')) {
    const pct = state.aiLimit > 0 ? Math.min(100, Math.round((state.aiUsed / state.aiLimit) * 100)) : 20;
    $('ai-quota-bar-fill').style.width = `${pct}%`;
  }
}

async function refreshAuthProfile() {
  try {
    const resp = await fetch('/auth/me', { credentials: 'same-origin' });
    if (!resp.ok) return;
    const data = await resp.json();
    if (data.authenticated) {
      applySessionData(data);
    }
  } catch {}
}

/* ===========================
   AUTHENTICATION
   =========================== */
async function checkAuthAndBoot() {
  try {
    const resp = await fetch('/auth/me', { credentials: 'same-origin' });
    const data = await resp.json();
    state.authEnabled = Boolean(data.auth_enabled ?? true);

    $('btn-web-logout-desktop').hidden = !state.authEnabled;
    $('btn-web-logout-mobile').hidden = !state.authEnabled;

    if (state.authEnabled && !data.authenticated) {
      $('app-screen').hidden = true;
      $('login-screen').hidden = false;
      $('loading-overlay').classList.add('is-hidden');
      $('login-email').focus();
      return;
    }
    applySessionData(data);
    await enterAuthenticatedApp();
  } catch {
    $('loading-overlay').classList.add('is-hidden');
    showToast('No se pudo conectar con el servidor.', 'error');
  }
}

function renderSkeletonRows(container, count = 3) {
  if (!container) return;
  clearNode(container);
  for (let i = 0; i < count; i++) {
    const wTitle = i % 2 === 0 ? '58%' : '46%';
    const wMeta = i % 2 === 0 ? '36%' : '29%';
    container.appendChild(
      el('div', { className: 'sk-row' }, [
        el('div', { className: 'sk-row-left' }, [
          el('div', { className: 'sk-bone sk-avatar' }),
          el('div', { className: 'sk-text-col' }, [
            el('div', { className: 'sk-bone sk-line', style: `width:${wTitle};` }),
            el('div', { className: 'sk-bone sk-line', style: `width:${wMeta};` }),
          ]),
        ]),
        el('div', { className: 'sk-bone sk-line', style: 'width:70px; height:16px;' }),
      ])
    );
  }
}

function setSummarySkeletonLoading(isLoading, scopeSelector = '') {
  const sel = scopeSelector ? `${scopeSelector} .summary-card` : '.summary-card';
  document.querySelectorAll(sel).forEach((card) => {
    card.classList.toggle('is-loading', Boolean(isLoading));
  });
}

async function enterAuthenticatedApp() {
  $('login-screen').hidden = true;
  $('app-screen').hidden = false;
  resetDefaultDates();
  await cargarDatos();
  $('loading-overlay').classList.add('is-hidden');
  initLenis();
  resumeLenis();
  initWebSocket();
}

function resetDefaultDates() {
  const hoy = fechaHoyLima();
  if (!$('fecha').value) $('fecha').value = hoy;
  if (!$('quick-fecha').value) $('quick-fecha').value = hoy;
  if (!$('rem-fecha').value) $('rem-fecha').value = hoy;
  if (!$('subscription-start-date').value) $('subscription-start-date').value = hoy;
  if (!$('subscription-next-due').value) $('subscription-next-due').value = hoy;
}

/* ===========================
   WEBSOCKET REAL-TIME SYNC
   =========================== */
function updateWsBadge(status) {
  const pill = $('ws-status');
  const txt = $('ws-status-text');
  pill.classList.remove('connected', 'disconnected');
  if (status === 'connected') {
    pill.classList.add('connected');
    txt.textContent = 'En vivo';
    pill.setAttribute('aria-label', 'Conectado en tiempo real');
  } else if (status === 'disconnected') {
    pill.classList.add('disconnected');
    txt.textContent = 'Sin conexión';
    pill.setAttribute('aria-label', 'Desconectado, reintentando');
  } else {
    txt.textContent = 'Conectando';
    pill.setAttribute('aria-label', 'Conectando al servidor');
  }
}

function initWebSocket() {
  if (state.ws) {
    try {
      state.ws.close();
    } catch {}
  }
  updateWsBadge('connecting');
  const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
  const ws = new WebSocket(`${proto}//${location.host}/ws`);
  state.ws = ws;

  ws.onopen = () => {
    state.wsReconnectDelay = 1500;
    updateWsBadge('connected');
  };

  ws.onmessage = (event) => {
    try {
      const msg = JSON.parse(event.data);
      if (msg.event === 'account_deleted') {
        handleSessionExpired();
        showToast('Tu cuenta y datos fueron eliminados definitivamente.', 'info');
      } else if (msg.event === 'account_updated') {
        refreshAuthProfile();
        showToast(msg.data?.telegram_linked ? '¡@MistikitoBot vinculado con éxito!' : 'Telegram desvinculado.', 'info');
      } else if (
        msg.event === 'transactions_updated' ||
        msg.event === 'deleted_transactions_updated' ||
        msg.event === 'debts_updated' ||
        msg.event === 'reminders_updated' ||
        msg.event === 'subscriptions_updated' ||
        msg.event === 'budgets_updated' ||
        msg.event === 'goals_updated' ||
        msg.event === 'cards_updated'
      ) {
        cargarDatos();
      }
    } catch {}
  };

  ws.onclose = (ev) => {
    if (ev.code === 1008) {
      handleSessionExpired();
      return;
    }
    updateWsBadge('disconnected');
    const delay = state.wsReconnectDelay;
    state.wsReconnectDelay = Math.min(15000, Math.round(state.wsReconnectDelay * 1.5));
    setTimeout(() => {
      if (!$('app-screen').hidden) initWebSocket();
    }, delay);
  };
}

/* ===========================
   DATA LOADING & DASHBOARD
   =========================== */
async function cargarDatos(opts = {}) {
  try {
    const scopeParam = encodeURIComponent(state.monthScope || 'all');
    const [txResp, resResp, debtsResp, remResp, subsResp, subSumResp, delResp, insResp, budResp, goalsResp, cardsResp] = await Promise.all([
      apiFetch('/transacciones?limit=500'),
      apiFetch('/resumen'),
      apiFetch('/deudas'),
      apiFetch('/recordatorios'),
      apiFetch('/suscripciones'),
      apiFetch('/suscripciones/resumen'),
      apiFetch('/transacciones/eliminadas?limit=200'),
      apiFetch(`/insights/peru?scope=${scopeParam}`),
      apiFetch('/presupuestos'),
      apiFetch('/metas'),
      apiFetch('/tarjetas'),
    ]);

    if (opts.silentIfStaleToken !== undefined && opts.silentIfStaleToken !== state.navToken) {
      return;
    }

    state.transactions = txResp.ok ? await txResp.json() : [];
    const resumenGlobal = resResp.ok ? await resResp.json() : { total_ingresos: 0, total_egresos: 0, balance_neto: 0 };
    state.lastResumen = resumenGlobal;
    state.debts = debtsResp.ok ? await debtsResp.json() : [];
    state.reminders = remResp.ok ? await remResp.json() : [];
    state.subscriptions = subsResp.ok ? await subsResp.json() : [];
    state.subscriptionSummary = subSumResp.ok ? await subSumResp.json() : null;
    state.deletedTransactions = delResp.ok ? await delResp.json() : [];
    state.peruInsights = insResp.ok ? await insResp.json() : null;
    state.budgets = budResp.ok ? await budResp.json() : [];
    state.goals = goalsResp.ok ? await goalsResp.json() : [];
    state.cardsData = cardsResp.ok ? await cardsResp.json() : null;

    if (opts.deferRender) {
      return resumenGlobal;
    }

    setSummarySkeletonLoading(false);
    renderDashboard(resumenGlobal);
    renderTransactions();
    renderTrash();
    state.peruMod?.renderBudgets();
    renderDebtsAndReminders();
    renderSubscriptions();
    state.peruMod?.renderGoals();
    state.peruMod?.renderCards();
    requestAnimationFrame(() => state.lenis?.resize());
  } catch (err) {
    if (err.message !== 'Sesión expirada.') {
      console.error('Error cargando datos:', err);
    }
  } finally {
    if (!opts.deferRender && (opts.silentIfStaleToken === undefined || opts.silentIfStaleToken === state.navToken)) {
      setSummarySkeletonLoading(false);
    }
  }
}

function getScopedTransactions() {
  const hoyStr = fechaHoyLima();
  const [yr, mo, dy] = hoyStr.split('-').map(Number);
  const thisMonthPrefix = `${yr}-${String(mo).padStart(2, '0')}`;
  const prevDate = new Date(yr, mo - 2, 1);
  const lastMonthPrefix = `${prevDate.getFullYear()}-${String(prevDate.getMonth() + 1).padStart(2, '0')}`;

  if (state.monthScope === 'week') {
    const nowLocal = new Date(yr, mo - 1, dy);
    const wd = nowLocal.getDay() === 0 ? 7 : nowLocal.getDay();
    const mon = new Date(yr, mo - 1, dy - (wd - 1));
    const sun = new Date(mon.getFullYear(), mon.getMonth(), mon.getDate() + 6);
    const fmt = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    const s = fmt(mon);
    const e = fmt(sun);
    return state.transactions.filter((t) => String(t.fecha || '') >= s && String(t.fecha || '') <= e);
  }
  if (state.monthScope === 'quincena') {
    const startDay = dy <= 15 ? 1 : 16;
    const endDay = dy <= 15 ? 15 : new Date(yr, mo, 0).getDate();
    const s = `${thisMonthPrefix}-${String(startDay).padStart(2, '0')}`;
    const e = `${thisMonthPrefix}-${String(endDay).padStart(2, '0')}`;
    return state.transactions.filter((t) => String(t.fecha || '') >= s && String(t.fecha || '') <= e);
  }
  if (state.monthScope === 'this_month') {
    return state.transactions.filter((t) => String(t.fecha || '').startsWith(thisMonthPrefix));
  }
  if (state.monthScope === 'last_month') {
    return state.transactions.filter((t) => String(t.fecha || '').startsWith(lastMonthPrefix));
  }
  return state.transactions;
}

function renderDashboard(resumenGlobal) {
  const scoped = getScopedTransactions();
  let ingresos = 0;
  let egresos = 0;
  let balance = 0;

  if (state.monthScope === 'all' && resumenGlobal && state.transactions.length < 500) {
    ingresos = Number(resumenGlobal.total_ingresos || 0);
    egresos = Number(resumenGlobal.total_egresos || 0);
    balance = Number(resumenGlobal.balance_neto || 0);
  } else {
    for (const tx of scoped) {
      const m = Number(tx.monto || 0);
      if (tx.tipo === 'ingreso') ingresos += m;
      else egresos += m;
    }
    balance = ingresos - egresos;
  }

  if (state.monthScope === 'all' && resumenGlobal) {
    ingresos = Number(resumenGlobal.total_ingresos ?? ingresos);
    egresos = Number(resumenGlobal.total_egresos ?? egresos);
    balance = Number(resumenGlobal.balance_neto ?? balance);
  }

  const balEl = $('sum-balance');
  balEl.textContent = fmtMoney(balance, 'PEN');
  balEl.classList.remove('positive', 'negative');
  if (balance > 0) balEl.classList.add('positive');
  else if (balance < 0) balEl.classList.add('negative');

  $('sum-ingresos').textContent = fmtMoney(ingresos, 'PEN');
  $('sum-egresos').textContent = fmtMoney(egresos, 'PEN');
  const scopeLabels = {
    all: 'Saldo consolidado histórico',
    week: 'Balance de esta semana',
    quincena: 'Balance de esta quincena',
    this_month: 'Balance del mes actual',
    last_month: 'Balance del mes anterior',
  };
  $('sum-balance-sub').textContent = scopeLabels[state.monthScope] || 'Saldo consolidado';

  state.peruMod?.renderPeruInsights();
  renderAlerts();
  renderCharts();
  renderRecentPreview(scoped.slice(0, 6));
}

function renderAlerts() {
  const box = $('alert-container');
  clearNode(box);
  const hoy = fechaHoyLima();

  const dueSubs = state.subscriptions.filter((s) => s.status === 'active' && String(s.next_due || '') <= hoy);
  for (const s of dueSubs) {
    box.appendChild(
      el('div', { className: 'alert-banner' }, [
        el('i', { className: 'fa-solid fa-arrows-rotate', style: 'margin-top:2px;' }),
        el('div', {}, [
          el('strong', { textContent: `${s.service_name}: ` }),
          el('span', { textContent: `cobro pendiente (${fmtMoney(s.amount, s.currency)}) programado el ${s.next_due}.` }),
        ]),
      ])
    );
  }

  const dueReminders = state.reminders.filter((r) => String(r.fecha || '') <= hoy);
  for (const r of dueReminders) {
    box.appendChild(
      el('div', { className: 'alert-banner' }, [
        el('i', { className: 'fa-solid fa-bell', style: 'margin-top:2px;' }),
        el('div', {}, [
          el('strong', { textContent: `${r.titulo}: ` }),
          el('span', { textContent: `vence el ${r.fecha}${r.descripcion ? ` — ${r.descripcion}` : ''}.` }),
        ]),
      ])
    );
  }

  if (state.peruInsights?.fx_risk_warning) {
    box.appendChild(
      el('div', { className: 'alert-banner' }, [
        el('i', { className: 'fa-solid fa-dollar-sign', style: 'margin-top:2px;' }),
        el('div', {}, [
          el('strong', { textContent: 'Riesgo cambiario USD/PEN: ' }),
          el('span', { textContent: state.peruInsights.fx_risk_warning }),
        ]),
      ])
    );
  }

  for (const b of (state.budgets || []).filter((x) => x.estado === 'exceeded' || x.estado === 'warning')) {
    box.appendChild(
      el('div', { className: 'alert-banner' }, [
        el('i', { className: 'fa-solid fa-gauge-high', style: 'margin-top:2px;' }),
        el('div', {}, [
          el('strong', { textContent: `Tope ${b.categoria} (${Math.round(b.porcentaje)}%): ` }),
          el('span', { textContent: `${fmtMoney(b.gastado, 'PEN')} de ${fmtMoney(b.monto_limite, 'PEN')} (${b.periodo_label || b.periodo}).` }),
        ]),
      ])
    );
  }

  for (const c of (state.cardsData?.tarjetas || []).filter((x) => Number(x.dias_para_pago) <= 3)) {
    box.appendChild(
      el('div', { className: 'alert-banner' }, [
        el('i', { className: 'fa-solid fa-credit-card', style: 'margin-top:2px;' }),
        el('div', {}, [
          el('strong', { textContent: `Tarjeta ${c.nombre}: ` }),
          el('span', { textContent: `pago límite el ${c.proximo_pago} (en ${c.dias_para_pago} día/s).` }),
        ]),
      ])
    );
  }
}

function renderCharts() {
  if (typeof ApexCharts === 'undefined') return;
  const scoped = getScopedTransactions();

  // 1. Gastos por categoría (bar)
  const catTotals = {};
  for (const tx of scoped) {
    if (tx.tipo !== 'egreso') continue;
    const cat = tx.categoria || 'Otros';
    catTotals[cat] = (catTotals[cat] || 0) + Number(tx.monto || 0);
  }
  const cats = Object.keys(catTotals);
  const vals = cats.map((c) => Number(catTotals[c].toFixed(2)));

  const barTarget = $('bar-chart');
  if (cats.length === 0) {
    if (state.charts.bar) {
      state.charts.bar.destroy();
      state.charts.bar = null;
    }
    clearNode(barTarget);
    barTarget.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-chart-column' }),
        el('span', { textContent: 'Sin egresos en este periodo.' }),
      ])
    );
  } else {
    if (state.charts.bar) state.charts.bar.destroy();
    clearNode(barTarget);
    state.charts.bar = new ApexCharts(barTarget, {
      chart: {
        type: 'bar',
        height: 270,
        toolbar: { show: false },
        background: 'transparent',
        fontFamily: 'inherit',
      },
      theme: { mode: 'dark' },
      colors: ['#8b5cf6'],
      plotOptions: {
        bar: { borderRadius: 8, columnWidth: '48%' },
      },
      dataLabels: { enabled: false },
      grid: { borderColor: 'rgba(255,255,255,0.07)' },
      xaxis: { categories: cats, labels: { style: { colors: '#94a3b8' } } },
      yaxis: { labels: { style: { colors: '#94a3b8' }, formatter: (v) => `S/ ${Math.round(v)}` } },
      series: [{ name: 'Egresos (S/)', data: vals }],
      tooltip: { theme: 'dark', y: { formatter: (v) => fmtMoney(v, 'PEN') } },
    });
    state.charts.bar.render();
  }

  // 2. Evolución diaria (area)
  const byDay = {};
  for (const tx of scoped) {
    const d = tx.fecha || '';
    if (!d) continue;
    if (!byDay[d]) byDay[d] = { ingreso: 0, egreso: 0 };
    if (tx.tipo === 'ingreso') byDay[d].ingreso += Number(tx.monto || 0);
    else byDay[d].egreso += Number(tx.monto || 0);
  }
  const days = Object.keys(byDay).sort();
  const lineTarget = $('line-chart');
  if (days.length === 0) {
    if (state.charts.line) {
      state.charts.line.destroy();
      state.charts.line = null;
    }
    clearNode(lineTarget);
    lineTarget.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-wave-square' }),
        el('span', { textContent: 'Aún no hay movimientos para graficar.' }),
      ])
    );
  } else {
    if (state.charts.line) state.charts.line.destroy();
    clearNode(lineTarget);
    state.charts.line = new ApexCharts(lineTarget, {
      chart: {
        type: 'area',
        height: 270,
        toolbar: { show: false },
        background: 'transparent',
        fontFamily: 'inherit',
      },
      theme: { mode: 'dark' },
      colors: ['#30d158', '#ff453a'],
      stroke: { curve: 'smooth', width: 2.5 },
      fill: { type: 'gradient', gradient: { opacityFrom: 0.32, opacityTo: 0.02 } },
      dataLabels: { enabled: false },
      grid: { borderColor: 'rgba(255,255,255,0.07)' },
      xaxis: { categories: days.map((d) => d.slice(5)), labels: { style: { colors: '#94a3b8' } } },
      yaxis: { labels: { style: { colors: '#94a3b8' }, formatter: (v) => `S/ ${Math.round(v)}` } },
      series: [
        { name: 'Ingresos', data: days.map((d) => Number(byDay[d].ingreso.toFixed(2))) },
        { name: 'Egresos', data: days.map((d) => Number(byDay[d].egreso.toFixed(2))) },
      ],
      tooltip: { theme: 'dark', y: { formatter: (v) => fmtMoney(v, 'PEN') } },
    });
    state.charts.line.render();
  }
}

function buildTransactionRow(tx, compact = false) {
  const isIngreso = tx.tipo === 'ingreso';
  const iconCls = CATEGORY_ICONS[tx.categoria] || 'fa-receipt';
  const desc = tx.descripcion || tx.categoria || 'Movimiento';
  const sign = isIngreso ? '+' : '-';

  const actions = [];
  if (!compact) {
    actions.push(
      el('button', {
        type: 'button',
        className: 'icon-action-btn',
        title: 'Editar',
        'aria-label': 'Editar movimiento',
        onClick: () => startEditTransaction(tx),
      }, el('i', { className: 'fa-solid fa-pen' }))
    );
    actions.push(
      el('button', {
        type: 'button',
        className: 'icon-action-btn danger',
        title: 'Mover a papelera',
        'aria-label': 'Eliminar movimiento',
        onClick: () => deleteTransaction(tx.id),
      }, el('i', { className: 'fa-solid fa-trash' }))
    );
  }

  return el('article', { className: 'list-row row-enter' }, [
    el('div', { className: 'list-row-left' }, [
      el('div', { className: `cat-avatar ${tx.tipo}` }, el('i', { className: `fa-solid ${iconCls}` })),
      el('div', { className: 'row-text' }, [
        el('div', { className: 'row-title', textContent: desc }),
        el('div', { className: 'row-meta' }, [
          el('span', { textContent: tx.categoria || 'Otros' }),
          el('span', { textContent: '•' }),
          el('span', { className: `mp-badge ${mpBadgeClass(tx.medio_pago)}`, textContent: tx.medio_pago || 'Efectivo' }),
          el('span', { textContent: '•' }),
          el('span', { className: 'tabular', textContent: tx.fecha || '' }),
          tx.moneda && tx.moneda !== 'PEN' ? el('span', { className: 'pill-badge soon', textContent: tx.moneda }) : null,
        ]),
      ]),
    ]),
    el('div', { className: 'row-right' }, [
      el('div', { className: `tx-amount tabular ${tx.tipo}`, textContent: `${sign}${fmtMoney(tx.monto, 'PEN')}` }),
      ...actions,
    ]),
  ]);
}

function renderRecentPreview(items) {
  const container = $('recent-transactions-container');
  clearNode(container);
  if (!items || items.length === 0) {
    container.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-receipt' }),
        el('span', { textContent: 'Aún no hay movimientos registrados.' }),
      ])
    );
    return;
  }
  for (const tx of items) {
    container.appendChild(buildTransactionRow(tx, true));
  }
}

/* ===========================
   TRANSACTIONS & TRASH
   =========================== */
function getFilteredTransactions() {
  const q = $('search-q').value.trim().toLowerCase();
  const tipo = $('filter-tipo').value;
  const cat = $('filter-cat').value;
  const medio = $('filter-medio')?.value || '';
  const mon = $('filter-moneda').value;

  return state.transactions.filter((tx) => {
    if (tipo && tx.tipo !== tipo) return false;
    if (cat && tx.categoria !== cat) return false;
    if (medio && (tx.medio_pago || 'Efectivo') !== medio) return false;
    if (mon && String(tx.moneda || 'PEN').toUpperCase() !== mon) return false;
    if (q) {
      const hay = `${tx.descripcion || ''} ${tx.categoria || ''} ${tx.medio_pago || ''} ${tx.fecha || ''} ${tx.monto || ''}`.toLowerCase();
      if (!hay.includes(q)) return false;
    }
    return true;
  });
}

function renderTransactions() {
  const list = getFilteredTransactions();
  const container = $('transactions-container');
  clearNode(container);
  if (list.length === 0) {
    container.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-filter-circle-xmark' }),
        el('span', { textContent: 'No hay movimientos con los filtros seleccionados.' }),
      ])
    );
    return;
  }
  for (const tx of list) {
    container.appendChild(buildTransactionRow(tx, false));
  }
}

function startEditTransaction(tx) {
  state.editTransactionId = tx.id;
  switchSection('sec-transactions');
  setSegmentedValue('tx-create-mode-seg', 'mode', 'manual', null);
  $('finance-form').hidden = false;
  $('tx-scan-pane').hidden = true;
  $('form-title').textContent = 'Editar Transacción';
  $('btn-tx-submit-label').textContent = 'Actualizar movimiento';
  $('btn-tx-cancel-edit').hidden = false;

  setSegmentedValue('tx-type-seg', 'value', tx.tipo, 'tipo');
  setMpChips('main-mp-chips', 'medio-pago', tx.medio_pago || 'Efectivo');
  $('monto').value = Number(tx.monto || 0).toFixed(2);
  $('moneda').value = 'PEN';
  $('categoria').value = tx.categoria || 'Otros';
  $('fecha').value = tx.fecha || fechaHoyLima();
  $('descripcion').value = tx.descripcion || '';
  smoothScrollTo($('finance-form-card'), { offset: -92 });
}

function cancelEditTransaction() {
  state.editTransactionId = null;
  $('finance-form').reset();
  setSegmentedValue('tx-type-seg', 'value', 'egreso', 'tipo');
  setMpChips('main-mp-chips', 'medio-pago', 'Yape');
  $('moneda').value = 'PEN';
  $('categoria').value = 'Comida';
  $('fecha').value = fechaHoyLima();
  $('form-title').textContent = 'Nueva Transacción';
  $('btn-tx-submit-label').textContent = 'Guardar movimiento';
  $('btn-tx-cancel-edit').hidden = true;
}

async function deleteTransaction(id) {
  try {
    const resp = await apiFetch(`/transacciones/${encodeURIComponent(id)}`, { method: 'DELETE' });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo eliminar el movimiento.'), 'error');
      return;
    }
    showToast('Movido a la papelera.', 'info');
    await cargarDatos();
  } catch {
    showToast('Error al eliminar.', 'error');
  }
}

function renderTrash() {
  const container = $('deleted-container');
  clearNode(container);
  $('btn-toggle-trash').textContent = state.trashVisible
    ? `Ocultar papelera (${state.deletedTransactions.length})`
    : `Ver papelera (${state.deletedTransactions.length})`;

  if (state.deletedTransactions.length === 0) {
    container.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-sparkles' }),
        el('span', { textContent: 'La papelera está vacía.' }),
      ])
    );
    return;
  }

  for (const tx of state.deletedTransactions) {
    container.appendChild(
      el('article', { className: 'list-row' }, [
        el('div', { className: 'list-row-left' }, [
          el('div', { className: `cat-avatar ${tx.tipo}` }, el('i', { className: 'fa-solid fa-trash-can' })),
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title', textContent: tx.descripcion || tx.categoria || 'Eliminado' }),
            el('div', { className: 'row-meta', textContent: `${tx.categoria} • ${tx.fecha}` }),
          ]),
        ]),
        el('div', { className: 'row-right' }, [
          el('span', { className: `tx-amount tabular ${tx.tipo}`, textContent: fmtMoney(tx.monto, 'PEN') }),
          el('button', {
            type: 'button',
            className: 'btn btn-secondary btn-sm',
            onClick: () => restoreTransaction(tx.id),
          }, [el('i', { className: 'fa-solid fa-rotate-left' }), 'Restaurar']),
        ]),
      ])
    );
  }
}

async function restoreTransaction(id) {
  try {
    const resp = await apiFetch(`/transacciones/eliminadas/${encodeURIComponent(id)}/restaurar`, { method: 'POST' });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo restaurar.'), 'error');
      return;
    }
    showToast('Movimiento restaurado.', 'success');
    await cargarDatos();
  } catch {
    showToast('Error al restaurar.', 'error');
  }
}

function downloadExport(formato) {
  const params = new URLSearchParams({ formato });
  const q = $('search-q').value.trim();
  const tipo = $('filter-tipo').value;
  const cat = $('filter-cat').value;
  const mon = $('filter-moneda').value;
  if (q) params.set('q', q);
  if (tipo) params.set('tipo', tipo);
  if (cat) params.set('categoria', cat);
  if (mon) params.set('moneda', mon);
  window.location.href = `/transacciones/exportar?${params.toString()}`;
}

/* ===========================
   DEBTS & REMINDERS
   =========================== */
function renderDebtsAndReminders() {
  state.peruMod?.renderDebtsPro();

  const rBox = $('reminders-container');
  clearNode(rBox);
  if (state.reminders.length === 0) {
    rBox.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-bell-slash' }),
        el('span', { textContent: 'Sin recordatorios activos.' }),
      ])
    );
  } else {
    for (const rem of state.reminders) {
      rBox.appendChild(
        el('article', { className: 'list-row' }, [
          el('div', { className: 'list-row-left' }, [
            el('div', { className: 'cat-avatar info' }, el('i', { className: 'fa-solid fa-bell' })),
            el('div', { className: 'row-text' }, [
              el('div', { className: 'row-title', textContent: rem.titulo }),
              el('div', { className: 'row-meta' }, [
                el('span', { className: 'tabular', textContent: rem.fecha }),
                rem.descripcion ? el('span', { textContent: `• ${rem.descripcion}` }) : null,
              ]),
            ]),
          ]),
          el('button', {
            type: 'button',
            className: 'icon-action-btn success',
            title: 'Marcar completado',
            'aria-label': 'Completar recordatorio',
            onClick: async () => {
              const r = await apiFetch(`/recordatorios/${encodeURIComponent(rem.id)}`, { method: 'DELETE' });
              if (r.ok) {
                showToast('Recordatorio completado.', 'success');
                cargarDatos();
              }
            },
          }, el('i', { className: 'fa-solid fa-check' })),
        ])
      );
    }
  }
}

/* ===========================
   SUBSCRIPTIONS
   =========================== */
function formatFrequency(interval, unit) {
  const n = Number(interval || 1);
  const pair = UNIT_LABELS[unit] || ['mes', 'meses'];
  return n === 1 ? `Cada ${pair[0]}` : `Cada ${n} ${pair[1]}`;
}

function renderSubscriptions() {
  const sum = state.subscriptionSummary;
  if (sum) {
    $('subscriptions-active-count').textContent = String(sum.active_count ?? 0);
    $('subscriptions-monthly-total').textContent = formatTotalsMap(sum.monthly_totals);
    $('subscriptions-annual-total').textContent = formatTotalsMap(sum.annual_totals);
    $('subscriptions-upcoming-count').textContent = `${sum.upcoming_7_days ?? 0} / ${sum.upcoming_30_days ?? 0}`;
  }

  const filter = $('subscription-status-filter').value;
  const list = state.subscriptions.filter((s) => filter === 'all' || s.status === filter);
  const container = $('subscriptions-container');
  clearNode(container);

  if (list.length === 0) {
    container.appendChild(
      el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-arrows-rotate' }),
        el('span', { textContent: 'No hay suscripciones en esta vista.' }),
      ])
    );
    return;
  }

  const hoy = fechaHoyLima();
  for (const s of list) {
    const isActive = s.status === 'active';
    const isOverdue = isActive && String(s.next_due || '') < hoy;
    const statusMap = {
      active: { label: isOverdue ? 'Atrasada' : 'Activa', cls: isOverdue ? 'overdue' : 'active' },
      paused: { label: 'Pausada', cls: 'paused' },
      cancelled: { label: 'Cancelada', cls: 'cancelled' },
    };
    const st = statusMap[s.status] || statusMap.cancelled;

    const actionButtons = [];
    if (isActive) {
      actionButtons.push(
        el('button', {
          type: 'button',
          className: 'btn btn-sm',
          onClick: () => paySubscription(s),
        }, [el('i', { className: 'fa-solid fa-check' }), 'Ya pagué'])
      );
    }
    if (s.status !== 'cancelled') {
      actionButtons.push(
        el('button', {
          type: 'button',
          className: 'btn btn-secondary btn-sm',
          onClick: () => changeSubscriptionStatus(s.id, isActive ? 'paused' : 'active'),
        }, isActive ? 'Pausar' : 'Reanudar')
      );
      actionButtons.push(
        el('button', {
          type: 'button',
          className: 'btn btn-secondary btn-sm',
          onClick: () => startEditSubscription(s),
        }, [el('i', { className: 'fa-solid fa-pen' }), 'Editar'])
      );
    }
    actionButtons.push(
      el('button', {
        type: 'button',
        className: 'btn btn-secondary btn-sm',
        onClick: () => loadSubscriptionHistory(s),
      }, 'Historial')
    );
    if (s.status !== 'cancelled') {
      actionButtons.push(
        el('button', {
          type: 'button',
          className: 'icon-action-btn danger',
          title: 'Cancelar suscripción',
          'aria-label': 'Cancelar suscripción',
          onClick: () => changeSubscriptionStatus(s.id, 'cancelled'),
        }, el('i', { className: 'fa-solid fa-ban' }))
      );
    }

    container.appendChild(
      el('article', { className: 'list-row sub-card' }, [
        el('div', { className: 'sub-card-top' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title' }, [
              document.createTextNode(`${s.service_name}${s.plan_name ? ` · ${s.plan_name}` : ''} `),
              el('span', { className: `pill-badge ${st.cls}`, textContent: st.label }),
            ]),
            el('div', { className: 'row-meta' }, [
              el('span', { textContent: formatFrequency(s.billing_interval, s.billing_unit) }),
              el('span', { textContent: '•' }),
              el('span', { className: 'tabular', textContent: `Próximo cobro: ${s.next_due}` }),
              el('span', { textContent: '•' }),
              el('span', { textContent: s.category || 'Entretenimiento' }),
            ]),
            s.notes ? el('div', { className: 'row-meta', textContent: s.notes }) : null,
          ]),
          el('div', { className: 'tx-amount tabular', textContent: fmtMoney(s.amount, s.currency) }),
        ]),
        el('div', { className: 'sub-card-actions' }, actionButtons),
      ])
    );
  }
}

async function paySubscription(sub) {
  try {
    const resp = await apiFetch(`/suscripciones/${encodeURIComponent(sub.id)}/pagar`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ cycle_due_date: sub.next_due }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo registrar el pago.'), 'error');
      return;
    }
    const res = await resp.json();
    if (res.status === 'already_paid') {
      showToast('Este ciclo ya estaba registrado como pagado.', 'warning');
    } else {
      showToast(`Pago registrado para ${sub.service_name}.`, 'success');
    }
    await cargarDatos();
    if (state.selectedSubHistoryId === sub.id) {
      await loadSubscriptionHistory(sub);
    }
  } catch {
    showToast('Error de red registrando pago.', 'error');
  }
}

async function changeSubscriptionStatus(id, status) {
  try {
    const resp = await apiFetch(`/suscripciones/${encodeURIComponent(id)}/estado`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ status }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo actualizar el estado.'), 'error');
      return;
    }
    showToast('Suscripción actualizada.', 'success');
    await cargarDatos();
  } catch {
    showToast('Error actualizando estado.', 'error');
  }
}

function startEditSubscription(s) {
  state.editSubscriptionId = s.id;
  $('subscription-id').value = s.id;
  $('subscription-form-title').textContent = `Editar ${s.service_name}`;
  $('subscription-service').value = s.service_name || '';
  $('subscription-plan').value = s.plan_name || '';
  $('subscription-amount').value = Number(s.amount || 0).toFixed(2);
  $('subscription-currency').value = s.currency || 'PEN';
  const freq = `${s.billing_unit}:${s.billing_interval}`;
  const freqEl = $('subscription-frequency');
  if ([...freqEl.options].some((o) => o.value === freq)) {
    freqEl.value = freq;
  }
  $('subscription-start-date').value = s.start_date || fechaHoyLima();
  $('subscription-next-due').value = s.next_due || fechaHoyLima();
  $('subscription-category').value = s.category || 'Entretenimiento';
  $('subscription-reminder-days').value = String(s.reminder_days_before ?? 3);
  $('subscription-notes').value = s.notes || '';
  $('subscription-cancel-edit').hidden = false;
  $('subscription-service').focus();
}

function cancelEditSubscription() {
  state.editSubscriptionId = null;
  $('subscription-id').value = '';
  $('subscription-form').reset();
  $('subscription-form-title').textContent = 'Agregar suscripción';
  $('subscription-currency').value = 'PEN';
  $('subscription-frequency').value = 'month:1';
  $('subscription-category').value = 'Entretenimiento';
  $('subscription-reminder-days').value = '3';
  const hoy = fechaHoyLima();
  $('subscription-start-date').value = hoy;
  $('subscription-next-due').value = hoy;
  $('subscription-cancel-edit').hidden = true;
}

async function loadSubscriptionHistory(sub) {
  state.selectedSubHistoryId = sub.id;
  $('subscription-payment-history-hint').textContent = `Mostrando renovaciones de ${sub.service_name}`;
  const box = $('subscription-payments-container');
  renderSkeletonRows(box, 3);
  try {
    const resp = await apiFetch(`/suscripciones/${encodeURIComponent(sub.id)}/pagos?limit=50`);
    const rows = resp.ok ? await resp.json() : [];
    clearNode(box);
    if (rows.length === 0) {
      box.appendChild(
        el('div', { className: 'empty-state' }, [
          el('i', { className: 'fa-solid fa-clock-rotate-left' }),
          el('span', { textContent: 'Aún no se han registrado pagos de esta suscripción.' }),
        ])
      );
      return;
    }
    for (const p of rows) {
      box.appendChild(
        el('article', { className: 'list-row' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title', textContent: `Ciclo ${p.cycle_due_date}` }),
            el('div', { className: 'row-meta tabular', textContent: `Pagado el ${p.paid_date} • S/ ${Number(p.amount_pen || 0).toFixed(2)}` }),
          ]),
          el('div', { className: 'tx-amount tabular', textContent: fmtMoney(p.amount_original, p.currency_original) }),
        ])
      );
    }
  } catch {
    showToast('Error cargando historial.', 'error');
  }
}

/* ===========================
   RECEIPT / PDF AI SCANNER
   =========================== */
async function uploadReceiptFile(file, isSheet = false) {
  if (!file) return;
  const contentEl = $(isSheet ? 'sheet-drop-content' : 'drop-zone-content');
  const loadingEl = $(isSheet ? 'sheet-drop-loading' : 'drop-zone-loading');
  contentEl.hidden = true;
  loadingEl.hidden = false;

  try {
    const formData = new FormData();
    formData.append('file', file);
    const resp = await apiFetch('/transacciones/escanear-recibo', {
      method: 'POST',
      body: formData,
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No pude analizar el comprobante.'), 'error');
      return;
    }
    const res = await resp.json();
    const tx = res.transaccion || res;
    const dupWarn = res.duplicate_warning || res.advertencia_duplicado;
    if (dupWarn) {
      showToast(dupWarn, 'warning');
    } else {
      showToast(`Registrado: ${tx.categoria || 'Movimiento'} · ${tx.medio_pago || 'Yape'} (${fmtMoney(tx.monto, 'PEN')})`, 'success');
    }
    if (res.budget_alert) {
      showToast(res.budget_alert.replace(/\*/g, ''), 'warning');
    }
    await Promise.all([cargarDatos(), refreshAuthProfile()]);
    if (isSheet) closeQuickSheet();
  } catch {
    showToast('Error subiendo comprobante.', 'error');
  } finally {
    contentEl.hidden = false;
    loadingEl.hidden = true;
    $(isSheet ? 'sheet-receipt-file' : 'receipt-file').value = '';
  }
}

function bindDropZone(zoneId, inputId, isSheet) {
  const zone = $(zoneId);
  const input = $(inputId);
  if (!zone || !input) return;

  zone.addEventListener('click', () => input.click());
  zone.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter' || ev.key === ' ') {
      ev.preventDefault();
      input.click();
    }
  });
  zone.addEventListener('dragover', (ev) => {
    ev.preventDefault();
    zone.classList.add('dragover');
  });
  zone.addEventListener('dragleave', () => zone.classList.remove('dragover'));
  zone.addEventListener('drop', (ev) => {
    ev.preventDefault();
    zone.classList.remove('dragover');
    const file = ev.dataTransfer?.files?.[0];
    if (file) uploadReceiptFile(file, isSheet);
  });
  input.addEventListener('change', () => {
    const file = input.files?.[0];
    if (file) uploadReceiptFile(file, isSheet);
  });
}

/* ===========================
   iOS QUICK SHEET MODAL
   =========================== */
function openQuickSheet() {
  const backdrop = $('quick-sheet-backdrop');
  $('quick-fecha').value = fechaHoyLima();
  pauseLenis();
  document.body.style.overflow = 'hidden';
  backdrop.hidden = false;
  requestAnimationFrame(() => backdrop.classList.add('is-open'));
}

function closeQuickSheet() {
  const backdrop = $('quick-sheet-backdrop');
  backdrop.classList.remove('is-open');
  setTimeout(() => {
    backdrop.hidden = true;
    document.body.style.overflow = '';
    resumeLenis();
  }, 260);
}

function openActionSheet(title, bodyNode) {
  const backdrop = $('action-sheet-backdrop');
  if (!backdrop) return;
  $('action-sheet-title').textContent = title || 'Acción rápida';
  const body = $('action-sheet-body');
  clearNode(body);
  if (bodyNode) body.appendChild(bodyNode);
  pauseLenis();
  document.body.style.overflow = 'hidden';
  backdrop.hidden = false;
  requestAnimationFrame(() => backdrop.classList.add('is-open'));
}

function closeActionSheet() {
  const backdrop = $('action-sheet-backdrop');
  if (!backdrop) return;
  backdrop.classList.remove('is-open');
  setTimeout(() => {
    backdrop.hidden = true;
    document.body.style.overflow = '';
    resumeLenis();
  }, 260);
}

/* ===========================
   EVENT LISTENERS & INIT
   =========================== */
function setupEventHandlers() {
  // Navigation tabs
  document.querySelectorAll('.sidebar-menu-btn').forEach((btn) => {
    btn.addEventListener('click', () => switchSection(btn.dataset.section));
  });
  $('btn-view-all-tx').addEventListener('click', () => switchSection('sec-transactions'));

  // Segmented controls
  setupSegmented('month-filter-seg', null, async (val) => {
    state.monthScope = val || 'all';
    try {
      const r = await apiFetch(`/insights/peru?scope=${encodeURIComponent(state.monthScope)}`);
      if (r.ok) state.peruInsights = await r.json();
    } catch {}
    renderDashboard(state.lastResumen);
  });
  setupSegmented('tx-subtab-seg', null, (mode) => {
    $('tx-ledger-pane').hidden = mode !== 'ledger';
    $('tx-budgets-pane').hidden = mode !== 'budgets';
    requestAnimationFrame(() => state.lenis?.resize());
  });
  setupSegmented('debts-subtab-seg', null, (mode) => {
    $('debts-main-pane').hidden = mode !== 'debts';
    $('debts-chanchita-pane').hidden = mode !== 'chanchita';
    $('debts-reminders-pane').hidden = mode !== 'reminders';
    requestAnimationFrame(() => state.lenis?.resize());
  });
  setupSegmented('fijos-subtab-seg', null, (mode) => {
    $('fijos-subs-pane').hidden = mode !== 'subs';
    $('fijos-goals-pane').hidden = mode !== 'goals';
    $('fijos-cards-pane').hidden = mode !== 'cards';
    requestAnimationFrame(() => state.lenis?.resize());
  });
  setupSegmented('goal-kind-seg', 'goal-kind', (val) => {
    if ($('goal-junta-fields')) $('goal-junta-fields').hidden = val !== 'junta';
  });
  setupSegmented('tx-type-seg', 'tipo');
  setupSegmented('debt-type-seg', 'debt-tipo');
  setupSegmented('quick-type-seg', 'quick-tipo');

  // Action Sheet modal listeners
  $('btn-close-action-sheet')?.addEventListener('click', closeActionSheet);
  $('action-sheet-backdrop')?.addEventListener('click', (ev) => {
    if (ev.target === $('action-sheet-backdrop')) closeActionSheet();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && $('action-sheet-backdrop') && !$('action-sheet-backdrop').hidden) {
      closeActionSheet();
    }
  });
  setupSegmented('sheet-mode-seg', null, (mode) => {
    $('quick-tx-form').hidden = mode !== 'manual';
    $('quick-scan-pane').hidden = mode !== 'scan';
  });
  setupSegmented('tx-create-mode-seg', null, (mode) => {
    const isScan = mode === 'scan';
    $('finance-form').hidden = isScan;
    $('tx-scan-pane').hidden = !isScan;
    if (isScan && state.editTransactionId) {
      cancelEditTransaction();
    }
  });

  // Quick Sheet Modal
  $('btn-quick-add').addEventListener('click', openQuickSheet);
  $('btn-close-sheet').addEventListener('click', closeQuickSheet);
  $('quick-sheet-backdrop').addEventListener('click', (ev) => {
    if (ev.target === $('quick-sheet-backdrop')) closeQuickSheet();
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key === 'Escape' && !$('quick-sheet-backdrop').hidden) {
      closeQuickSheet();
    }
  });

  // Quick Manual Transaction Form
  $('quick-tx-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = $('btn-quick-submit');
    btn.disabled = true;
    try {
      const payload = {
        monto: parseFloat($('quick-monto').value),
        tipo: $('quick-tipo').value,
        moneda: $('quick-moneda').value,
        medio_pago: $('quick-medio-pago')?.value || 'Yape',
        categoria: $('quick-categoria').value,
        fecha: $('quick-fecha').value,
        descripcion: $('quick-descripcion').value.trim(),
      };
      const resp = await apiFetch('/transacciones', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'Revisa los datos ingresados.'), 'error');
        return;
      }
      const saved = await resp.json().catch(() => ({}));
      $('quick-tx-form').reset();
      setSegmentedValue('quick-type-seg', 'value', 'egreso', 'quick-tipo');
      setMpChips('quick-mp-chips', 'quick-medio-pago', 'Yape');
      $('quick-fecha').value = fechaHoyLima();
      closeQuickSheet();
      showToast('Movimiento guardado.', 'success');
      if (saved.budget_alert) showToast(saved.budget_alert.replace(/\*/g, ''), 'warning');
      await cargarDatos();
    } finally {
      btn.disabled = false;
    }
  });

  // Login / Register Mode Switch & Form
  setupSegmented('auth-mode-seg', null, (mode) => {
    state.authMode = mode === 'register' ? 'register' : 'login';
    const isReg = state.authMode === 'register';
    $('auth-name-group').hidden = !isReg;
    $('login-name').required = isReg;
    $('login-password-hint').hidden = !isReg;
    $('login-password').autocomplete = isReg ? 'new-password' : 'current-password';
    $('btn-web-login-label').textContent = isReg ? 'Crear cuenta' : 'Entrar al panel';
    $('login-error').classList.remove('is-visible');
  });

  $('btn-toggle-pass').addEventListener('click', () => {
    const inp = $('login-password');
    const isPass = inp.type === 'password';
    inp.type = isPass ? 'text' : 'password';
    $('btn-toggle-pass').querySelector('i').className = isPass ? 'fa-regular fa-eye-slash' : 'fa-regular fa-eye';
  });

  $('web-login-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const errBox = $('login-error');
    const btn = $('btn-web-login');
    errBox.classList.remove('is-visible');
    btn.disabled = true;
    const isReg = state.authMode === 'register';
    try {
      const endpoint = isReg ? '/auth/register' : '/auth/login';
      const bodyPayload = {
        email: $('login-email').value.trim(),
        password: $('login-password').value,
        remember: $('login-remember').checked,
      };
      if (isReg) {
        bodyPayload.name = $('login-name').value.trim();
      }
      const resp = await fetch(endpoint, {
        method: 'POST',
        credentials: 'same-origin',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(bodyPayload),
      });
      if (!resp.ok) {
        $('login-error-text').textContent = await parseErrorDetail(resp, isReg ? 'No se pudo crear la cuenta.' : 'Correo o contraseña incorrectos.');
        errBox.classList.add('is-visible');
        return;
      }
      const data = await resp.json();
      applySessionData(data);
      $('tg-code-box').hidden = true;
      await enterAuthenticatedApp();
      if (isReg) {
        showToast('¡Cuenta creada! Vincula @MistikitoBot en Configuración.', 'success');
      }
    } catch {
      $('login-error-text').textContent = 'No se pudo conectar con el servidor.';
      errBox.classList.add('is-visible');
    } finally {
      btn.disabled = false;
    }
  });

  const doLogout = async () => {
    await fetch('/auth/logout', { method: 'POST', credentials: 'same-origin' });
    handleSessionExpired();
  };
  $('btn-web-logout-desktop').addEventListener('click', doLogout);
  $('btn-web-logout-mobile').addEventListener('click', doLogout);
  if ($('btn-settings-logout')) $('btn-settings-logout').addEventListener('click', doLogout);
  if ($('btn-settings-export-csv')) $('btn-settings-export-csv').addEventListener('click', () => downloadExport('csv'));
  if ($('btn-settings-export-xlsx')) $('btn-settings-export-xlsx').addEventListener('click', () => downloadExport('xlsx'));

  // Telegram @MistikitoBot manual code linking
  $('btn-tg-gen-code').addEventListener('click', async () => {
    const btn = $('btn-tg-gen-code');
    btn.disabled = true;
    try {
      const resp = await apiFetch('/auth/telegram/link-code', { method: 'POST' });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'No se pudo generar el código.'), 'error');
        return;
      }
      const data = await resp.json();
      $('tg-link-command').textContent = data.command || `/vincular ${data.code}`;
      $('tg-code-box').hidden = false;
      showToast('Código generado. Envíalo a @MistikitoBot en Telegram.', 'success');
    } finally {
      btn.disabled = false;
    }
  });

  $('btn-tg-copy-cmd').addEventListener('click', async () => {
    const cmdText = $('tg-link-command').textContent || '';
    try {
      await navigator.clipboard.writeText(cmdText);
      showToast('Comando copiado al portapapeles.', 'success');
    } catch {
      showToast('Copia manualmente: ' + cmdText, 'info');
    }
  });

  $('btn-tg-unlink').addEventListener('click', async () => {
    const resp = await apiFetch('/auth/telegram/link', { method: 'DELETE' });
    if (resp.ok) {
      await refreshAuthProfile();
      $('tg-code-box').hidden = true;
      showToast('Telegram desvinculado.', 'info');
    }
  });

  // Zona de peligro: Reiniciar datos / Eliminar cuenta
  $('btn-reset-user-data')?.addEventListener('click', () => {
    const form = el('form', {}, [
      el('p', { className: 'helper-note', style: 'margin-top:0; margin-bottom:0.85rem;', textContent: 'Se borrarán todos tus movimientos, papelera, deudas, chanchitas, topes, metas, tarjetas, suscripciones e historial IA. Tu cuenta y vinculación de Telegram se conservan.' }),
      el('div', { className: 'form-group' }, [
        el('label', { for: 'danger-reset-pass', textContent: 'Confirma tu contraseña actual' }),
        el('input', { type: 'password', className: 'form-control', id: 'danger-reset-pass', placeholder: '••••••••', autocomplete: 'current-password', required: 'true' }),
      ]),
      el('div', { className: 'form-group' }, [
        el('label', { for: 'danger-reset-word', textContent: 'Escribe REINICIAR para confirmar' }),
        el('input', { type: 'text', className: 'form-control', id: 'danger-reset-word', placeholder: 'REINICIAR', autocomplete: 'off', required: 'true' }),
      ]),
      el('label', { className: 'checkbox-row', for: 'danger-reset-tg' }, [
        el('input', { type: 'checkbox', id: 'danger-reset-tg', checked: 'true' }),
        el('span', { textContent: 'Limpiar también los mensajes recientes de @MistikitoBot (< 48 h)' }),
      ]),
      el('button', { type: 'submit', className: 'btn btn-danger', id: 'btn-confirm-reset-data' }, [
        el('i', { className: 'fa-solid fa-broom' }),
        'Reiniciar mis datos ahora',
      ]),
    ]);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const btn = $('btn-confirm-reset-data');
      btn.disabled = true;
      try {
        const resp = await apiFetch('/auth/reset-data', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            password: $('danger-reset-pass').value,
            confirm_text: $('danger-reset-word').value.trim(),
            clear_bot_messages: $('danger-reset-tg').checked,
          }),
        });
        if (!resp.ok) {
          showToast(await parseErrorDetail(resp, 'No se pudieron reiniciar los datos.'), 'error');
          return;
        }
        closeActionSheet();
        showToast('Todos tus datos fueron reiniciados correctamente.', 'success');
        await cargarDatos();
      } finally {
        btn.disabled = false;
      }
    });
    openActionSheet('Reiniciar mis datos', form);
  });

  $('btn-delete-user-account')?.addEventListener('click', () => {
    const form = el('form', {}, [
      el('p', { className: 'helper-note', style: 'margin-top:0; margin-bottom:0.85rem; color:#fda4af;', textContent: 'Esta acción es permanente: eliminará tu cuenta, el 100% de tus datos del servidor y los mensajes recientes de @MistikitoBot (< 48 h).' }),
      el('div', { className: 'form-group' }, [
        el('label', { for: 'danger-del-pass', textContent: 'Confirma tu contraseña actual' }),
        el('input', { type: 'password', className: 'form-control', id: 'danger-del-pass', placeholder: '••••••••', autocomplete: 'current-password', required: 'true' }),
      ]),
      el('div', { className: 'form-group' }, [
        el('label', { for: 'danger-del-word', textContent: 'Escribe ELIMINAR para confirmar' }),
        el('input', { type: 'text', className: 'form-control', id: 'danger-del-word', placeholder: 'ELIMINAR', autocomplete: 'off', required: 'true' }),
      ]),
      el('button', { type: 'submit', className: 'btn btn-danger', id: 'btn-confirm-delete-acct' }, [
        el('i', { className: 'fa-solid fa-user-xmark' }),
        'Eliminar cuenta definitivamente',
      ]),
    ]);
    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const btn = $('btn-confirm-delete-acct');
      btn.disabled = true;
      try {
        const resp = await apiFetch('/auth/account', {
          method: 'DELETE',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            password: $('danger-del-pass').value,
            confirm_text: $('danger-del-word').value.trim(),
          }),
        });
        if (!resp.ok) {
          showToast(await parseErrorDetail(resp, 'No se pudo eliminar la cuenta.'), 'error');
          return;
        }
        closeActionSheet();
        handleSessionExpired();
        showToast('Tu cuenta y todos tus datos fueron eliminados.', 'info');
      } finally {
        btn.disabled = false;
      }
    });
    openActionSheet('Eliminar cuenta definitivamente', form);
  });

  // Main Transaction Form
  $('finance-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const btn = $('btn-tx-submit');
    btn.disabled = true;
    try {
      const payload = {
        monto: parseFloat($('monto').value),
        tipo: $('tipo').value,
        moneda: $('moneda').value,
        medio_pago: $('medio-pago')?.value || 'Yape',
        categoria: $('categoria').value,
        fecha: $('fecha').value,
        descripcion: $('descripcion').value.trim(),
      };
      const isEdit = Boolean(state.editTransactionId);
      const url = isEdit ? `/transacciones/${encodeURIComponent(state.editTransactionId)}` : '/transacciones';
      const resp = await apiFetch(url, {
        method: isEdit ? 'PUT' : 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'Error al guardar el movimiento.'), 'error');
        return;
      }
      const saved = await resp.json().catch(() => ({}));
      cancelEditTransaction();
      showToast(isEdit ? 'Movimiento actualizado.' : 'Movimiento registrado.', 'success');
      if (saved.budget_alert) showToast(saved.budget_alert.replace(/\*/g, ''), 'warning');
      await cargarDatos();
    } finally {
      btn.disabled = false;
    }
  });
  $('btn-tx-cancel-edit').addEventListener('click', cancelEditTransaction);

  // Filters & Exports
  ['search-q', 'filter-tipo', 'filter-cat', 'filter-medio', 'filter-moneda'].forEach((id) => {
    $(id)?.addEventListener('input', renderTransactions);
    $(id)?.addEventListener('change', renderTransactions);
  });
  $('btn-clear-filters').addEventListener('click', () => {
    $('search-q').value = '';
    $('filter-tipo').value = '';
    $('filter-cat').value = '';
    if ($('filter-medio')) $('filter-medio').value = '';
    $('filter-moneda').value = '';
    renderTransactions();
  });
  $('btn-export-csv').addEventListener('click', () => downloadExport('csv'));
  $('btn-export-xlsx').addEventListener('click', () => downloadExport('xlsx'));
  $('btn-toggle-trash').addEventListener('click', () => {
    state.trashVisible = !state.trashVisible;
    $('deleted-container').hidden = !state.trashVisible;
    renderTrash();
  });

  // Debts & Reminders Forms
  $('debt-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const resp = await apiFetch('/deudas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        persona: $('debt-persona').value.trim(),
        monto: parseFloat($('debt-monto').value),
        moneda: $('debt-moneda')?.value || 'PEN',
        tipo: $('debt-tipo').value,
        descripcion: $('debt-desc').value.trim(),
        fecha_limite: $('debt-fecha-limite')?.value || '',
        telefono: $('debt-telefono')?.value.trim() || '',
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo registrar la deuda.'), 'error');
      return;
    }
    $('debt-form').reset();
    setSegmentedValue('debt-type-seg', 'value', 'me_deben', 'debt-tipo');
    showToast('Deuda registrada.', 'success');
    await cargarDatos();
  });

  $('reminder-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const resp = await apiFetch('/recordatorios', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        titulo: $('rem-titulo').value.trim(),
        fecha: $('rem-fecha').value,
        descripcion: $('rem-desc').value.trim(),
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo crear el recordatorio.'), 'error');
      return;
    }
    $('reminder-form').reset();
    $('rem-fecha').value = fechaHoyLima();
    showToast('Recordatorio guardado.', 'success');
    await cargarDatos();
  });

  // Subscriptions Form
  $('subscription-form').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const [unit, intervalRaw] = $('subscription-frequency').value.split(':');
    const payload = {
      service_name: $('subscription-service').value.trim(),
      plan_name: $('subscription-plan').value.trim(),
      amount: parseFloat($('subscription-amount').value),
      currency: $('subscription-currency').value,
      billing_interval: parseInt(intervalRaw || '1', 10),
      billing_unit: unit || 'month',
      start_date: $('subscription-start-date').value,
      next_due: $('subscription-next-due').value,
      category: $('subscription-category').value,
      reminder_days_before: parseInt($('subscription-reminder-days').value || '3', 10),
      notes: $('subscription-notes').value.trim(),
    };
    const isEdit = Boolean(state.editSubscriptionId);
    const url = isEdit ? `/suscripciones/${encodeURIComponent(state.editSubscriptionId)}` : '/suscripciones';
    const resp = await apiFetch(url, {
      method: isEdit ? 'PUT' : 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No pude guardar la suscripción.'), 'error');
      return;
    }
    cancelEditSubscription();
    showToast(isEdit ? 'Suscripción actualizada.' : 'Suscripción agregada.', 'success');
    await cargarDatos();
  });
  $('subscription-cancel-edit').addEventListener('click', cancelEditSubscription);
  $('subscription-status-filter').addEventListener('change', renderSubscriptions);

  // Drop zones
  bindDropZone('drop-zone', 'receipt-file', false);
  bindDropZone('sheet-drop-zone', 'sheet-receipt-file', true);

  // Inicializar módulos Perú (Packs 1-4)
  state.peruMod = initPeruModules({
    $,
    el,
    clearNode,
    fmtMoney,
    showToast,
    apiFetch,
    parseErrorDetail,
    state,
    cargarDatos,
    openActionSheet,
    closeActionSheet,
    setSegmentedValue,
    fechaHoyLima,
  });
}

window.addEventListener('DOMContentLoaded', () => {
  if ('serviceWorker' in navigator) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
  setupEventHandlers();
  checkAuthAndBoot();
});

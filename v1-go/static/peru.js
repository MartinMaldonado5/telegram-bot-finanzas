export const PERU_TX_PRESETS = {
  menu: { tipo: 'egreso', monto: 12, categoria: 'Comida', medio_pago: 'Yape', descripcion: 'Menú del día' },
  pasaje: { tipo: 'egreso', monto: 3, categoria: 'Transporte', medio_pago: 'Efectivo', descripcion: 'Pasaje / combi / metro' },
  taxi: { tipo: 'egreso', monto: 15, categoria: 'Transporte', medio_pago: 'Yape', descripcion: 'Taxi / inDrive' },
  bodega: { tipo: 'egreso', monto: '', categoria: 'Mercado', medio_pago: 'Yape', descripcion: 'Bodega / mercado' },
  cafe: { tipo: 'egreso', monto: 8, categoria: 'Comida', medio_pago: 'Yape', descripcion: 'Tambo / café / antojo' },
  quincena: { tipo: 'ingreso', monto: '', categoria: 'Sueldo', medio_pago: 'Transferencia', descripcion: 'Pago de quincena' },
};

export const PERU_SUB_TEMPLATES = {
  luz: { service: 'Luz del Sur / Pluz', plan: 'Recibo mensual', amount: 120, currency: 'PEN', cat: 'Servicios' },
  agua: { service: 'Sedapal', plan: 'Agua potable', amount: 65, currency: 'PEN', cat: 'Servicios' },
  gas: { service: 'Cálidda', plan: 'Gas natural', amount: 35, currency: 'PEN', cat: 'Servicios' },
  internet: { service: 'Internet Hogar (Win/Claro)', plan: 'Fibra óptica', amount: 99, currency: 'PEN', cat: 'Servicios' },
  celular: { service: 'Plan Celular (Entel/Bitel/Claro)', plan: 'Postpago', amount: 49.9, currency: 'PEN', cat: 'Servicios' },
  alquiler: { service: 'Alquiler / Mantenimiento', plan: 'Vivienda', amount: 1200, currency: 'PEN', cat: 'Hogar' },
  netflix: { service: 'Netflix', plan: 'Estándar', amount: 35.9, currency: 'PEN', cat: 'Entretenimiento' },
  spotify: { service: 'Spotify', plan: 'Individual', amount: 20.9, currency: 'PEN', cat: 'Entretenimiento' },
};

export function mpBadgeClass(mp) {
  const v = String(mp || '').toLowerCase();
  if (v.includes('yape')) return 'yape';
  if (v.includes('plin')) return 'plin';
  if (v.includes('efectivo')) return 'efectivo';
  if (v.includes('crédito') || v.includes('credito')) return 'credito';
  if (v.includes('débito') || v.includes('debito')) return 'debito';
  return '';
}

export function setMpChips(containerId, hiddenId, value) {
  const root = document.getElementById(containerId);
  const hidden = document.getElementById(hiddenId);
  const target = value || 'Yape';
  if (hidden) hidden.value = target;
  if (!root) return;
  root.querySelectorAll('.mp-chip').forEach((btn) => {
    btn.classList.toggle('active', btn.dataset.mp === target);
  });
}

export function bindMpChips(containerId, hiddenId) {
  const root = document.getElementById(containerId);
  if (!root) return;
  root.addEventListener('click', (ev) => {
    const btn = ev.target.closest('.mp-chip');
    if (!btn) return;
    setMpChips(containerId, hiddenId, btn.dataset.mp);
  });
}

export function initPeruModules(ctx) {
  const { $, el, clearNode, fmtMoney, showToast, apiFetch, parseErrorDetail, state, cargarDatos, openActionSheet, closeActionSheet, setSegmentedValue, fechaHoyLima } = ctx;

  /* ---------- 1. Atajos peruanos 1-toque ---------- */
  function applyTxPreset(presetKey, isQuick) {
    const p = PERU_TX_PRESETS[presetKey];
    if (!p) return;
    if (isQuick) {
      setSegmentedValue('quick-type-seg', 'value', p.tipo, 'quick-tipo');
      $('quick-categoria').value = p.categoria;
      setMpChips('quick-mp-chips', 'quick-medio-pago', p.medio_pago);
      $('quick-descripcion').value = p.descripcion;
      if (p.monto !== '') $('quick-monto').value = Number(p.monto).toFixed(2);
      else $('quick-monto').value = '';
      $('quick-monto').focus();
    } else {
      setSegmentedValue('tx-type-seg', 'value', p.tipo, 'tipo');
      $('categoria').value = p.categoria;
      setMpChips('main-mp-chips', 'medio-pago', p.medio_pago);
      $('descripcion').value = p.descripcion;
      if (p.monto !== '') $('monto').value = Number(p.monto).toFixed(2);
      else $('monto').value = '';
      $('monto').focus();
    }
  }

  $('main-quick-presets')?.addEventListener('click', (ev) => {
    const btn = ev.target.closest('.preset-chip');
    if (btn) applyTxPreset(btn.dataset.preset, false);
  });
  $('sheet-quick-presets')?.addEventListener('click', (ev) => {
    const btn = ev.target.closest('.preset-chip');
    if (btn) applyTxPreset(btn.dataset.preset, true);
  });

  bindMpChips('main-mp-chips', 'medio-pago');
  bindMpChips('quick-mp-chips', 'quick-medio-pago');

  /* ---------- Plantillas de recibos peruanos ---------- */
  $('sub-peru-templates')?.addEventListener('click', (ev) => {
    const btn = ev.target.closest('.preset-chip');
    if (!btn) return;
    const tpl = PERU_SUB_TEMPLATES[btn.dataset.subtpl];
    if (!tpl) return;
    $('subscription-service').value = tpl.service;
    $('subscription-plan').value = tpl.plan;
    $('subscription-amount').value = Number(tpl.amount).toFixed(2);
    $('subscription-currency').value = tpl.currency;
    $('subscription-category').value = tpl.cat;
    $('subscription-amount').focus();
  });

  /* ---------- 2. Dashboard Insights Perú ---------- */
  function renderPeruInsights() {
    const ins = state.peruInsights;
    if (!ins) return;
    const gh = ins.gasto_hormiga || {};
    $('hormiga-count-pill').textContent = `${gh.count || 0} mov.`;
    $('hormiga-total').textContent = fmtMoney(gh.total || 0, 'PEN');
    $('hormiga-detail').textContent = `Consumos ≤ S/ ${gh.umbral || 20} · ${Math.round(gh.digital_pct || 0)}% por Yape/Plin (${Math.round(gh.pct_de_egresos || 0)}% de tus egresos)`;

    const mpWrap = $('dashboard-payment-breakdown');
    clearNode(mpWrap);
    const mpEntries = Object.entries(ins.medios_pago || {}).filter(([, v]) => Number(v) > 0).sort((a, b) => b[1] - a[1]);
    if (mpEntries.length === 0) {
      mpWrap.appendChild(el('span', { className: 'helper-note', style: 'margin:0;', textContent: 'Sin egresos en este periodo.' }));
    } else {
      for (const [mp, val] of mpEntries) {
        mpWrap.appendChild(el('span', { className: `mp-badge ${mpBadgeClass(mp)} tabular`, textContent: `${mp}: ${fmtMoney(val, 'PEN')}` }));
      }
    }

    const r = ins.regla_50_30_20 || {};
    const nec = Math.min(100, Number(r.necesidades_pct || 0));
    const gus = Math.min(100, Number(r.gustos_pct || 0));
    const aho = Math.min(100, Number(r.ahorro_deudas_pct || 0));
    $('rule-nec-pct').textContent = `${Math.round(r.necesidades_pct || 0)}%`;
    $('rule-gus-pct').textContent = `${Math.round(r.gustos_pct || 0)}%`;
    $('rule-aho-pct').textContent = `${Math.round(r.ahorro_deudas_pct || 0)}%`;
    $('rule-nec-bar').style.width = `${nec}%`;
    $('rule-gus-bar').style.width = `${gus}%`;
    $('rule-aho-bar').style.width = `${aho}%`;
  }

  /* ---------- 3. Presupuestos (Topes) ---------- */
  function renderBudgets() {
    const box = $('budgets-container');
    if (!box) return;
    clearNode(box);
    const list = state.budgets || [];
    if (list.length === 0) {
      box.appendChild(el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-gauge-high' }),
        el('span', { textContent: 'Aún no tienes topes configurados. Crea uno para Comida, Salidas o Transporte.' }),
      ]));
      return;
    }
    for (const b of list) {
      const pct = Math.min(100, Number(b.porcentaje || 0));
      const color = b.estado === 'exceeded' ? 'red' : b.estado === 'warning' ? 'amber' : 'green';
      const pillCls = b.estado === 'exceeded' ? 'overdue' : b.estado === 'warning' ? 'paused' : 'active';
      box.appendChild(el('article', { className: 'list-row debt-card-col' }, [
        el('div', { className: 'debt-card-head' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title' }, [
              document.createTextNode(`${b.categoria} `),
              el('span', { className: `pill-badge ${pillCls} tabular`, textContent: `${Math.round(b.porcentaje || 0)}%` }),
            ]),
            el('div', { className: 'row-meta tabular', textContent: `${b.periodo_label || b.periodo} · Gastado ${fmtMoney(b.gastado, 'PEN')} de ${fmtMoney(b.monto_limite, 'PEN')}` }),
          ]),
          el('button', {
            type: 'button',
            className: 'icon-action-btn danger',
            title: 'Eliminar tope',
            onClick: async () => {
              const r = await apiFetch(`/presupuestos/${encodeURIComponent(b.id)}`, { method: 'DELETE' });
              if (r.ok) { showToast('Tope eliminado.', 'info'); cargarDatos(); }
            },
          }, el('i', { className: 'fa-solid fa-trash' })),
        ]),
        el('div', { className: 'progress-track' }, el('div', { className: `progress-fill ${color}`, style: `width:${pct}%` })),
      ]));
    }
  }

  $('budget-form')?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const resp = await apiFetch('/presupuestos', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        categoria: $('budget-cat').value,
        monto_limite: parseFloat($('budget-limit').value),
        periodo: $('budget-period').value,
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No se pudo guardar el tope.'), 'error');
      return;
    }
    $('budget-limit').value = '';
    showToast('Tope de presupuesto guardado.', 'success');
    await cargarDatos();
  });

  /* ---------- 4. Deudas Pro (Abonos, WhatsApp, Balance por amigo) & Chanchita ---------- */
  function openDebtPaymentModal(debt) {
    const form = el('form', { id: 'modal-abono-form' }, [
      el('p', { className: 'helper-note', style: 'margin-top:0; margin-bottom:0.85rem;', textContent: `${debt.persona} · Saldo pendiente: ${fmtMoney(debt.monto, debt.moneda || 'PEN')}` }),
      el('div', { className: 'form-grid-2' }, [
        el('div', { className: 'form-group' }, [
          el('label', { for: 'abono-monto', textContent: 'Monto del abono' }),
          el('input', { type: 'number', step: '0.01', min: '0.01', max: String(debt.monto), value: Number(debt.monto).toFixed(2), className: 'form-control', id: 'abono-monto', required: 'true' }),
        ]),
        el('div', { className: 'form-group' }, [
          el('label', { for: 'abono-mp', textContent: 'Medio de pago' }),
          el('select', { className: 'form-control', id: 'abono-mp' }, [
            el('option', { value: 'Yape', textContent: 'Yape' }),
            el('option', { value: 'Plin', textContent: 'Plin' }),
            el('option', { value: 'Efectivo', textContent: 'Efectivo' }),
            el('option', { value: 'Transferencia', textContent: 'Transferencia' }),
          ]),
        ]),
      ]),
      el('div', { className: 'form-group' }, [
        el('label', { for: 'abono-nota', textContent: 'Nota opcional' }),
        el('input', { type: 'text', className: 'form-control', id: 'abono-nota', placeholder: 'Ej: Primera parte quincena' }),
      ]),
      el('label', { className: 'checkbox-row', for: 'abono-flujo' }, [
        el('input', { type: 'checkbox', id: 'abono-flujo', checked: 'true' }),
        el('span', { textContent: debt.tipo === 'me_deben' ? 'Sumar como ingreso a mis Movimientos' : 'Registrar como egreso en mis Movimientos' }),
      ]),
      el('button', { type: 'submit', className: 'btn' }, [el('i', { className: 'fa-solid fa-check' }), 'Confirmar abono']),
    ]);

    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const resp = await apiFetch(`/deudas/${encodeURIComponent(debt.id)}/abonar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          monto: parseFloat($('abono-monto').value),
          medio_pago: $('abono-mp').value,
          nota: $('abono-nota').value.trim(),
          registrar_en_flujo: $('abono-flujo').checked,
        }),
      });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'No se pudo registrar el abono.'), 'error');
        return;
      }
      const res = await resp.json();
      closeActionSheet();
      showToast(res.saldada ? `¡Deuda con ${debt.persona} saldada!` : `Abono registrado. Queda ${fmtMoney(res.nuevo_saldo, debt.moneda || 'PEN')}.`, 'success');
      await cargarDatos();
    });

    openActionSheet(`Abonar deuda · ${debt.persona}`, form);
  }

  function triggerWhatsAppCobro(debt) {
    const motivo = debt.descripcion ? ` por ${debt.descripcion}` : '';
    const msg = `Hola ${debt.persona} 👋, te escribo por el pendiente${motivo} (${fmtMoney(debt.monto, debt.moneda || 'PEN')}). Cuando puedas me yapeas o plineas, ¡gracias! 🙌`;
    const cleanPhone = String(debt.telefono || '').replace(/\D+/g, '');
    if (cleanPhone.length >= 9) {
      const full = cleanPhone.startsWith('51') ? cleanPhone : `51${cleanPhone}`;
      window.open(`https://wa.me/${full}?text=${encodeURIComponent(msg)}`, '_blank', 'noopener');
    } else if (navigator.clipboard) {
      navigator.clipboard.writeText(msg).then(
        () => showToast('Mensaje de cobro copiado. Pégalo en WhatsApp.', 'success'),
        () => window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, '_blank', 'noopener')
      );
    } else {
      window.open(`https://wa.me/?text=${encodeURIComponent(msg)}`, '_blank', 'noopener');
    }
  }

  function renderDebtsPro() {
    const netCard = $('friends-net-card');
    const netBox = $('friends-net-container');
    const balAmigos = state.peruInsights?.balance_amigos || [];
    if (netCard && netBox) {
      clearNode(netBox);
      netCard.hidden = balAmigos.length === 0;
      for (const b of balAmigos) {
        const neto = Number(b.neto || 0);
        const cls = neto > 0 ? 'active' : neto < 0 ? 'overdue' : 'cancelled';
        const txt = neto > 0
          ? `${b.persona}: te debe ${fmtMoney(neto, b.moneda)}`
          : neto < 0
            ? `${b.persona}: le debes ${fmtMoney(-neto, b.moneda)}`
            : `${b.persona}: a mano`;
        netBox.appendChild(el('span', { className: `pill-badge ${cls} tabular`, textContent: txt }));
      }
    }

    const dBox = $('debts-container');
    clearNode(dBox);
    if (!state.debts || state.debts.length === 0) {
      dBox.appendChild(el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-handshake' }),
        el('span', { textContent: 'No hay deudas pendientes.' }),
      ]));
      return;
    }

    for (const d of state.debts) {
      const esCobrar = d.tipo === 'me_deben';
      const mon = d.moneda || 'PEN';
      const ini = Number(d.monto_inicial || d.monto || 0);
      const pagado = Number(d.monto_pagado || 0);
      const pctPagado = ini > 0 ? Math.min(100, Math.round((pagado / ini) * 100)) : 0;

      const metaParts = [d.descripcion || 'Sin motivo'];
      if (d.fecha_limite) metaParts.push(`Acordado: ${d.fecha_limite}`);
      if (pagado > 0) metaParts.push(`Abonado: ${fmtMoney(pagado, mon)} de ${fmtMoney(ini, mon)}`);

      const actions = [
        el('button', {
          type: 'button',
          className: 'btn btn-secondary btn-sm',
          onClick: () => openDebtPaymentModal(d),
        }, [el('i', { className: 'fa-solid fa-coins' }), 'Abonar']),
      ];
      if (esCobrar) {
        actions.push(el('button', {
          type: 'button',
          className: 'btn btn-secondary btn-sm',
          title: 'Recordar cobro amable por WhatsApp',
          onClick: () => triggerWhatsAppCobro(d),
        }, [el('i', { className: 'fa-brands fa-whatsapp', style: 'color:#30d158;' }), 'Cobrar']));
      }
      actions.push(el('button', {
        type: 'button',
        className: 'icon-action-btn success',
        title: 'Marcar saldada',
        onClick: async () => {
          const r = await apiFetch(`/deudas/${encodeURIComponent(d.id)}`, { method: 'DELETE' });
          if (r.ok) { showToast('Deuda saldada.', 'success'); cargarDatos(); }
        },
      }, el('i', { className: 'fa-solid fa-check' })));

      dBox.appendChild(el('article', { className: 'list-row debt-card-col' }, [
        el('div', { className: 'debt-card-head' }, [
          el('div', { className: 'list-row-left' }, [
            el('div', { className: `cat-avatar ${esCobrar ? 'ingreso' : 'egreso'}` }, el('i', { className: `fa-solid ${esCobrar ? 'fa-hand-holding-dollar' : 'fa-money-bill-wave'}` })),
            el('div', { className: 'row-text' }, [
              el('div', { className: 'row-title', textContent: `${d.persona} (${esCobrar ? 'Me debe' : 'Le debo'})` }),
              el('div', { className: 'row-meta', textContent: metaParts.join(' · ') }),
            ]),
          ]),
          el('span', { className: `tx-amount tabular ${esCobrar ? 'ingreso' : 'egreso'}`, textContent: fmtMoney(d.monto, mon) }),
        ]),
        pagado > 0 ? el('div', { className: 'progress-track' }, el('div', { className: 'progress-fill green', style: `width:${pctPagado}%` })) : null,
        el('div', { className: 'debt-card-actions' }, actions),
      ]));
    }
  }

  /* ---------- Calculadora Chanchita ---------- */
  const chList = $('ch-friends-list');
  function updateChanchitaPreview() {
    const box = $('ch-preview-box');
    if (!box || !chList) return;
    const total = parseFloat($('ch-total').value || '0');
    const incluyeYo = $('ch-incluye-yo').checked;
    const rows = [...chList.querySelectorAll('.ch-friend-row')];
    const friends = rows.map((r) => ({
      name: r.querySelector('.ch-f-name').value.trim(),
      amt: parseFloat(r.querySelector('.ch-f-amt').value || '0'),
    })).filter((f) => f.name);

    if (total <= 0 || friends.length === 0) {
      box.textContent = 'Ingresa el monto total y al menos un amigo para calcular la chanchita.';
      return;
    }
    const customSum = friends.reduce((s, f) => s + (f.amt > 0 ? f.amt : 0), 0);
    if (customSum > 0) {
      const miParte = incluyeYo ? Math.max(0, total - customSum) : 0;
      box.textContent = incluyeYo
        ? `Tu parte: ${fmtMoney(miParte, 'PEN')} · Por cobrar a ${friends.length} amigo(s): ${fmtMoney(customSum, 'PEN')}`
        : `Por cobrar a ${friends.length} amigo(s): ${fmtMoney(customSum, 'PEN')}`;
    } else {
      const div = friends.length + (incluyeYo ? 1 : 0);
      const cuota = total / div;
      box.textContent = incluyeYo
        ? `Partes iguales (${div} personas): Tu parte ${fmtMoney(cuota, 'PEN')} · ${friends.length} amigo(s) te deberán ${fmtMoney(cuota, 'PEN')} c/u.`
        : `Partes iguales entre ${friends.length} amigo(s): ${fmtMoney(cuota, 'PEN')} c/u.`;
    }
  }

  function addChanchitaFriendRow(defaultName = '') {
    if (!chList) return;
    const row = el('div', { className: 'ch-friend-row' }, [
      el('input', { type: 'text', className: 'form-control compact ch-f-name', placeholder: 'Nombre amigo', value: defaultName, onInput: updateChanchitaPreview }),
      el('input', { type: 'number', step: '0.01', min: '0', inputmode: 'decimal', className: 'form-control compact ch-f-amt', placeholder: 'Auto (S/)', onInput: updateChanchitaPreview }),
      el('input', { type: 'tel', className: 'form-control compact ch-f-tel', placeholder: 'WhatsApp opc.' }),
      el('button', {
        type: 'button',
        className: 'icon-action-btn danger',
        title: 'Quitar',
        onClick: () => { row.remove(); updateChanchitaPreview(); },
      }, el('i', { className: 'fa-solid fa-xmark' })),
    ]);
    chList.appendChild(row);
    updateChanchitaPreview();
  }

  if (chList && chList.children.length === 0) {
    addChanchitaFriendRow();
    addChanchitaFriendRow();
  }
  $('btn-ch-add-friend')?.addEventListener('click', () => addChanchitaFriendRow());
  ['ch-total', 'ch-incluye-yo'].forEach((id) => $(id)?.addEventListener('input', updateChanchitaPreview));
  $('ch-incluye-yo')?.addEventListener('change', updateChanchitaPreview);

  $('chanchita-form')?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const participantes = [...chList.querySelectorAll('.ch-friend-row')].map((r) => ({
      persona: r.querySelector('.ch-f-name').value.trim(),
      monto: parseFloat(r.querySelector('.ch-f-amt').value || '0') || 0,
      telefono: r.querySelector('.ch-f-tel').value.trim(),
    })).filter((p) => p.persona);

    const resp = await apiFetch('/chanchita', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        concepto: $('ch-concepto').value.trim(),
        monto_total: parseFloat($('ch-total').value),
        medio_pago: $('ch-medio').value,
        categoria: $('ch-categoria').value,
        fecha: fechaHoyLima(),
        incluye_yo: $('ch-incluye-yo').checked,
        registrar_mi_gasto: $('ch-reg-gasto').checked,
        participantes,
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No pude guardar la chanchita.'), 'error');
      return;
    }
    const res = await resp.json();
    $('chanchita-form').reset();
    clearNode(chList);
    addChanchitaFriendRow();
    addChanchitaFriendRow();
    showToast(`¡Chanchita "${res.concepto}" creada! ${res.deudas?.length || 0} cobro(s) registrados.`, 'success');
    await cargarDatos();
  });

  /* ---------- 5. Metas de Ahorro, Juntas & Simulador Grati/CTS ---------- */
  $('btn-calc-grati')?.addEventListener('click', () => {
    const val = parseFloat($('grati-input').value || '0');
    const out = $('grati-result-box');
    if (!val || val <= 0) {
      out.textContent = 'Ingresa un monto válido en soles para calcular el reparto.';
      return;
    }
    out.textContent = `Plan 40/30/20/10 → Deudas/Tarjetas: ${fmtMoney(val * 0.4, 'PEN')} · Fondo emergencia: ${fmtMoney(val * 0.3, 'PEN')} · Metas/Junta: ${fmtMoney(val * 0.2, 'PEN')} · Gustos: ${fmtMoney(val * 0.1, 'PEN')}`;
  });

  function openGoalContributeModal(goal) {
    const sug = goal.cuota_periodica > 0 ? goal.cuota_periodica : Math.min(100, Math.max(10, goal.restante || 50));
    const form = el('form', {}, [
      el('p', { className: 'helper-note', style: 'margin-top:0; margin-bottom:0.85rem;', textContent: `${goal.nombre} · Avance: ${fmtMoney(goal.monto_actual, goal.moneda)} de ${fmtMoney(goal.monto_objetivo, goal.moneda)}` }),
      el('div', { className: 'form-grid-2' }, [
        el('div', { className: 'form-group' }, [
          el('label', { for: 'goal-add-amt', textContent: 'Monto a aportar' }),
          el('input', { type: 'number', step: '0.01', min: '0.01', value: Number(sug).toFixed(2), className: 'form-control', id: 'goal-add-amt', required: 'true' }),
        ]),
        el('div', { className: 'form-group' }, [
          el('label', { for: 'goal-add-mp', textContent: 'Medio' }),
          el('select', { className: 'form-control', id: 'goal-add-mp' }, [
            el('option', { value: 'Yape', textContent: 'Yape' }),
            el('option', { value: 'Plin', textContent: 'Plin' }),
            el('option', { value: 'Transferencia', textContent: 'Transferencia' }),
            el('option', { value: 'Efectivo', textContent: 'Efectivo' }),
          ]),
        ]),
      ]),
      el('label', { className: 'checkbox-row', for: 'goal-add-flujo' }, [
        el('input', { type: 'checkbox', id: 'goal-add-flujo', checked: 'true' }),
        el('span', { textContent: 'Registrar en Movimientos (categoría Ahorro)' }),
      ]),
      el('button', { type: 'submit', className: 'btn' }, [el('i', { className: 'fa-solid fa-piggy-bank' }), 'Confirmar aporte']),
    ]);

    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const resp = await apiFetch(`/metas/${encodeURIComponent(goal.id)}/aportar`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          monto: parseFloat($('goal-add-amt').value),
          medio_pago: $('goal-add-mp').value,
          registrar_en_flujo: $('goal-add-flujo').checked,
          avanzar_fecha: goal.kind === 'junta',
        }),
      });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'Error al aportar.'), 'error');
        return;
      }
      closeActionSheet();
      showToast(`Aporte sumado a "${goal.nombre}".`, 'success');
      await cargarDatos();
    });
    openActionSheet(`Aportar · ${goal.nombre}`, form);
  }

  function renderGoals() {
    const box = $('goals-container');
    if (!box) return;
    clearNode(box);
    const list = state.goals || [];
    if (list.length === 0) {
      box.appendChild(el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-piggy-bank' }),
        el('span', { textContent: 'Crea una meta de ahorro (ej: Fondo de emergencia) o registra una Junta.' }),
      ]));
      return;
    }
    for (const g of list) {
      const isJunta = g.kind === 'junta';
      const pct = Math.min(100, Number(g.porcentaje || 0));
      const metaParts = [`${fmtMoney(g.monto_actual, g.moneda)} de ${fmtMoney(g.monto_objetivo, g.moneda)}`];
      if (isJunta && g.turno_junta > 0) metaParts.push(`Turno #${g.turno_junta}/${g.total_participantes || '?'}`);
      if (g.proxima_fecha) metaParts.push(`Próx: ${g.proxima_fecha}`);

      box.appendChild(el('article', { className: 'list-row debt-card-col' }, [
        el('div', { className: 'debt-card-head' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title' }, [
              document.createTextNode(`${isJunta ? '🤝' : '🎯'} ${g.nombre} `),
              el('span', { className: `pill-badge ${isJunta ? 'soon' : 'active'} tabular`, textContent: `${Math.round(pct)}%` }),
            ]),
            el('div', { className: 'row-meta tabular', textContent: metaParts.join(' · ') }),
          ]),
          el('div', { className: 'row-right' }, [
            el('button', { type: 'button', className: 'btn btn-sm', onClick: () => openGoalContributeModal(g) }, [el('i', { className: 'fa-solid fa-plus' }), 'Aportar']),
            el('button', {
              type: 'button',
              className: 'icon-action-btn danger',
              title: 'Archivar',
              onClick: async () => {
                const r = await apiFetch(`/metas/${encodeURIComponent(g.id)}`, { method: 'DELETE' });
                if (r.ok) { showToast('Meta archivada.', 'info'); cargarDatos(); }
              },
            }, el('i', { className: 'fa-solid fa-trash' })),
          ]),
        ]),
        el('div', { className: 'progress-track' }, el('div', { className: `progress-fill ${isJunta ? 'cyan' : 'green'}`, style: `width:${pct}%` })),
      ]));
    }
  }

  $('goal-form')?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const resp = await apiFetch('/metas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        kind: $('goal-kind').value,
        nombre: $('goal-nombre').value.trim(),
        monto_objetivo: parseFloat($('goal-objetivo').value),
        monto_actual: parseFloat($('goal-actual').value || '0') || 0,
        cuota_periodica: parseFloat($('goal-cuota').value || '0') || 0,
        frecuencia: $('goal-frecuencia').value,
        moneda: $('goal-moneda').value,
        proxima_fecha: $('goal-proxima').value,
        turno_junta: parseInt($('goal-turno').value || '0', 10) || 0,
        total_participantes: parseInt($('goal-participantes').value || '0', 10) || 0,
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No pude guardar la meta.'), 'error');
      return;
    }
    $('goal-form').reset();
    $('goal-actual').value = '0';
    showToast('Meta / Junta guardada.', 'success');
    await cargarDatos();
  });

  /* ---------- 6. Tarjetas de Crédito y Cuotas ---------- */
  function openAddInstallmentModal(card) {
    const form = el('form', {}, [
      el('div', { className: 'form-group' }, [
        el('label', { for: 'inst-desc', textContent: 'Compra en cuotas' }),
        el('input', { type: 'text', className: 'form-control', id: 'inst-desc', placeholder: 'Ej: Laptop, Celular, Pasajes', required: 'true' }),
      ]),
      el('div', { className: 'form-grid-2' }, [
        el('div', { className: 'form-group' }, [
          el('label', { for: 'inst-total', textContent: 'Monto total' }),
          el('input', { type: 'number', step: '0.01', min: '1', className: 'form-control', id: 'inst-total', placeholder: '1200.00', required: 'true' }),
        ]),
        el('div', { className: 'form-group' }, [
          el('label', { for: 'inst-moneda', textContent: 'Moneda' }),
          el('select', { className: 'form-control', id: 'inst-moneda' }, [
            el('option', { value: 'PEN', textContent: 'PEN (S/)', selected: card.moneda !== 'USD' ? 'true' : undefined }),
            el('option', { value: 'USD', textContent: 'USD ($)', selected: card.moneda === 'USD' ? 'true' : undefined }),
          ]),
        ]),
      ]),
      el('div', { className: 'form-grid-2' }, [
        el('div', { className: 'form-group' }, [
          el('label', { for: 'inst-tot', textContent: 'Total cuotas' }),
          el('input', { type: 'number', min: '1', max: '60', value: '6', className: 'form-control', id: 'inst-tot', required: 'true' }),
        ]),
        el('div', { className: 'form-group' }, [
          el('label', { for: 'inst-pag', textContent: 'Ya pagadas' }),
          el('input', { type: 'number', min: '0', max: '59', value: '0', className: 'form-control', id: 'inst-pag' }),
        ]),
      ]),
      el('button', { type: 'submit', className: 'btn' }, [el('i', { className: 'fa-solid fa-plus' }), 'Guardar compra en cuotas']),
    ]);

    form.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const resp = await apiFetch(`/tarjetas/${encodeURIComponent(card.id)}/cuotas`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          descripcion: $('inst-desc').value.trim(),
          monto_total: parseFloat($('inst-total').value),
          moneda: $('inst-moneda').value,
          cuotas_totales: parseInt($('inst-tot').value, 10),
          cuotas_pagadas: parseInt($('inst-pag').value || '0', 10) || 0,
          fecha_compra: fechaHoyLima(),
        }),
      });
      if (!resp.ok) {
        showToast(await parseErrorDetail(resp, 'No pude guardar las cuotas.'), 'error');
        return;
      }
      closeActionSheet();
      showToast('Compra en cuotas agregada.', 'success');
      await cargarDatos();
    });
    openActionSheet(`Nueva cuota · ${card.nombre}`, form);
  }

  function renderCards() {
    const data = state.cardsData || { tarjetas: [], cuota_mensual_pen: 0, cuota_mensual_usd: 0, saldo_pendiente_pen: 0, saldo_pendiente_usd: 0 };
    if ($('cards-monthly-pen')) $('cards-monthly-pen').textContent = fmtMoney(data.cuota_mensual_pen || 0, 'PEN');
    if ($('cards-monthly-usd')) $('cards-monthly-usd').textContent = fmtMoney(data.cuota_mensual_usd || 0, 'USD');
    if ($('cards-pending-total')) {
      const parts = [];
      if ((data.saldo_pendiente_pen || 0) > 0 || (data.saldo_pendiente_usd || 0) === 0) parts.push(fmtMoney(data.saldo_pendiente_pen || 0, 'PEN'));
      if ((data.saldo_pendiente_usd || 0) > 0) parts.push(fmtMoney(data.saldo_pendiente_usd || 0, 'USD'));
      $('cards-pending-total').textContent = parts.join(' + ');
    }

    const box = $('cards-container');
    if (!box) return;
    clearNode(box);
    const cards = data.tarjetas || [];
    if (cards.length === 0) {
      box.appendChild(el('div', { className: 'empty-state' }, [
        el('i', { className: 'fa-solid fa-credit-card' }),
        el('span', { textContent: 'Registra tus tarjetas (BCP, Interbank, BBVA, CMR...) para controlar cierre, pago y cuotas.' }),
      ]));
      return;
    }

    for (const c of cards) {
      const soonCls = c.dias_para_pago <= 3 ? 'overdue' : c.dias_para_pago <= 7 ? 'paused' : 'soon';
      const instNodes = (c.cuotas || []).map((it) =>
        el('div', { className: 'installment-mini-row' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title', style: 'font-size:0.86rem;', textContent: `${it.descripcion} (${it.cuotas_pagadas}/${it.cuotas_totales})` }),
            el('div', { className: 'row-meta tabular', textContent: `${fmtMoney(it.monto_cuota, it.moneda)}/mes · Pendiente ${fmtMoney(it.saldo_pendiente, it.moneda)}` }),
          ]),
          el('div', { className: 'row-right' }, [
            el('button', {
              type: 'button',
              className: 'btn btn-secondary btn-sm',
              onClick: async () => {
                const r = await apiFetch(`/tarjetas/cuotas/${encodeURIComponent(it.id)}/pagar`, {
                  method: 'POST',
                  headers: { 'Content-Type': 'application/json' },
                  body: JSON.stringify({ medio_pago: 'Transferencia', registrar_en_flujo: true }),
                });
                if (r.ok) { showToast(`Cuota de ${it.descripcion} pagada y registrada.`, 'success'); cargarDatos(); }
              },
            }, 'Pagar 1 cuota'),
            el('button', {
              type: 'button',
              className: 'icon-action-btn danger',
              title: 'Eliminar cuota',
              onClick: async () => {
                const r = await apiFetch(`/tarjetas/cuotas/${encodeURIComponent(it.id)}`, { method: 'DELETE' });
                if (r.ok) { showToast('Cuota eliminada.', 'info'); cargarDatos(); }
              },
            }, el('i', { className: 'fa-solid fa-xmark' })),
          ]),
        ])
      );

      box.appendChild(el('article', { className: 'list-row card-block' }, [
        el('div', { className: 'debt-card-head' }, [
          el('div', { className: 'row-text' }, [
            el('div', { className: 'row-title' }, [
              document.createTextNode(`💳 ${c.nombre}${c.banco ? ` · ${c.banco}` : ''} `),
              el('span', { className: `pill-badge ${soonCls} tabular`, textContent: `Pago en ${c.dias_para_pago}d (${c.proximo_pago})` }),
            ]),
            el('div', { className: 'row-meta tabular', textContent: `Cierre día ${c.dia_cierre} · Pago día ${c.dia_pago}${c.linea_credito > 0 ? ` · Línea ${fmtMoney(c.linea_credito, c.moneda)}` : ''}` }),
          ]),
          el('div', { className: 'row-right' }, [
            el('button', { type: 'button', className: 'btn btn-sm', onClick: () => openAddInstallmentModal(c) }, [el('i', { className: 'fa-solid fa-plus' }), 'Cuota']),
            el('button', {
              type: 'button',
              className: 'icon-action-btn danger',
              title: 'Eliminar tarjeta',
              onClick: async () => {
                const r = await apiFetch(`/tarjetas/${encodeURIComponent(c.id)}`, { method: 'DELETE' });
                if (r.ok) { showToast('Tarjeta eliminada.', 'info'); cargarDatos(); }
              },
            }, el('i', { className: 'fa-solid fa-trash' })),
          ]),
        ]),
        instNodes.length > 0
          ? el('div', { className: 'card-installments-list' }, instNodes)
          : el('div', { className: 'helper-note', style: 'margin:0;', textContent: 'Sin compras en cuotas activas en esta tarjeta.' }),
      ]));
    }
  }

  $('card-form')?.addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const resp = await apiFetch('/tarjetas', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        nombre: $('card-nombre').value.trim(),
        banco: $('card-banco').value.trim(),
        dia_cierre: parseInt($('card-cierre').value, 10),
        dia_pago: parseInt($('card-pago').value, 10),
        linea_credito: parseFloat($('card-linea').value || '0') || 0,
        moneda: $('card-moneda').value,
      }),
    });
    if (!resp.ok) {
      showToast(await parseErrorDetail(resp, 'No pude guardar la tarjeta.'), 'error');
      return;
    }
    $('card-form').reset();
    showToast('Tarjeta guardada.', 'success');
    await cargarDatos();
  });

  return {
    renderPeruInsights,
    renderBudgets,
    renderDebtsPro,
    renderGoals,
    renderCards,
  };
}

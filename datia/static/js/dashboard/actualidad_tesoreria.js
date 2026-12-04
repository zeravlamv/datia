/**
 * Actualidad Tesorería Logic
 * Handles data fetching and rendering for the Treasury Dashboard.
 */

async function loadTesoreriaData() {
    // 1. Context
    const selEmp = document.getElementById('sel-empresa');
    const selEje = document.getElementById('sel-ejercicio');
    let empresa = selEmp && selEmp.value ? selEmp.value : ((typeof currEmpresa !== 'undefined' && currEmpresa) ? currEmpresa : (new URLSearchParams(window.location.search).get('empresa') || ''));
    let ejercicio = selEje && selEje.value ? selEje.value : ((typeof currEjercicio !== 'undefined' && currEjercicio) ? currEjercicio : (new URLSearchParams(window.location.search).get('ejercicio') || ''));
    empresa = String(empresa || '').trim();
    ejercicio = String(ejercicio || '').trim();

    console.log(`[Tesoreria] Loading for ${empresa}/${ejercicio}`);

    if (!empresa || !ejercicio) {
        console.warn("[Tesoreria] Context not ready");
        setTimeout(() => { try { loadTesoreriaData(); } catch (_) {} }, 250);
        return;
    }

    // Show Loading state if needed
    // ...

    try {
        const corte = window.tesoreriaCorte || 'auto';
        const url = `/api/financial/treasury?empresa=${encodeURIComponent(empresa)}&ejercicio=${encodeURIComponent(ejercicio)}&corte=${encodeURIComponent(corte)}`;
        console.log(`[Tesoreria] Fetching ${url}`);
        const extras = ['extra-pendiente-cobro','extra-impagados','extra-dias-cobro','extra-pendiente-pago'];
        extras.forEach(id => { const el = document.getElementById(id); if (el) el.textContent = 'Calculando…'; });
        const response = await fetch(url);
        const data = await response.json();
        console.log("[Tesoreria] Data received:", data);

        if (data && data.meta && data.meta.data_available) {
            console.log("[Tesoreria] Rendering KPIs...");
            renderTesoreriaKPIs(data.kpis, data.aging);
            renderTesoreriaCharts(data.charts);
            if (window.cacheAgingData) window.cacheAgingData(data.aging);
            if (window.renderAgingReceivablesChart) window.renderAgingReceivablesChart(data.aging);
            if (window.renderAgingPayablesChart) window.renderAgingPayablesChart(data.aging);
            if (window.ensureTesoreriaPolling) window.ensureTesoreriaPolling();
            renderTesoreriaEvolution(empresa, ejercicio);
            const corteReal = (data.meta && data.meta.corte) || corte;
            guardarSnapshotInforme(empresa, ejercicio, corteReal, data, true);
            await loadTesoreriaForecast(empresa, ejercicio);
        } else {
            console.warn("[Tesoreria] No treasury data available (meta.data_available is false/missing)");
            if (data) console.warn("Meta:", data.meta);
            const ids = ['kpi-pendiente-cobro','kpi-impagados','kpi-dias-cobro','kpi-pendiente-pago','kpi-ratio-cobro','kpi-ratio-pago','kpi-ratio-tesoreria','kpi-ratio-endeudamiento'];
            ids.forEach(id => { const el = document.getElementById(id); if (el) el.textContent = 'Sin datos'; });
            ['extra-pendiente-cobro','extra-impagados','extra-dias-cobro','extra-pendiente-pago'].forEach(id => { const el = document.getElementById(id); if (el) el.textContent = '—'; });
            ['chart-tesoreria-clientes','chart-tesoreria-proveedores','chart-tesoreria-bancos','chart-tesoreria-evolucion'].forEach(id => {
                const dom = document.getElementById(id);
                if (!dom) return;
                const inst = window.echarts ? echarts.getInstanceByDom(dom) : null;
                if (inst) inst.dispose();
                dom.innerText = 'Sin datos';
            });
        }
    } catch (error) {
        console.error("Error loading treasury data:", error);
        showToast("Error al cargar tesorería", "error");
    }
}

function renderTesoreriaKPIs(kpis, aging) {
    if (!kpis) return;

    // Formatters
    const fmtMoney = (v) => new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR' }).format(v);
    const fmtNum = (v) => new Intl.NumberFormat('es-ES', { maximumFractionDigits: 2 }).format(v);

    document.getElementById('kpi-pendiente-cobro').textContent = fmtMoney(kpis.receivables);
    const vencidoLargo = aging && aging.receivables ? Number(aging.receivables['vencido_>90'] || 0) : 0;
    document.getElementById('kpi-impagados').textContent = fmtMoney(vencidoLargo);
    const diasCobro = document.getElementById('kpi-dias-cobro');
    if (diasCobro) diasCobro.textContent = kpis.dso == null ? 'Sin saldo' : fmtNum(kpis.dso) + ' días';
    document.getElementById('kpi-pendiente-pago').textContent = fmtMoney(kpis.payables);
    const cashEl = document.getElementById('kpi-cash');
    if (cashEl) cashEl.textContent = fmtMoney(kpis.cash || 0);
    const wcEl = document.getElementById('kpi-wc');
    if (wcEl) wcEl.textContent = fmtMoney(kpis.working_capital || 0);

    const diasPago = document.getElementById('kpi-ratio-cobro');
    if (diasPago) diasPago.textContent = kpis.dpo == null ? 'Sin saldo' : fmtNum(kpis.dpo) + ' días';
    const saldoCli = document.getElementById('kpi-ratio-pago');
    if (saldoCli) saldoCli.textContent = fmtMoney(kpis.saldo_clientes || 0);
    const saldoProv = document.getElementById('extra-saldo-proveedores');
    if (saldoProv) saldoProv.textContent = 'Proveedores 40 y 41: ' + fmtMoney(kpis.saldo_proveedores || 0);

    const liqEl = document.getElementById('kpi-ratio-tesoreria');
    if (liqEl) liqEl.textContent = kpis.liquidez == null ? 'Sin saldo' : fmtNum(kpis.liquidez);

    const endEl = document.getElementById('kpi-ratio-endeudamiento');
    if (endEl) endEl.textContent = kpis.endeudamiento == null ? 'Sin saldo' : fmtNum(kpis.endeudamiento);
    const corteFecha = document.getElementById('corte-fecha');
    if (corteFecha) {
        const modo = kpis.corte === 'hoy' ? 'A hoy' : 'A cierre del ejercicio';
        corteFecha.textContent = kpis.fecha_corte ? `${modo}: ${kpis.fecha_corte}` : modo;
    }

    // Extras: suma total del campo Importe (Cartera)
    try {
        const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
        const textoRetraso = (dias) => {
            if (dias == null) return 'Sin vencimiento para el retraso medio';
            const n = Math.abs(Math.round(Number(dias)));
            if (n < 1) return 'El vencimiento medio cae en la fecha de corte';
            if (Number(dias) > 0) return 'Retraso medio: ' + n + ' días';
            return 'Por vencer, de media: ' + n + ' días';
        };
        const baseVentas = kpis.ventas ? 'Ventas: ' + fmtMoney(kpis.ventas) : 'Sin ventas cargadas';
        const baseCompras = kpis.compras ? 'Compras: ' + fmtMoney(kpis.compras) : 'Sin compras cargadas';
        setTxt('extra-pendiente-cobro', 'Saldo contable grupo 43: ' + fmtMoney(kpis.saldo_clientes || 0));
        setTxt('extra-dias-cobro', baseVentas + '. ' + textoRetraso(kpis.retraso_cobro));
        setTxt('extra-dias-pago', baseCompras + '. ' + textoRetraso(kpis.retraso_pago));
        setTxt('extra-pendiente-pago', 'Saldo contable grupos 40 y 41: ' + fmtMoney(kpis.saldo_proveedores || 0));
        const ov = aging && aging.receivables ? aging.receivables : null;
        const rotulos = [
            ['vencido_>90', 'Vencido >90'],
            ['vencido_61-90', 'Vencido 61-90'],
            ['vencido_31-60', 'Vencido 31-60'],
            ['vencido_0-30', 'Vencido 0-30'],
            ['por_vencer_0-30', 'Por vencer 0-30'],
            ['por_vencer_31-60', 'Por vencer 31-60'],
            ['por_vencer_61-90', 'Por vencer 61-90'],
            ['por_vencer_>90', 'Por vencer >90'],
        ];
        if (ov) {
            const el = document.getElementById('extra-impagados');
            if (el) {
                const html = rotulos
                    .filter(([clave]) => Math.abs(Number(ov[clave] || 0)) > 0.5)
                    .map(([clave, rotulo]) => `<span class="aging-amount" data-bucket="${clave}">${rotulo}: ${fmtMoney(ov[clave] || 0)}</span>`)
                    .join(' • ') || 'Sin vencimientos';
                el.innerHTML = html;
                if (!el.dataset.boundClick) {
                    el.addEventListener('click', (ev) => {
                        const target = ev.target.closest('.aging-amount');
                        if (!target) return;
                        const bucket = target.getAttribute('data-bucket');
                        if (!bucket) return;
                        openCarteraBucketModal(bucket);
                    }, { passive: true });
                    el.dataset.boundClick = '1';
                }
            }
        } else {
            const el = document.getElementById('extra-impagados');
            if (el) el.textContent = '—';
        }
    } catch (e) {
        const el = document.getElementById('extra-impagados');
        if (el) el.textContent = '—';
        console.warn("[Tesoreria] Extras render error:", e);
    }

    // Warning discreto: diferencias contable vs cartera (cobro/pago)
    try {
        const warnCobro = !!kpis.descuadre_cobro;
        const warnPago = !!kpis.descuadre_pago;
        const elCobro = document.getElementById('warn-pendiente-cobro');
        const elPago = document.getElementById('warn-pendiente-pago');
        if (elCobro) elCobro.classList.toggle('visible', warnCobro);
        if (elPago) elPago.classList.toggle('visible', warnPago);
    } catch (e) {
        console.warn("[Tesoreria] Warn compute error:", e);
    }
}

// Modal detalle por cuenta contable (Pendiente de cobro)
function openReceivablesBreakdownModal() {
    const empresa = document.getElementById('sel-empresa').value;
    const ejercicio = document.getElementById('sel-ejercicio').value;
    let overlay = document.getElementById('treasury-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'treasury-overlay';
        overlay.className = 'treasury-overlay';
        overlay.innerHTML = `
            <div class="treasury-modal" role="dialog" aria-modal="true" aria-labelledby="treasury-title">
                <div class="treasury-header">
                    <div id="treasury-title">Detalle por cuenta (Clientes 43*)</div>
                    <button class="treasury-close" onclick="document.getElementById('treasury-overlay').style.display='none'" aria-label="Cerrar">×</button>
                </div>
                <div class="treasury-actions">
                    <button id="treasury-back" class="kpi-detail-chip" type="button" aria-label="Volver" style="display:none;">Atrás</button>
                    <button id="treasury-close-2" class="kpi-detail-chip" type="button" aria-label="Cerrar modal" onclick="document.getElementById('treasury-overlay').style.display='none'">Cerrar</button>
                </div>
                <div class="treasury-breadcrumb" id="treasury-breadcrumb"></div>
                <div class="treasury-meta">
                    <span class="label">Cartera:</span> <span id="treasury-cartera-total">--</span>
                    <span class="sep">•</span>
                    <span class="label">Saldos:</span> <span id="treasury-contable-total">--</span>
                    <span class="sep">•</span>
                    <span class="label">Dif.:</span> <span id="treasury-diff-total">--</span>
                </div>
                <div class="treasury-body">
                    <div id="treasury-loading">Cargando…</div>
                    <table class="treasury-table" id="treasury-table" style="display:none;">
                        <thead>
                            <tr><th>Cuenta</th><th>Descripción</th><th class="val">Saldo</th><th class="val">Cartera</th><th class="val">Dif.</th></tr>
                        </thead>
                        <tbody id="treasury-tbody"></tbody>
                    </table>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);
    }
    overlay.style.display = 'flex';
    overlay.dataset.stack = JSON.stringify([{ parent: '43', level: 3, title: '43*' }]);
    const loading = document.getElementById('treasury-loading');
    const table = document.getElementById('treasury-table');
    const tbody = document.getElementById('treasury-tbody');
    const metaSpan = document.getElementById('treasury-cartera-total');
    const fmtMoney = (v) => new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR' }).format(v);
    if (tbody) tbody.innerHTML = '';
    if (loading) loading.style.display = 'block';
    if (table) table.style.display = 'none';
    try {
        const k = (window.cachedFinancialData && window.cachedFinancialData.kpis) ? window.cachedFinancialData.kpis : null;
        const val = k && typeof k.cartera_importe_cobros === 'number' ? k.cartera_importe_cobros : null;
        if (metaSpan && val !== null) metaSpan.textContent = fmtMoney(val);
        if (metaSpan && val === null) {
            fetch(`/api/financial/treasury?empresa=${empresa}&ejercicio=${ejercicio}`)
                .then(r => r.json())
                .then(d => {
                    const v = (d && d.kpis && typeof d.kpis.cartera_importe_cobros === 'number') ? d.kpis.cartera_importe_cobros : 0;
                    metaSpan.textContent = fmtMoney(v);
                })
                .catch(() => {});
        }
    } catch {}
    loadReceivablesBreakdownInitial(empresa, ejercicio);
    const breadcrumb = document.getElementById('treasury-breadcrumb');
    const backBtn = document.getElementById('treasury-back');
    const fmtCrumb = () => {
        try {
            const stack = JSON.parse(overlay.dataset.stack || '[]');
            if (breadcrumb) {
                breadcrumb.innerHTML = stack.map((s, idx) => {
                    const label = s.title || s.parent;
                    return `<span class="crumb" data-idx="${idx}">${label}</span>${idx < stack.length-1 ? '<span class="sep">›</span>' : ''}`;
                }).join('');
                breadcrumb.querySelectorAll('.crumb').forEach(el => {
                    el.addEventListener('click', () => {
                        const targetIdx = parseInt(el.getAttribute('data-idx'), 10);
                        const st = JSON.parse(overlay.dataset.stack || '[]').slice(0, targetIdx+1);
                        overlay.dataset.stack = JSON.stringify(st);
                        const top = st[st.length-1];
                        if (st.length === 1) {
                            loadReceivablesBreakdownInitial(empresa, ejercicio);
                        } else {
                            loadReceivablesBreakdownDetail(empresa, ejercicio, top.parent, top.level);
                        }
                        backBtn.style.display = st.length > 1 ? 'inline-flex' : 'none';
                        fmtCrumb();
                    });
                });
            }
        } catch {}
    };
    fmtCrumb();
    if (backBtn) {
        backBtn.addEventListener('click', () => {
            try {
                const st = JSON.parse(overlay.dataset.stack || '[]');
                if (st.length <= 1) return;
                const newStack = st.slice(0, st.length-1);
                overlay.dataset.stack = JSON.stringify(newStack);
                const top = newStack[newStack.length-1];
                if (newStack.length === 1) {
                    loadReceivablesBreakdownInitial(empresa, ejercicio);
                } else {
                    loadReceivablesBreakdownDetail(empresa, ejercicio, top.parent, top.level);
                }
                backBtn.style.display = newStack.length > 1 ? 'inline-flex' : 'none';
                fmtCrumb();
            } catch {}
        });
    }
    tbody.addEventListener('click', (e) => {
        const tr = e.target.closest('tr[data-code]');
        if (!tr) return;
        const code = tr.getAttribute('data-code');
        if (code && code.length === 3) {
            loadReceivablesBreakdownFlat(empresa, ejercicio, code);
        } else {
            const nextLevel = 7;
            loadReceivablesBreakdownDetail(empresa, ejercicio, code, nextLevel);
        }
        try {
            const st = JSON.parse(overlay.dataset.stack || '[]');
            const pushItem = code && code.length === 3 ? { parent: code, level: 'flat', title: code } : { parent: code, level: 7, title: code };
            st.push(pushItem);
            overlay.dataset.stack = JSON.stringify(st);
            if (backBtn) backBtn.style.display = 'inline-flex';
        } catch {}
        fmtCrumb();
    }, { passive: true });
}

function openCarteraBucketModal(bucket) {
    const empresa = document.getElementById('sel-empresa').value;
    const ejercicio = document.getElementById('sel-ejercicio').value;
    let overlay = document.getElementById('bucket-overlay');
    if (!overlay) {
        overlay = document.createElement('div');
        overlay.id = 'bucket-overlay';
        overlay.className = 'treasury-overlay';
        overlay.innerHTML = `
            <div class="treasury-modal" role="dialog" aria-modal="true" aria-labelledby="bucket-title">
                <div class="treasury-header">
                    <div id="bucket-title">Clientes por periodo ${bucket}</div>
                    <button class="treasury-close" onclick="document.getElementById('bucket-overlay').style.display='none'" aria-label="Cerrar">×</button>
                </div>
                <div class="treasury-meta"><span class="label">Total periodo:</span> <span id="bucket-total">--</span></div>
                <div class="treasury-body">
                    <div id="bucket-loading">Cargando…</div>
                    <table class="treasury-table" id="bucket-table" style="display:none;">
                        <thead><tr><th>Cliente</th><th class="val">Importe</th></tr></thead>
                        <tbody id="bucket-tbody"></tbody>
                    </table>
                </div>
            </div>
        `;
        document.body.appendChild(overlay);
    } else {
        const title = overlay.querySelector('#bucket-title');
        if (title) title.textContent = `Clientes por periodo ${bucket}`;
    }
    overlay.style.display = 'flex';
    const loading = document.getElementById('bucket-loading');
    const table = document.getElementById('bucket-table');
    const tbody = document.getElementById('bucket-tbody');
    if (tbody) tbody.innerHTML = '';
    if (loading) loading.style.display = 'block';
    if (table) table.style.display = 'none';
    const corte = window.tesoreriaCorte || 'auto';
    fetch(`/api/financial/treasury/cartera_clients_bucket?empresa=${empresa}&ejercicio=${ejercicio}&bucket=${encodeURIComponent(bucket)}&corte=${encodeURIComponent(corte)}`)
        .then(r => r.json())
        .then(json => {
            const rows = Array.isArray(json.rows) ? json.rows : [];
            const fmtMoney = (v) => new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR' }).format(v);
            let total = 0.0;
            rows.forEach(row => {
                const tr = document.createElement('tr');
                tr.innerHTML = `<td>${row.name || row.code}</td><td class="val">${fmtMoney(row.value || 0)}</td>`;
                tbody.appendChild(tr);
                total += parseFloat(row.value || 0);
            });
            const ttl = document.getElementById('bucket-total');
            if (ttl) ttl.textContent = fmtMoney(total);
            if (rows.length === 0) {
                const tr = document.createElement('tr');
                tr.innerHTML = `<td colspan="2" class="val">Sin datos</td>`;
                tbody.appendChild(tr);
            }
        })
        .catch(e => {
            if (loading) loading.textContent = 'Error al cargar clientes';
            console.error("Bucket clients error", e);
        })
        .finally(() => {
            if (loading) loading.style.display = 'none';
            if (table) table.style.display = 'table';
        });
}

function populateReceivablesTable(rows, empresa, ejercicio) {
    const loading = document.getElementById('treasury-loading');
    const table = document.getElementById('treasury-table');
    const tbody = document.getElementById('treasury-tbody');
    const fmtMoney = (v) => new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR' }).format(v);
    if (tbody) tbody.innerHTML = '';
    (rows || []).forEach(row => {
        const tr = document.createElement('tr');
        tr.setAttribute('data-code', row.cuenta);
        tr.innerHTML = `<td>${row.cuenta}</td><td>${row.descripcion || ''}</td><td class="val">${fmtMoney(row.saldo || 0)}</td><td class="val cartera-val">--</td><td class="val dif-val">--</td>`;
        tbody.appendChild(tr);
    });
    const codes = (rows || []).map(r => r.cuenta).join(',');
    const metaCartera = document.getElementById('treasury-cartera-total');
    const metaContable = document.getElementById('treasury-contable-total');
    const metaDiff = document.getElementById('treasury-diff-total');
    let contableTotal = 0.0;
    (rows || []).forEach(r => { contableTotal += parseFloat(r.saldo || 0); });
    if (metaContable) metaContable.textContent = fmtMoney(contableTotal);
    fetch(`/api/financial/treasury/cartera_importe_codes?empresa=${empresa}&ejercicio=${ejercicio}&codes=${encodeURIComponent(codes)}`)
        .then(r => r.json())
        .then(json => {
            const map = json && json.map ? json.map : {};
            let carteraTotal = 0.0;
            document.querySelectorAll('#treasury-tbody tr').forEach(tr => {
                const code = tr.getAttribute('data-code');
                const val = parseFloat(map[code] || 0);
                carteraTotal += val;
                const td = tr.querySelector('.cartera-val');
                if (td) td.textContent = fmtMoney(val);
                const saldoText = tr.children[2]?.textContent || '0';
                const saldoNum = Number(saldoText.replace(/\./g,'').replace(',', '.').replace(/[^\d.-]/g,'')) || 0;
                const diff = saldoNum - val;
                const tdDiff = tr.querySelector('.dif-val');
                if (tdDiff) tdDiff.textContent = fmtMoney(diff);
            });
            if (metaCartera) metaCartera.textContent = fmtMoney(carteraTotal);
            if (metaDiff) metaDiff.textContent = fmtMoney(contableTotal - carteraTotal);
        })
        .catch(() => {
            // Leave placeholders
        })
        .finally(() => {
            if (loading) loading.style.display = 'none';
            if (table) table.style.display = 'table';
        });
}

function loadReceivablesBreakdownInitial(empresa, ejercicio) {
    const loading = document.getElementById('treasury-loading');
    const table = document.getElementById('treasury-table');
    if (loading) loading.style.display = 'block';
    if (table) table.style.display = 'none';
    fetch(`/api/financial/treasury/receivables_breakdown?empresa=${empresa}&ejercicio=${ejercicio}&level=3`)
        .then(r => r.json())
        .then(json => populateReceivablesTable(Array.isArray(json.rows) ? json.rows : [], empresa, ejercicio))
        .catch(e => {
            if (loading) loading.textContent = 'Error al cargar detalle';
            console.error("Receivables breakdown error", e);
        });
}

function loadReceivablesBreakdownDetail(empresa, ejercicio, parent, level) {
    const loading = document.getElementById('treasury-loading');
    const table = document.getElementById('treasury-table');
    if (loading) loading.style.display = 'block';
    if (table) table.style.display = 'none';
    fetch(`/api/financial/treasury/receivables_breakdown_detail?empresa=${empresa}&ejercicio=${ejercicio}&parent=${encodeURIComponent(parent)}&level=${level}`)
        .then(r => r.json())
        .then(json => populateReceivablesTable(Array.isArray(json.rows) ? json.rows : [], empresa, ejercicio))
        .catch(e => {
            if (loading) loading.textContent = 'Error al cargar subcuentas';
            console.error("Receivables breakdown detail error", e);
        });
}

function loadReceivablesBreakdownFlat(empresa, ejercicio, parent) {
    const loading = document.getElementById('treasury-loading');
    const table = document.getElementById('treasury-table');
    if (loading) loading.style.display = 'block';
    if (table) table.style.display = 'none';
    fetch(`/api/financial/treasury/receivables_breakdown_flat?empresa=${empresa}&ejercicio=${ejercicio}&parent=${encodeURIComponent(parent)}`)
        .then(r => r.json())
        .then(json => populateReceivablesTable(Array.isArray(json.rows) ? json.rows : [], empresa, ejercicio))
        .catch(e => {
            if (loading) loading.textContent = 'Error al cargar desglose máximo';
            console.error("Receivables breakdown flat error", e);
        });
}
document.addEventListener('DOMContentLoaded', () => {
    const card = document.getElementById('card-pendiente-cobro');
    if (card) {
        card.addEventListener('click', openReceivablesBreakdownModal);
        card.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                openReceivablesBreakdownModal();
            }
        });
    }
    const mark = document.getElementById('mark-pendiente-cobro');
    if (mark) {
        mark.addEventListener('click', (e) => {
            e.stopPropagation();
            openReceivablesBreakdownModal();
        });
        mark.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' || e.key === ' ') {
                e.preventDefault();
                e.stopPropagation();
                openReceivablesBreakdownModal();
            }
        });
    }
});

function notaConcentracion(id, nota) {
    const el = document.getElementById(id);
    if (!el) return;
    if (!nota || !nota.mayor) {
        el.textContent = '';
        return;
    }
    const pct = new Intl.NumberFormat('es-ES', { maximumFractionDigits: 1 }).format(nota.pct_cinco || 0);
    el.textContent = 'Los cinco primeros suman el ' + pct + ' %. El mayor es ' + nota.mayor + '.';
}

function renderTesoreriaCharts(charts) {
    if (!charts) return;
    notaConcentracion('nota-clientes', charts.concentracion_clientes);
    notaConcentracion('nota-proveedores', charts.concentracion_proveedores);

    // 1. Clients
    renderBarChartTesoreria('chart-tesoreria-clientes', charts.top_clients, '#3b82f6');

    // 2. Suppliers
    renderBarChartTesoreria('chart-tesoreria-proveedores', charts.top_suppliers, '#ef4444');

    // 3. Banks
    const banks = Array.isArray(charts.banks) ? charts.banks.filter(it => {
        const code = String(it.code || '').trim();
        const val = Math.round(Number(it.value) || 0);
        return code.startsWith('57') && val !== 0;
    }) : [];
    renderBarChartTesoreria('chart-tesoreria-bancos', banks, '#10b981');
}

function renderBarChartTesoreria(domId, dataList, color) {
    const chartDom = document.getElementById(domId);
    if (!chartDom) return;

    if (!Array.isArray(dataList) || dataList.length === 0) {
        const inst = window.echarts ? echarts.getInstanceByDom(chartDom) : null;
        if (inst) inst.dispose();
        chartDom.innerText = 'Sin datos';
        return;
    }
    const myChart = echarts.init(chartDom);

    const names = dataList.map(item => item.name);
    const values = dataList.map(item => item.value);

    const option = {
        tooltip: { trigger: 'axis' },
        grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
        xAxis: { type: 'category', data: names, axisLabel: { rotate: 45, interval: 0, fontSize: 10, width: 90, overflow: 'truncate' } },
        yAxis: { type: 'value' },
        series: [{
            data: values,
            type: 'bar',
            itemStyle: { color: color }
        }]
    };
    myChart.setOption(option);

    // Resize observer
    new ResizeObserver(() => myChart.resize()).observe(chartDom);
}

async function renderTesoreriaEvolution(empresa, ejercicio) {
    // Fetch Monthly KPIs for Line Chart
    try {
        const response = await fetch(`/api/financial/monthly_kpis?empresa=${empresa}&ejercicio=${ejercicio}`);
        const data = await response.json();

        const chartDom = document.getElementById('chart-tesoreria-evolucion');
        if (!chartDom) return;
        const myChart = echarts.init(chartDom);

        const option = {
            tooltip: { trigger: 'axis' },
            legend: { data: ['Ingresos', 'Gastos'] },
            grid: { left: '3%', right: '4%', bottom: '3%', containLabel: true },
            xAxis: { type: 'category', data: data.labels },
            yAxis: { type: 'value' },
            series: [
                { name: 'Ingresos', type: 'line', data: data.ingresos, smooth: true, itemStyle: { color: '#3b82f6' } },
                { name: 'Gastos', type: 'line', data: data.gastos, smooth: true, itemStyle: { color: '#ef4444' } }
            ]
        };
        myChart.setOption(option);
        new ResizeObserver(() => myChart.resize()).observe(chartDom);

    } catch (e) {
        console.error("Error evolution", e);
    }
}

async function loadTesoreriaForecast(empresa, ejercicio) {
    try {
        const q = `?empresa=${empresa}&ejercicio=${ejercicio}`;
        const res = await fetch(`/api/financial/treasury/forecast${q}`);
        if (!res.ok) return;
        const json = await res.json();
        if (window.tesoreriaInforme) window.tesoreriaInforme.forecast = json;
        renderTesoreriaForecast(json);
    } catch (e) {
        console.error("Error forecast", e);
    }
}

function renderTesoreriaForecast(data) {
    const dom = document.getElementById('tes-chart-forecast');
    if (!dom) return;
    const titulo = document.getElementById('tes-forecast-titulo');
    if (titulo) titulo.textContent = data && data.sin_futuro ? (data.aviso || 'Vencimientos del ejercicio por mes') : 'Previsión de Flujo de Caja (6 Meses)';
    const noData = (!data || !Array.isArray(data.forecast) || data.forecast.length === 0 || data.forecast.every(x => !x || (((x.inflow || 0) === 0) && ((x.outflow || 0) === 0) && ((x.balance || 0) === 0))));
    if (noData) {
        const emp = document.getElementById('sel-empresa')?.value || currEmpresa;
        const eje = document.getElementById('sel-ejercicio')?.value || currEjercicio;
        fetch(`/api/financial/treasury?empresa=${emp}&ejercicio=${eje}`).then(r => r.ok ? r.json() : null).then(snap => {
            const cash = (snap && snap.kpis && typeof snap.kpis.cash === 'number') ? snap.kpis.cash : (typeof snap?.cash === 'number' ? snap.cash : 0);
            if (cash > 0) {
                let chart = echarts.getInstanceByDom(dom);
                if (chart) chart.dispose();
                chart = echarts.init(dom, null, { renderer: 'svg' });
                const labels = Array.from({ length: 6 }).map((_, i) => `Mes ${i + 1}`);
                const zero = Array(labels.length).fill(0);
                const bal = Array(labels.length).fill(cash);
                chart.setOption({
                    backgroundColor: 'transparent',
                    legend: { textStyle: { color: '#9ca3af' }, top: 0 },
                    grid: { left: '3%', right: '4%', bottom: '3%', top: '15%', containLabel: true },
                    xAxis: { type: 'category', data: labels, axisLabel: { color: '#9ca3af' }, axisLine: { lineStyle: { color: '#374151' } } },
                    yAxis: [{ type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } }, { type: 'value', axisLabel: { color: '#3b82f6' }, splitLine: { show: false } }],
                    series: [
                        { name: 'Cobros', type: 'bar', stack: 'flow', data: zero, itemStyle: { color: '#10b981' } },
                        { name: 'Pagos', type: 'bar', stack: 'flow', data: zero, itemStyle: { color: '#ef4444' } },
                        { name: 'Saldo Proyectado', type: 'line', yAxisIndex: 1, data: bal, itemStyle: { color: '#3b82f6' }, lineStyle: { width: 3 }, symbol: 'circle', symbolSize: 6 }
                    ]
                });
                new ResizeObserver(() => chart.resize()).observe(dom);
            } else {
                dom.innerText = 'Sin datos';
            }
        }).catch(() => { dom.innerText = 'Sin datos'; });
        return;
    }
    let chart = echarts.getInstanceByDom(dom);
    if (chart) chart.dispose();
    chart = echarts.init(dom, null, { renderer: 'svg' });
    const labels = data.forecast.map(x => x.period);
    const inflows = data.forecast.map(x => x.inflow || 0);
    const outflows = data.forecast.map(x => x.outflow || 0);
    const balance = data.forecast.map(x => x.balance || 0);
    const series = [
        { name: 'Cobros', type: 'bar', data: inflows, itemStyle: { color: '#10b981' } },
        { name: 'Pagos', type: 'bar', data: outflows, itemStyle: { color: '#ef4444' } },
    ];
    if (!data.sin_futuro) {
        series[0].stack = 'flow';
        series[1].stack = 'flow';
        series.push({ name: 'Saldo Proyectado', type: 'line', yAxisIndex: 1, data: balance, itemStyle: { color: '#3b82f6' }, lineStyle: { width: 3 }, symbol: 'circle', symbolSize: 6 });
    }
    chart.setOption({
        backgroundColor: 'transparent',
        legend: { data: series.map(item => item.name), textStyle: { color: '#9ca3af' }, top: 0 },
        grid: { left: '3%', right: '4%', bottom: '3%', top: '15%', containLabel: true },
        xAxis: { type: 'category', data: labels, axisLabel: { color: '#9ca3af' }, axisLine: { lineStyle: { color: '#374151' } } },
        yAxis: [{ type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } }, { type: 'value', axisLabel: { color: '#3b82f6' }, splitLine: { show: false } }],
        series: series,
    });
    new ResizeObserver(() => chart.resize()).observe(dom);
}
const TRAMOS_INFORME = [
    ['vencido_>90', 'Vencido >90'],
    ['vencido_61-90', 'Vencido 61-90'],
    ['vencido_31-60', 'Vencido 31-60'],
    ['vencido_0-30', 'Vencido 0-30'],
    ['por_vencer_0-30', 'Por vencer 0-30'],
    ['por_vencer_31-60', 'Por vencer 31-60'],
    ['por_vencer_61-90', 'Por vencer 61-90'],
    ['por_vencer_>90', 'Por vencer >90'],
];

function guardarSnapshotInforme(empresa, ejercicio, corte, data, activo) {
    const clave = String(empresa) + '|' + String(ejercicio);
    if (!window.tesoreriaInforme || window.tesoreriaInforme.clave !== clave) {
        window.tesoreriaInforme = { clave: clave, empresa: empresa, ejercicio: ejercicio, corte: corte, snapshots: {}, forecast: null };
    }
    if (activo) window.tesoreriaInforme.corte = corte;
    window.tesoreriaInforme.snapshots[corte] = data;
}

function eurosInforme(valor, origen) {
    const texto = new Intl.NumberFormat('es-ES', { style: 'currency', currency: 'EUR', minimumFractionDigits: 0, maximumFractionDigits: 0 }).format(Number(valor) || 0);
    if (!origen) return texto;
    if (!window.origenesInforme) window.origenesInforme = [];
    const id = window.origenesInforme.length;
    window.origenesInforme.push(origen);
    return '<button type="button" class="informe-importe" data-origen="' + id + '">' + texto + '</button>';
}

function origenEfectos(titulo, formula, filtro) {
    return { titulo: titulo, formula: formula, fuente: 'Cartera de efectos', consulta: Object.assign({ clase: 'efectos' }, filtro || {}) };
}

function origenCuentas(titulo, formula, grupo) {
    return { titulo: titulo, formula: formula, fuente: 'Acumulados contables', consulta: { clase: 'cuentas', grupo: grupo } };
}

function origenCalculo(titulo, formula, piezas, contexto) {
    const origen = { titulo: titulo, formula: formula, fuente: 'Cálculo del informe', piezas: piezas || [] };
    if (contexto) origen.contexto = contexto;
    return origen;
}

function origenCuentaUna(titulo, formula, cuenta, lado) {
    return { titulo: titulo, formula: formula, fuente: 'Acumulados contables', consulta: { clase: 'cuentas', cuenta: cuenta, lado: lado } };
}

function numeroInforme(valor, decimales) {
    return new Intl.NumberFormat('es-ES', { minimumFractionDigits: decimales, maximumFractionDigits: decimales }).format(Number(valor) || 0);
}

function escaparInforme(texto) {
    return String(texto || '').replace(/[&<>"']/g, (letra) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[letra]));
}

function fechaLargaInforme(iso) {
    if (!iso) return '';
    const partes = String(iso).slice(0, 10).split('-');
    const meses = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
    const dia = Number(partes[2]);
    const mes = meses[Number(partes[1]) - 1] || '';
    return dia + ' de ' + mes + ' de ' + partes[0];
}

function mesLargoInforme(periodo) {
    const partes = String(periodo || '').split('-');
    const meses = ['enero', 'febrero', 'marzo', 'abril', 'mayo', 'junio', 'julio', 'agosto', 'septiembre', 'octubre', 'noviembre', 'diciembre'];
    const mes = meses[Number(partes[1]) - 1] || periodo;
    return mes + ' de ' + (partes[0] || '');
}

function fraseRetrasoInforme(dias) {
    if (dias == null) return 'sin vencimiento fechado';
    const n = Math.abs(Number(dias));
    if (n < 0.5) return 'el vencimiento medio cae en la fecha de corte';
    if (Number(dias) > 0) return 'retraso medio de ' + numeroInforme(n, 1) + ' días';
    return 'el vencimiento medio cae ' + numeroInforme(n, 1) + ' días después del corte';
}

function tramosTextoInforme(mapa, total) {
    const partes = [];
    TRAMOS_INFORME.forEach(([clave, rotulo]) => {
        const importe = Number((mapa && mapa[clave]) || 0);
        if (importe <= 0.01) return;
        let frase = rotulo + ' ' + eurosInforme(importe);
        if (total > 0.01 && clave === 'vencido_>90') {
            frase = '<strong>' + rotulo + ' ' + eurosInforme(importe) + ' (' + numeroInforme(importe / total * 100, 1) + ' %)</strong>';
        }
        partes.push(frase);
    });
    return partes.length ? partes.join('; ') : 'sin importes en los tramos';
}

function cifrasInforme(info) {
    const data = info.snapshots[info.corte] || {};
    const kpis = data.kpis || {};
    const charts = data.charts || {};
    const cobro = Number(kpis.receivables || 0);
    const pago = Number(kpis.payables || 0);
    const caja = Number(kpis.cash || 0);
    const pct = (parte, total) => (total > 0.5 ? (parte / total) * 100 : null);
    const bancos = (charts.banks || []).slice().sort((a, b) => Math.abs(b.value) - Math.abs(a.value));
    const cuatro = bancos.slice(0, 4);
    const sumaCuatro = cuatro.reduce((acc, item) => acc + Number(item.value || 0), 0);
    const vencidoCobro = Number((data.aging && data.aging.receivables && data.aging.receivables['vencido_>90']) || 0);
    const vencidoPago = Number((data.aging && data.aging.payables && data.aging.payables['vencido_>90']) || 0);
    return {
        data: data,
        kpis: kpis,
        cobro: cobro,
        pago: pago,
        caja: caja,
        saldoCli: Number(kpis.saldo_clientes || 0),
        saldoProv: Number(kpis.saldo_proveedores || 0),
        vencidoCobro: vencidoCobro,
        vencidoPago: vencidoPago,
        pctVencidoCobro: pct(vencidoCobro, cobro),
        pctVencidoPago: pct(vencidoPago, pago),
        clientes: (charts.top_clients || []).slice(0, 5),
        proveedores: (charts.top_suppliers || []).slice(0, 5),
        bancos: bancos,
        cuatro: cuatro,
        sumaCuatro: sumaCuatro,
        pctBancos: pct(sumaCuatro, caja),
        concCli: charts.concentracion_clientes || {},
        concProv: charts.concentracion_proveedores || {},
        cubre: pago > 0.5 ? caja / pago : null,
    };
}

function fichaInforme(valor, titulo, detalle, tono, importante) {
    const clase = 'informe-cifra informe-cifra-' + (tono || 'neutro') + (importante ? ' informe-cifra-importante' : '');
    const sub = detalle ? '<div class="informe-cifra-det">' + detalle + '</div>' : '';
    return '<div class="' + clase + '"><div class="informe-cifra-val">' + valor + '</div><div class="informe-cifra-titulo">' + titulo + '</div>' + sub + '</div>';
}

function fichaBrecha(contable, cartera, lado) {
    const diferencia = Number(contable) - Number(cartera);
    const carteraMayor = diferencia < -0.5;
    return fichaInforme(
        eurosInforme(Math.abs(diferencia), origenCalculo(
            'Brecha de ' + lado,
            'Saldo contable menos el pendiente de la cartera. El indicador muestra el valor absoluto.',
            [{ nombre: 'Saldo contable', importe: contable }, { nombre: 'Pendiente de la cartera', importe: -cartera }]
        )),
        'Brecha de ' + lado,
        carteraMayor ? 'La cartera es mayor' : 'La contabilidad es mayor',
        carteraMayor ? 'alerta' : 'cobro',
        false
    );
}

function apartadoInforme(titulo, html) {
    if (!html) return '';
    return '<section class="informe-apartado"><h3 class="informe-apartado-titulo">' + titulo + '</h3>' + html + '</section>';
}

function tablaInforme(cabeceras, filas) {
    const cabeza = cabeceras.map((texto) => '<th>' + texto + '</th>').join('');
    const cuerpo = filas.filter(Boolean).map((fila) => {
        const tono = fila.tono ? ' class="informe-fila-' + fila.tono + '"' : '';
        return '<tr' + tono + '>' + fila.celdas.map((celda) => '<td>' + celda + '</td>').join('') + '</tr>';
    }).join('');
    return '<table class="informe-tabla"><thead><tr>' + cabeza + '</tr></thead><tbody>' + cuerpo + '</tbody></table>';
}

function cifraRetraso(dias) {
    if (dias == null) return '—';
    const n = numeroInforme(Math.abs(Number(dias)), 1);
    return Number(dias) < -0.5 ? '−' + n + ' d' : n + ' d';
}

function negrita(texto) {
    return '<strong>' + texto + '</strong>';
}

function textoInformeTesoreria(info) {
    window.origenesInforme = [];
    const c = cifrasInforme(info);
    const data = c.data;
    const kpis = c.kpis;
    const aging = data.aging || {};
    const sel = document.getElementById('sel-empresa');
    const nombre = sel && sel.selectedOptions && sel.selectedOptions[0] ? sel.selectedOptions[0].textContent.trim() : ('Empresa ' + info.empresa);
    const corteTxt = fechaLargaInforme(kpis.fecha_corte);
    const cobro = c.cobro;
    const pago = c.pago;
    const caja = c.caja;
    const saldoCli = c.saldoCli;
    const saldoProv = c.saldoProv;
    const clientes = c.clientes;
    const proveedores = c.proveedores;
    const cuatro = c.cuatro;
    const sumaCuatro = c.sumaCuatro;
    const concCli = c.concCli;
    const concProv = c.concProv;
    const meses = ((info.forecast && info.forecast.forecast) || []).filter((fila) => Math.abs(fila.inflow || 0) > 0.01 || Math.abs(fila.outflow || 0) > 0.01);
    const filtroMes = (tipo, period) => Object.assign({ tipo: tipo, mes: period }, info.forecast && info.forecast.sin_futuro ? {} : { desde: 'hoy' });
    const mayorPago = meses.reduce((mejor, fila) => (!mejor || Number(fila.outflow || 0) > Number(mejor.outflow || 0) ? fila : mejor), null);
    const mayorCobro = meses.reduce((mejor, fila) => (!mejor || Number(fila.inflow || 0) > Number(mejor.inflow || 0) ? fila : mejor), null);
    const otro = info.corte === 'hoy' ? info.snapshots.cierre : info.snapshots.hoy;
    const pctTxt = (valor) => (valor == null ? '—' : numeroInforme(valor, 1) + ' %');
    const mayorCli = concCli.mayor || (clientes[0] && clientes[0].name) || '';
    const mayorProv = concProv.mayor || (proveedores[0] && proveedores[0].name) || '';
    const prontoCobro = Number((aging.receivables && aging.receivables['por_vencer_0-30']) || 0);
    const prontoPago = Number((aging.payables && aging.payables['por_vencer_0-30']) || 0);
    const cajaSiPaga = caja - c.vencidoPago;
    const cajaSiCobra = caja + c.vencidoCobro;
    const fichasClave = [
        fichaInforme(pctTxt(c.pctVencidoCobro), 'Cobro vencido +90 días', eurosInforme(c.vencidoCobro, origenEfectos('Cobro vencido más de 90 días', 'Pendiente neto de los efectos de cobro abiertos cuyo vencimiento cae más de 90 días antes del corte.', { tipo: 'C', tramo: 'vencido_>90' })), 'alerta', true),
        fichaInforme(pctTxt(c.pctVencidoPago), 'Pago vencido +90 días', eurosInforme(c.vencidoPago, origenEfectos('Pago vencido más de 90 días', 'Pendiente neto de los efectos de pago abiertos cuyo vencimiento cae más de 90 días antes del corte.', { tipo: 'P', tramo: 'vencido_>90' })), 'alerta', true),
        fichaInforme(cifraRetraso(kpis.retraso_cobro), 'Retraso del cobro', 'Sobre la fecha de corte', 'aviso', true),
        fichaInforme(cifraRetraso(kpis.retraso_pago), 'Retraso del pago', 'Sobre la fecha de corte', 'aviso', true),
        fichaInforme(eurosInforme(cajaSiPaga, origenCalculo('Caja tras pagar vencido', 'Caja del grupo 57 menos el pago vencido hace más de 90 días.', [{ nombre: 'Caja del grupo 57', importe: caja }, { nombre: 'Pago vencido más de 90 días', importe: -c.vencidoPago }])), 'Caja tras pagar vencido', 'Si se atiende ese tramo', 'alerta', true),
        fichaInforme(eurosInforme(prontoPago, origenEfectos('Pago a 30 días', 'Pendiente neto de los efectos de pago que vencen entre el corte y los 30 días siguientes.', { tipo: 'P', tramo: 'por_vencer_0-30' })), 'Pago a 30 días', 'Después del corte', 'aviso', true),
    ].join('');
    const fichasResto = [
        fichaInforme(pctTxt(concCli.pct_cinco), 'Cinco de cobro', escaparInforme(mayorCli), 'cobro', false),
        fichaInforme(pctTxt(concProv.pct_cinco), 'Cinco de pago', escaparInforme(mayorProv), 'aviso', false),
        fichaInforme(pctTxt(c.pctBancos), 'Cuatro bancos', eurosInforme(sumaCuatro, origenCalculo('Cuatro bancos mayores', 'Suma de las cuatro cuentas del grupo 57 con mayor saldo.', cuatro.map((item) => ({ nombre: item.name, importe: item.value })))), 'caja', false),
        fichaInforme(c.cubre == null ? '—' : numeroInforme(c.cubre, 2) + '×', 'Caja frente al pago', 'Veces que lo cubre', 'caja', false),
        fichaBrecha(saldoCli, cobro, 'clientes'),
        fichaBrecha(saldoProv, pago, 'proveedores'),
        fichaInforme(eurosInforme(cajaSiCobra, origenCalculo('Caja tras cobrar vencido', 'Caja del grupo 57 más el cobro vencido hace más de 90 días.', [{ nombre: 'Caja del grupo 57', importe: caja }, { nombre: 'Cobro vencido más de 90 días', importe: c.vencidoCobro }])), 'Caja tras cobrar vencido', 'Si entra ese tramo', 'caja', false),
        fichaInforme(eurosInforme(prontoCobro, origenEfectos('Cobro a 30 días', 'Pendiente neto de los efectos de cobro que vencen entre el corte y los 30 días siguientes.', { tipo: 'C', tramo: 'por_vencer_0-30' })), 'Cobro a 30 días', 'Después del corte', 'cobro', false),
    ].join('');
    const celdaTramo = (importe, total, clave, tipo, rotulo) => {
        const pct = total > 0.5 && clave === 'vencido_>90' && importe > 0.5 ? ' (' + numeroInforme(importe / total * 100, 1) + ' %)' : '';
        const lado = tipo === 'C' ? 'Cobro' : 'Pago';
        return eurosInforme(importe, origenEfectos(lado + ', ' + rotulo, 'Pendiente neto de los efectos abiertos que caen en este tramo respecto al corte.', { tipo: tipo, tramo: clave })) + pct;
    };
    const filasTramo = TRAMOS_INFORME.map(([clave, rotulo]) => {
        const importeCobro = Number((aging.receivables && aging.receivables[clave]) || 0);
        const importePago = Number((aging.payables && aging.payables[clave]) || 0);
        if (importeCobro <= 0.5 && importePago <= 0.5 && clave !== 'vencido_>90' && clave !== 'por_vencer_0-30') return null;
        let tono = '';
        if (clave === 'vencido_>90') tono = 'alerta';
        else if (clave === 'por_vencer_0-30') tono = 'aviso';
        return { tono: tono, celdas: [rotulo, celdaTramo(importeCobro, cobro, clave, 'C', rotulo), celdaTramo(importePago, pago, clave, 'P', rotulo)] };
    }).filter(Boolean);
    const liquidez = apartadoInforme('Liquidez', tablaInforme(['Concepto', 'Importe'], [
        { celdas: ['Caja, grupo 57', eurosInforme(caja, origenCuentas('Caja, grupo 57', 'Suma de debe menos haber de las cuentas del grupo 57.', 'caja'))] },
        { celdas: ['Activo corriente', eurosInforme(kpis.activo_corriente, origenCuentas('Activo corriente', 'Suma de debe menos haber de las cuentas del activo corriente.', 'activo_corriente'))] },
        { celdas: ['Pasivo corriente', eurosInforme(kpis.pasivo_corriente, origenCuentas('Pasivo corriente', 'Valor absoluto de la suma de debe menos haber de las cuentas del pasivo corriente.', 'pasivo_corriente'))] },
        { celdas: ['Fondo de maniobra', eurosInforme(kpis.working_capital, origenCalculo('Fondo de maniobra', 'Activo corriente menos pasivo corriente.', [{ nombre: 'Activo corriente', importe: kpis.activo_corriente }, { nombre: 'Pasivo corriente', importe: -Number(kpis.pasivo_corriente || 0) }]))] },
        { celdas: ['Liquidez', kpis.liquidez == null ? 'Sin saldo' : numeroInforme(kpis.liquidez, 2)] },
        { celdas: ['Endeudamiento', kpis.endeudamiento == null ? 'Sin saldo' : numeroInforme(kpis.endeudamiento, 2)] },
        { celdas: ['Caja más cobros menos pagos', eurosInforme(caja + cobro - pago, origenCalculo('Caja más cobros menos pagos', 'Caja del grupo 57 más el pendiente de cobro menos el pendiente de pago.', [{ nombre: 'Caja del grupo 57', importe: caja }, { nombre: 'Pendiente de cobro', importe: cobro }, { nombre: 'Pendiente de pago', importe: -pago }]))] },
        { celdas: ['Veces que la caja cubre el pago', c.cubre == null ? 'Sin saldo' : numeroInforme(c.cubre, 2)], tono: 'caja' },
        { celdas: ['Caja si se paga lo vencido más de 90 días', eurosInforme(cajaSiPaga, origenCalculo('Caja si se paga lo vencido', 'Caja del grupo 57 menos el pago vencido hace más de 90 días.', [{ nombre: 'Caja del grupo 57', importe: caja }, { nombre: 'Pago vencido más de 90 días', importe: -c.vencidoPago }]))], tono: 'alerta' },
        { celdas: ['Caja si se cobra lo vencido más de 90 días', eurosInforme(cajaSiCobra, origenCalculo('Caja si se cobra lo vencido', 'Caja del grupo 57 más el cobro vencido hace más de 90 días.', [{ nombre: 'Caja del grupo 57', importe: caja }, { nombre: 'Cobro vencido más de 90 días', importe: c.vencidoCobro }]))], tono: 'caja' },
    ]));
    const cartera = apartadoInforme('Cartera', tablaInforme(['Concepto', 'Cobro', 'Pago'], [
        { celdas: ['Pendiente de la cartera', eurosInforme(cobro, origenEfectos('Pendiente de cobro', 'Suma del neto de los efectos de cobro abiertos. El neto es el importe menos lo ya cobrado.', { tipo: 'C' })), eurosInforme(pago, origenEfectos('Pendiente de pago', 'Suma del neto de los efectos de pago abiertos. El neto es el importe menos lo ya pagado.', { tipo: 'P' }))] },
        { celdas: ['Efectos', typeof kpis.efectos_cobro === 'number' ? String(kpis.efectos_cobro) : '—', typeof kpis.efectos_pago === 'number' ? String(kpis.efectos_pago) : '—'] },
        { celdas: ['Saldo contable', eurosInforme(saldoCli, origenCuentas('Saldo de clientes', 'Suma de debe menos haber de las cuentas del grupo 43.', 'clientes')), eurosInforme(saldoProv, origenCuentas('Saldo de proveedores', 'Suma de haber menos debe de las cuentas de los grupos 40 y 41.', 'proveedores'))] },
        { celdas: ['Contabilidad menos cartera', eurosInforme(saldoCli - cobro, origenCalculo('Contabilidad menos cartera de clientes', 'Saldo del grupo 43 menos el pendiente de cobro.', [{ nombre: 'Saldo contable', importe: saldoCli }, { nombre: 'Pendiente de la cartera', importe: -cobro }])), eurosInforme(saldoProv - pago, origenCalculo('Contabilidad menos cartera de proveedores', 'Saldo de los grupos 40 y 41 menos el pendiente de pago.', [{ nombre: 'Saldo contable', importe: saldoProv }, { nombre: 'Pendiente de la cartera', importe: -pago }]))], tono: 'cobro' },
        { celdas: ['Detalle de cuentas', kpis.descuadre_cobro ? 'No cuadra' : 'Cuadra', kpis.descuadre_pago ? 'No cuadra' : 'Cuadra'] },
    ].concat(filasTramo).concat([
        { celdas: ['Ventas del grupo 7 / compras del grupo 6', eurosInforme(kpis.ventas, origenCuentas('Ventas del grupo 7', 'Valor absoluto de la suma del saldo de las cuentas del grupo 7.', 'ventas')), eurosInforme(kpis.compras, origenCuentas('Compras del grupo 6', 'Suma del saldo de las cuentas del grupo 6.', 'compras'))] },
        { celdas: ['Plazo sobre la cuenta de resultados', kpis.dso == null ? 'Sin saldo' : numeroInforme(kpis.dso, 2) + ' días', kpis.dpo == null ? 'Sin saldo' : numeroInforme(kpis.dpo, 2) + ' días'] },
        { celdas: ['Retraso medio de la cartera', cifraRetraso(kpis.retraso_cobro), cifraRetraso(kpis.retraso_pago)], tono: 'aviso' },
    ])));
    const filasCuenta = (lista, total, tipo) => lista.map((item, indice) => ({
        tono: indice === 0 ? 'aviso' : (item.sin_nombre ? 'alerta' : ''),
        celdas: [
            item.sin_nombre ? escaparInforme(item.name) + ' · sin nombre' : escaparInforme(item.name),
            eurosInforme(item.value, item.code ? origenEfectos(item.name, 'Pendiente neto de los efectos abiertos de esta cuenta.', { tipo: tipo, codigo: item.code }) : null),
            typeof item.efectos === 'number' ? String(item.efectos) : '—',
            total > 0.5 ? numeroInforme(item.value / total * 100, 1) + ' %' : '—',
        ],
    }));
    const concentracion = apartadoInforme('Concentración', '<div class="informe-dos-tablas">'
        + '<div><p class="informe-frase">Cobro. Los cinco primeros suman el ' + numeroInforme(concCli.pct_cinco || 0, 1) + ' %.</p>' + tablaInforme(['Cuenta', 'Importe', 'Efectos', '%'], filasCuenta(clientes, cobro, 'C')) + '</div>'
        + '<div><p class="informe-frase">Pago. Los cinco primeros suman el ' + numeroInforme(concProv.pct_cinco || 0, 1) + ' %.</p>' + tablaInforme(['Cuenta', 'Importe', 'Efectos', '%'], filasCuenta(proveedores, pago, 'P')) + '</div>'
        + '</div>');
    const bancos = apartadoInforme('Bancos', cuatro.length ? tablaInforme(['Cuenta', 'Saldo', '% de la caja'], cuatro.map((item, indice) => ({
        tono: indice === 0 ? 'caja' : '',
        celdas: [escaparInforme(item.name), eurosInforme(item.value, item.code ? origenCuentaUna(item.name, 'Saldo debe menos haber de esta cuenta del grupo 57.', item.code, 'C') : null), caja > 0.5 ? numeroInforme(item.value / caja * 100, 1) + ' %' : '—'],
    })).concat([{ tono: 'caja', celdas: ['Cuatro mayores', eurosInforme(sumaCuatro, origenCalculo('Cuatro bancos mayores', 'Suma de las cuatro cuentas del grupo 57 con mayor saldo.', cuatro.map((item) => ({ nombre: item.name, importe: item.value })))), caja > 0.5 ? numeroInforme(sumaCuatro / caja * 100, 1) + ' %' : '—'] }])) : '');
    const filasMes = meses.map((fila) => ({
        tono: (mayorPago && fila.period === mayorPago.period) || (mayorCobro && fila.period === mayorCobro.period) ? 'aviso' : '',
        celdas: [mesLargoInforme(fila.period), eurosInforme(fila.inflow, origenEfectos('Cobro de ' + fila.period, 'Pendiente neto de los efectos de cobro abiertos que vencen en este mes.', filtroMes('C', fila.period))), eurosInforme(fila.outflow, origenEfectos('Pago de ' + fila.period, 'Pendiente neto de los efectos de pago abiertos que vencen en este mes.', filtroMes('P', fila.period)))],
    }));
    let otroFilas = [];
    if (otro && otro.kpis) {
        const ko = otro.kpis;
        otroFilas = [
            { celdas: ['Pendiente al ' + fechaLargaInforme(ko.fecha_corte), eurosInforme(ko.receivables, origenEfectos('Pendiente de cobro en el otro corte', 'Suma del neto de los efectos de cobro abiertos en el otro corte del mismo ejercicio.', { tipo: 'C', corte: info.corte === 'hoy' ? 'cierre' : 'hoy' })), eurosInforme(ko.payables, origenEfectos('Pendiente de pago en el otro corte', 'Suma del neto de los efectos de pago abiertos en el otro corte del mismo ejercicio.', { tipo: 'P', corte: info.corte === 'hoy' ? 'cierre' : 'hoy' }))] },
            { celdas: ['Retraso medio en ese corte', cifraRetraso(ko.retraso_cobro), cifraRetraso(ko.retraso_pago)], tono: 'aviso' },
        ];
    }
    const filasBrecha = (lista, tipo) => (lista || []).map((item) => {
        const carteraMayor = item.brecha < -0.5 && Number(item.cartera) > 1;
        const alReves = item.brecha < -0.5 && Number(item.cartera) <= 1;
        const lectura = carteraMayor ? 'La cartera es mayor' : (alReves ? 'Saldo al revés en contabilidad' : 'La contabilidad es mayor');
        const formulaContable = tipo === 'P' ? 'Haber menos debe de esta cuenta de proveedor.' : 'Debe menos haber de esta cuenta de cliente.';
        return {
            tono: carteraMayor ? 'alerta' : (alReves ? 'aviso' : 'cobro'),
            celdas: [
                item.sin_nombre ? escaparInforme(item.name) + ' · sin nombre' : escaparInforme(item.name),
                eurosInforme(item.contable, item.code ? origenCuentaUna(item.name, formulaContable, item.code, tipo) : null),
                eurosInforme(item.cartera, item.code ? origenEfectos(item.name, 'Pendiente neto de los efectos abiertos de esta cuenta.', { tipo: tipo, codigo: item.code }) : null),
                eurosInforme(item.brecha, origenCalculo(item.name, 'Saldo contable menos el pendiente de la cartera de esta cuenta.', [{ nombre: 'Contabilidad', importe: item.contable }, { nombre: 'Cartera', importe: -Number(item.cartera || 0) }])),
                lectura,
            ],
        };
    });
    const brechaHtml = apartadoInforme('Brecha por cuenta', '<div class="informe-dos-tablas">'
        + '<div><p class="informe-frase">Clientes. Contabilidad menos efectos.</p>' + tablaInforme(['Cuenta', 'Contabilidad', 'Cartera', 'Diferencia', 'Lectura'], filasBrecha((data.charts || {}).brecha_clientes, 'C')) + '</div>'
        + '<div><p class="informe-frase">Proveedores. Contabilidad menos efectos.</p>' + tablaInforme(['Cuenta', 'Contabilidad', 'Cartera', 'Diferencia', 'Lectura'], filasBrecha((data.charts || {}).brecha_proveedores, 'P')) + '</div>'
        + '</div>');
    const hoyInforme = new Date();
    hoyInforme.setHours(0, 0, 0, 0);
    const limite90 = new Date(hoyInforme);
    limite90.setDate(limite90.getDate() + 90);
    const meses90 = meses.filter((fila) => {
        const partes = String(fila.period || '').split('-');
        const inicio = new Date(Number(partes[0]), Number(partes[1]) - 1, 1);
        const fin = new Date(Number(partes[0]), Number(partes[1]), 0);
        return fin >= hoyInforme && inicio <= limite90;
    });
    let cajaCamino = caja;
    const piezasCamino = [{ nombre: 'Caja actual', importe: caja }];
    const filas90 = [
        { tono: 'alerta', celdas: ['Ya vencido más de 90 días, fuera de estos meses', eurosInforme(c.vencidoCobro, origenEfectos('Cobro vencido más de 90 días', 'Pendiente neto de los efectos de cobro abiertos cuyo vencimiento cae más de 90 días antes del corte. No entra en la caja de estos meses.', { tipo: 'C', tramo: 'vencido_>90' })), eurosInforme(c.vencidoPago, origenEfectos('Pago vencido más de 90 días', 'Pendiente neto de los efectos de pago abiertos cuyo vencimiento cae más de 90 días antes del corte. No entra en la caja de estos meses.', { tipo: 'P', tramo: 'vencido_>90' })), 'No se resta otra vez'] },
    ].concat(meses90.map((fila) => {
        const entrada = Number(fila.inflow || 0);
        const salida = Number(fila.outflow || 0);
        cajaCamino += entrada - salida;
        piezasCamino.push({ nombre: 'Cobro ' + fila.period, importe: entrada });
        piezasCamino.push({ nombre: 'Pago ' + fila.period, importe: -salida });
        const piezasMes = piezasCamino.slice();
        return { celdas: [
            mesLargoInforme(fila.period),
            eurosInforme(entrada, origenEfectos('Cobro de ' + fila.period, 'Pendiente neto de los efectos de cobro abiertos que vencen en este mes.', filtroMes('C', fila.period))),
            eurosInforme(salida, origenEfectos('Pago de ' + fila.period, 'Pendiente neto de los efectos de pago abiertos que vencen en este mes.', filtroMes('P', fila.period))),
            eurosInforme(cajaCamino, origenCalculo('Caja a ' + fila.period, 'Caja actual más los cobros y menos los pagos de los meses ya sumados. El vencido de más de 90 días no se resta otra vez.', piezasMes)),
        ] };
    }));
    const noventaHtml = apartadoInforme('Próximos 90 días', (meses90.length ? '' : '<p class="informe-frase">No hay vencimientos en los próximos 90 días.</p>') + tablaInforme(['Mes', 'Cobro', 'Pago', 'Caja'], filas90) + '<p class="informe-frase">La caja de cada mes parte de la caja actual y solo suma lo que vence a partir de hoy.</p>');
    const mayorNombre = (item, total, lado) => item ? {
        tono: 'aviso',
        celdas: [
            lado,
            item.sin_nombre ? escaparInforme(item.name) + ' · sin nombre' : escaparInforme(item.name),
            eurosInforme(item.value, item.code ? origenEfectos(item.name, 'Pendiente neto de los efectos abiertos de esta cuenta.', { tipo: lado === 'Cobro' ? 'C' : 'P', codigo: item.code }) : null),
            typeof item.efectos === 'number' ? String(item.efectos) : '—',
            total > 0.5 ? numeroInforme(item.value / total * 100, 1) + ' %' : '—',
        ],
    } : null;
    const nombreHtml = apartadoInforme('Un solo nombre', tablaInforme(['Lado', 'Cuenta', 'Importe', 'Efectos', '% del pendiente'], [
        mayorNombre(clientes[0], cobro, 'Cobro'),
        mayorNombre(proveedores[0], pago, 'Pago'),
    ]));
    const seisDe = (snapshot, filtro) => {
        if (!snapshot || !snapshot.kpis) return null;
        const extra = filtro || {};
        const k = snapshot.kpis;
        const a = snapshot.aging || {};
        const cobroSnap = Number(k.receivables || 0);
        const pagoSnap = Number(k.payables || 0);
        const cajaSnap = Number(k.cash || 0);
        const vencidoCobro = Number(a.receivables && a.receivables['vencido_>90'] || 0);
        const vencidoPago = Number(a.payables && a.payables['vencido_>90'] || 0);
        const pago30 = Number(a.payables && a.payables['por_vencer_0-30'] || 0);
        const porcentaje = (parte, total, origen) => (total > 0.5 ? numeroInforme(parte / total * 100, 1) + ' % · ' + eurosInforme(parte, origen) : eurosInforme(parte, origen));
        return [
            porcentaje(vencidoCobro, cobroSnap, origenEfectos('Cobro vencido más de 90 días', 'Pendiente neto de los efectos de cobro abiertos cuyo vencimiento cae más de 90 días antes del corte.', Object.assign({ tipo: 'C', tramo: 'vencido_>90' }, extra))),
            porcentaje(vencidoPago, pagoSnap, origenEfectos('Pago vencido más de 90 días', 'Pendiente neto de los efectos de pago abiertos cuyo vencimiento cae más de 90 días antes del corte.', Object.assign({ tipo: 'P', tramo: 'vencido_>90' }, extra))),
            cifraRetraso(k.retraso_cobro),
            cifraRetraso(k.retraso_pago),
            eurosInforme(cajaSnap - vencidoPago, origenCalculo('Caja tras pagar vencido', 'Caja del grupo 57 menos el pago vencido hace más de 90 días.', [{ nombre: 'Caja del grupo 57', importe: cajaSnap }, { nombre: 'Pago vencido más de 90 días', importe: -vencidoPago }], extra.ejercicio ? { ejercicio: extra.ejercicio, fecha_corte: extra.ejercicio + '-12-31' } : null)),
            eurosInforme(pago30, origenEfectos('Pago a 30 días', 'Pendiente neto de los efectos de pago que vencen entre el corte y los 30 días siguientes.', Object.assign({ tipo: 'P', tramo: 'por_vencer_0-30' }, extra))),
        ];
    };
    const etiquetasSeis = ['Cobro vencido +90 días', 'Pago vencido +90 días', 'Retraso del cobro', 'Retraso del pago', 'Caja tras pagar vencido', 'Pago a 30 días'];
    const seisActual = seisDe(data, {});
    const seisPrevio = seisDe(info.anterior, { ejercicio: String(Number(info.ejercicio) - 1), corte: 'cierre' });
    const anioPrevio = String(Number(info.ejercicio) - 1);
    const filasSeis = etiquetasSeis.map((etiqueta, indice) => ({
        tono: indice < 2 || indice === 4 ? 'alerta' : '',
        celdas: [etiqueta, seisActual[indice], seisPrevio ? seisPrevio[indice] : 'Sin datos'],
    }));
    const comparacionHtml = apartadoInforme('Año anterior a cierre', tablaInforme(['Concepto', 'Ejercicio ' + escaparInforme(info.ejercicio), 'Ejercicio ' + anioPrevio + ' a cierre'], filasSeis));
    const avisoMeses = info.forecast && info.forecast.sin_futuro && info.forecast.aviso ? '<p class="informe-frase">' + escaparInforme(info.forecast.aviso) + '</p>' : '';
    const calendarioHtml = apartadoInforme('Calendario', (filasMes.length ? tablaInforme(['Mes', 'Cobro', 'Pago'], filasMes) : '') + avisoMeses + (otroFilas.length ? tablaInforme(['Concepto', 'Cobro', 'Pago'], otroFilas) : '') + '<p class="informe-frase">Las ventas de la fila de plazo son el grupo 7. Este informe no dice si los efectos se van a cobrar o a pagar.</p>');
    const intro = '<p class="informe-frase">Informe de tesorería de ' + escaparInforme(nombre) + ', ejercicio ' + escaparInforme(info.ejercicio) + '. El corte de esta lectura es el ' + corteTxt + '.</p>';
    const lectura = '<p class="informe-lectura">Lo que más pesa: el ' + pctTxt(c.pctVencidoCobro) + ' del cobro y el ' + pctTxt(c.pctVencidoPago) + ' del pago llevan más de 90 días vencidos. El retraso medio es ' + cifraRetraso(kpis.retraso_cobro) + ' en cobro y ' + cifraRetraso(kpis.retraso_pago) + ' en pago.</p>';
    return intro + lectura
        + '<p class="informe-kpi-grupo">Atención</p>'
        + '<div class="informe-cifras informe-cifras-clave">' + fichasClave + '</div>'
        + '<p class="informe-kpi-grupo">Contexto</p>'
        + '<div class="informe-cifras informe-cifras-resto">' + fichasResto + '</div>'
        + liquidez + cartera + brechaHtml + noventaHtml + nombreHtml + concentracion + bancos + comparacionHtml + calendarioHtml;
}

function graficoInforme(dom, opcion) {
    if (!dom || !window.echarts) return;
    const previo = echarts.getInstanceByDom(dom);
    if (previo) previo.dispose();
    const chart = echarts.init(dom, null, { renderer: 'svg' });
    chart.setOption(opcion);
    chart.resize();
}

function serieBancosInforme(bancos, caja) {
    const propios = [];
    let resto = 0;
    (bancos || []).slice().sort((a, b) => Math.abs(Number(b.value || 0)) - Math.abs(Number(a.value || 0))).forEach((item) => {
        const valor = Number(item.value || 0);
        if (caja > 0.5 && Math.abs(valor) / caja < 0.01) resto += valor;
        else propios.push({ name: item.name, value: valor });
    });
    if (Math.abs(resto) > 0.5) propios.push({ name: 'Resto', value: resto });
    return propios;
}

function rotuloRanking(item) {
    const base = item.sin_nombre ? String(item.name || '') + ' (sin nombre)' : String(item.name || '');
    if (typeof item.efectos !== 'number') return base;
    return base + ' · ' + item.efectos + ' ef.';
}

function graficoRankingInforme(dom, items, total, color) {
    const serie = (items || []).slice(0, 5).map((item) => ({ name: rotuloRanking(item), nameFull: item.sin_nombre ? String(item.name || '') + ', sin nombre en el plan' : item.name, value: Number(item.value || 0), efectos: item.efectos }));
    const corto = (nombre) => {
        const texto = String(nombre || '');
        return texto.length > 28 ? texto.slice(0, 26) + '…' : texto;
    };
    graficoInforme(dom, {
        backgroundColor: 'transparent',
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                const punto = params && params[0];
                if (!punto) return '';
                const fila = serie[punto.dataIndex] || {};
                const parte = total > 0.5 ? ' · ' + numeroInforme(punto.value / total * 100, 1) + ' %' : '';
                const efectos = typeof fila.efectos === 'number' ? ' · ' + fila.efectos + (fila.efectos === 1 ? ' efecto' : ' efectos') : '';
                return escaparInforme(fila.nameFull || punto.name) + '<br>' + eurosInforme(punto.value) + parte + efectos;
            },
        },
        grid: { left: '3%', right: '14%', bottom: '3%', top: '6%', containLabel: true },
        xAxis: { type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } },
        yAxis: { type: 'category', inverse: true, data: serie.map((item) => corto(item.name)), axisLabel: { color: '#e4e4e7', fontSize: 11 } },
        series: [{
            type: 'bar',
            data: serie.map((item) => Number(item.value || 0)),
            itemStyle: { color: color },
            label: {
                show: true,
                position: 'right',
                color: '#f4f4f5',
                formatter: (punto) => (total > 0.5 ? numeroInforme(punto.value / total * 100, 1) + ' %' : eurosInforme(punto.value)),
            },
        }],
    });
}

function pintarGraficosInforme(actual, forecast) {
    const aging = actual && actual.aging;
    const kpis = (actual && actual.kpis) || {};
    const charts = (actual && actual.charts) || {};
    const tramos = document.getElementById('informe-chart-tramos');
    const mesesDom = document.getElementById('informe-chart-meses');
    const bancosDom = document.getElementById('informe-chart-bancos');
    graficoRankingInforme(document.getElementById('informe-chart-top-cobro'), charts.top_clients, Number(kpis.receivables || 0), '#3b82f6');
    graficoRankingInforme(document.getElementById('informe-chart-top-pago'), charts.top_suppliers, Number(kpis.payables || 0), '#f97316');
    const etiquetas = TRAMOS_INFORME.map((fila) => fila[1]);
    const cobros = TRAMOS_INFORME.map(([clave]) => Number((aging && aging.receivables && aging.receivables[clave]) || 0));
    const pagos = TRAMOS_INFORME.map(([clave]) => Number((aging && aging.payables && aging.payables[clave]) || 0));
    graficoInforme(tramos, {
        backgroundColor: 'transparent',
        tooltip: { trigger: 'axis' },
        legend: { data: ['Cobro', 'Pago'], textStyle: { color: '#9ca3af' } },
        grid: { left: '3%', right: '4%', bottom: '3%', top: '14%', containLabel: true },
        xAxis: { type: 'category', data: etiquetas, axisLabel: { color: '#9ca3af', rotate: 35, fontSize: 10 } },
        yAxis: { type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } },
        series: [
            { name: 'Cobro', type: 'bar', data: cobros, itemStyle: { color: '#3b82f6' } },
            { name: 'Pago', type: 'bar', data: pagos, itemStyle: { color: '#f97316' } },
        ],
    });
    const filas = ((forecast && forecast.forecast) || []).filter((fila) => Math.abs(fila.inflow || 0) > 0.01 || Math.abs(fila.outflow || 0) > 0.01);
    graficoInforme(mesesDom, {
        backgroundColor: 'transparent',
        tooltip: { trigger: 'axis' },
        legend: { data: ['Cobros', 'Pagos'], textStyle: { color: '#9ca3af' } },
        grid: { left: '3%', right: '4%', bottom: '3%', top: '14%', containLabel: true },
        xAxis: { type: 'category', data: filas.map((fila) => fila.period), axisLabel: { color: '#9ca3af', rotate: 40, fontSize: 10 } },
        yAxis: { type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } },
        series: [
            { name: 'Cobros', type: 'bar', data: filas.map((fila) => fila.inflow || 0), itemStyle: { color: '#10b981' } },
            { name: 'Pagos', type: 'bar', data: filas.map((fila) => fila.outflow || 0), itemStyle: { color: '#ef4444' } },
        ],
    });
    const caja = Number(actual && actual.kpis && actual.kpis.cash || 0);
    const serie = serieBancosInforme(actual && actual.charts && actual.charts.banks, caja);
    const corto = (nombre) => {
        const texto = String(nombre || '');
        return texto.length > 36 ? texto.slice(0, 34) + '…' : texto;
    };
    graficoInforme(bancosDom, {
        backgroundColor: 'transparent',
        tooltip: {
            trigger: 'axis',
            formatter: (params) => {
                const punto = params && params[0];
                if (!punto) return '';
                const completo = (serie[punto.dataIndex] && serie[punto.dataIndex].name) || punto.name;
                const parte = caja > 0.5 ? ' · ' + numeroInforme(punto.value / caja * 100, 1) + ' %' : '';
                return escaparInforme(completo) + '<br>' + eurosInforme(punto.value) + parte;
            },
        },
        grid: { left: '3%', right: '12%', bottom: '3%', top: '6%', containLabel: true },
        xAxis: { type: 'value', axisLabel: { color: '#9ca3af' }, splitLine: { lineStyle: { color: '#374151', type: 'dashed' } } },
        yAxis: { type: 'category', inverse: true, data: serie.map((item) => corto(item.name)), axisLabel: { color: '#e4e4e7', fontSize: 11 } },
        series: [{
            name: 'Saldo',
            type: 'bar',
            data: serie.map((item) => item.value),
            itemStyle: { color: '#10b981' },
            label: {
                show: true,
                position: 'right',
                color: '#f4f4f5',
                formatter: (punto) => (caja > 0.5 ? numeroInforme(punto.value / caja * 100, 1) + ' %' : eurosInforme(punto.value)),
            },
        }],
    });
}

function htmlPiezasOrigen(filas, suma, totalPiezas, mostradas) {
    const lista = filas || [];
    const cuerpo = lista.map((fila) => '<tr><td>' + escaparInforme(fila.nombre) + (fila.nota ? '<div class="informe-cifra-det">' + escaparInforme(fila.nota) + '</div>' : '') + '</td><td>' + eurosInforme(fila.importe) + '</td></tr>').join('');
    let aviso = '<p class="informe-frase">No hay piezas que desglosar.</p>';
    if (totalPiezas > mostradas) aviso = '<p class="informe-origen-aviso">Se muestran las 40 mayores. El total de las ' + totalPiezas + ' piezas es ' + eurosInforme(suma) + '.</p>';
    else if (lista.length) aviso = '<p class="informe-frase">Suma de las piezas: ' + eurosInforme(suma) + '.</p>';
    return '<table class="informe-tabla"><thead><tr><th>Pieza</th><th>Importe</th></tr></thead><tbody>' + cuerpo + '</tbody></table>' + aviso;
}

function textoFuenteOrigen(origen, meta) {
    const info = window.tesoreriaInforme || {};
    const empresa = (meta && meta.empresa) || info.empresa;
    const ejercicio = (meta && meta.ejercicio) || (origen.contexto && origen.contexto.ejercicio) || (origen.consulta && origen.consulta.ejercicio) || info.ejercicio;
    const fechaIso = (meta && meta.fecha_corte) || (origen.contexto && origen.contexto.fecha_corte) || (info.snapshots && info.snapshots[info.corte] && info.snapshots[info.corte].kpis && info.snapshots[info.corte].kpis.fecha_corte);
    const fecha = fechaLargaInforme(fechaIso);
    const fuente = (meta && meta.fuente) || origen.fuente || '';
    let linea = fuente + '. Empresa ' + empresa + ', ejercicio ' + ejercicio + '.';
    if (fecha && fecha !== 'sin fecha') linea += ' Corte del ' + fecha + '.';
    const esCartera = (origen.consulta && origen.consulta.clase === 'efectos') || fuente.indexOf('Cartera') === 0;
    if (esCartera) linea += ' El neto es el importe menos lo ya cobrado o pagado, solo de efectos abiertos.';
    return linea;
}

function abrirOrigenInforme(id, importeTxt) {
    const origen = (window.origenesInforme || [])[Number(id)];
    if (!origen) return;
    const viejo = document.querySelector('.informe-origen-overlay');
    if (viejo) viejo.remove();
    const overlay = document.createElement('div');
    overlay.className = 'fin-modal-overlay informe-origen-overlay';
    overlay.style.zIndex = '10050';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', origen.titulo || 'Origen del importe');
    const modal = document.createElement('div');
    modal.className = 'fin-modal informe-tesoreria-modal informe-origen-modal';
    const cerrar = () => { try { overlay.remove(); } catch (e) {} };
    const piezasLocales = origen.piezas || [];
    const sumaLocal = piezasLocales.reduce((acc, fila) => acc + Number(fila.importe || 0), 0);
    modal.innerHTML = ''
        + '<div class="fin-modal-header"><div class="fin-modal-title">' + escaparInforme(origen.titulo || 'Origen') + '</div>'
        + '<button type="button" class="fin-modal-close" id="cerrar-origen-informe">Cerrar</button></div>'
        + '<div class="fin-modal-body">'
        + '<p class="informe-origen-importe">' + escaparInforme(importeTxt || '') + '</p>'
        + '<p class="informe-frase">' + escaparInforme(origen.formula || '') + '</p>'
        + '<p class="informe-frase" id="origen-informe-fuente"></p>'
        + '<div id="origen-informe-piezas">' + (origen.consulta ? '<p class="informe-frase">Cargando las piezas…</p>' : htmlPiezasOrigen(piezasLocales, sumaLocal, piezasLocales.length, piezasLocales.length)) + '</div>'
        + '</div>';
    modal.querySelector('#origen-informe-fuente').textContent = textoFuenteOrigen(origen, null);
    overlay.appendChild(modal);
    overlay.addEventListener('click', (ev) => { if (ev.target === overlay) cerrar(); });
    document.body.appendChild(overlay);
    modal.querySelector('#cerrar-origen-informe').addEventListener('click', cerrar);
    if (!origen.consulta) return;
    const info = window.tesoreriaInforme || {};
    const q = origen.consulta;
    const params = new URLSearchParams();
    params.set('empresa', info.empresa);
    params.set('ejercicio', q.ejercicio || info.ejercicio);
    params.set('corte', q.corte || info.corte || 'auto');
    params.set('clase', q.clase || 'efectos');
    ['tipo', 'codigo', 'tramo', 'mes', 'grupo', 'cuenta', 'lado', 'desde'].forEach((clave) => {
        if (q[clave]) params.set(clave, q[clave]);
    });
    fetch('/api/financial/treasury/origen?' + params.toString())
        .then((res) => res.ok ? res.json() : null)
        .then((data) => {
            if (!document.body.contains(overlay)) return;
            const caja = modal.querySelector('#origen-informe-piezas');
            const fuente = modal.querySelector('#origen-informe-fuente');
            if (!data) {
                if (caja) caja.innerHTML = '<p class="informe-frase">No se ha podido cargar el desglose.</p>';
                return;
            }
            if (fuente) fuente.textContent = textoFuenteOrigen(origen, data.meta);
            if (caja) caja.innerHTML = htmlPiezasOrigen(data.filas, data.suma, data.total_piezas, data.mostradas);
        })
        .catch(() => {
            const caja = modal.querySelector('#origen-informe-piezas');
            if (caja && document.body.contains(overlay)) caja.innerHTML = '<p class="informe-frase">No se ha podido cargar el desglose.</p>';
        });
}

function abrirInformeTesoreria() {
    const info = window.tesoreriaInforme;
    if (!info || !info.snapshots || !info.snapshots[info.corte]) {
        if (typeof showToast === 'function') showToast('Todavía no hay datos de tesorería', 'error');
        return;
    }
    document.querySelectorAll('.fin-modal-overlay').forEach((nodo) => nodo.remove());
    const overlay = document.createElement('div');
    overlay.className = 'fin-modal-overlay';
    overlay.setAttribute('role', 'dialog');
    overlay.setAttribute('aria-modal', 'true');
    overlay.setAttribute('aria-label', 'Informe de tesorería');
    const modal = document.createElement('div');
    modal.className = 'fin-modal informe-tesoreria-modal';
    modal.innerHTML = ''
        + '<div class="fin-modal-header"><div class="fin-modal-title">Informe de tesorería</div>'
        + '<button type="button" class="fin-modal-close" id="cerrar-informe-tesoreria">Cerrar</button></div>'
        + '<div class="fin-modal-body">'
        + '<div id="informe-tesoreria-texto"></div>'
        + '<div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; margin-top: 8px;">'
        + '<div><div class="fin-modal-title" style="margin-bottom:6px;">Cinco mayores de cobro</div><div id="informe-chart-top-cobro" style="height:260px;"></div></div>'
        + '<div><div class="fin-modal-title" style="margin-bottom:6px;">Cinco mayores de pago</div><div id="informe-chart-top-pago" style="height:260px;"></div></div>'
        + '</div>'
        + '<div style="display:grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 16px; margin-top: 16px;">'
        + '<div><div class="fin-modal-title" style="margin-bottom:6px;">Tramos al corte</div><div id="informe-chart-tramos" style="height:300px;"></div></div>'
        + '<div><div class="fin-modal-title" style="margin-bottom:6px;">Vencimientos por mes</div><div id="informe-chart-meses" style="height:300px;"></div></div>'
        + '</div>'
        + '<div style="margin-top:16px;"><div class="fin-modal-title" style="margin-bottom:6px;">Saldos del grupo 57</div><div id="informe-chart-bancos" style="height:320px;"></div></div>'
        + '</div>';
    overlay.appendChild(modal);
    overlay.addEventListener('click', (ev) => { if (ev.target === overlay) cerrar(); });
    document.body.appendChild(overlay);
    const cerrar = () => {
        const origen = document.querySelector('.informe-origen-overlay');
        if (origen) origen.remove();
        try { overlay.remove(); } catch (e) {}
    };
    modal.querySelector('#cerrar-informe-tesoreria').addEventListener('click', cerrar);
    modal.addEventListener('click', (ev) => {
        const boton = ev.target && ev.target.closest ? ev.target.closest('.informe-importe') : null;
        if (!boton) return;
        ev.preventDefault();
        ev.stopPropagation();
        abrirOrigenInforme(boton.getAttribute('data-origen'), boton.textContent);
    });
    const alEscape = (ev) => {
        if (ev.key !== 'Escape') return;
        const origen = document.querySelector('.informe-origen-overlay');
        if (origen) {
            origen.remove();
            ev.preventDefault();
            return;
        }
        cerrar();
        window.removeEventListener('keydown', alEscape);
    };
    window.addEventListener('keydown', alEscape);
    const pintar = () => {
        const caja = document.getElementById('informe-tesoreria-texto');
        if (caja) caja.innerHTML = textoInformeTesoreria(info);
        const actual = info.snapshots[info.corte];
        pintarGraficosInforme(actual, info.forecast);
    };
    pintar();
    setTimeout(() => pintarGraficosInforme(info.snapshots[info.corte], info.forecast), 60);
    const anioPrevio = String(Number(info.ejercicio) - 1);
    if (!info.anterior) {
        fetch('/api/financial/treasury?empresa=' + encodeURIComponent(info.empresa) + '&ejercicio=' + encodeURIComponent(anioPrevio) + '&corte=cierre')
            .then((res) => res.ok ? res.json() : null)
            .then((data) => {
                if (!data || !data.meta || !data.meta.data_available) return;
                if (!document.body.contains(overlay)) return;
                info.anterior = data;
                pintar();
            })
            .catch(() => {});
    }
    const falta = info.corte === 'hoy' ? 'cierre' : 'hoy';
    if (!info.snapshots[falta]) {
        fetch('/api/financial/treasury?empresa=' + encodeURIComponent(info.empresa) + '&ejercicio=' + encodeURIComponent(info.ejercicio) + '&corte=' + falta)
            .then((res) => res.ok ? res.json() : null)
            .then((data) => {
                if (!data || !data.meta || !data.meta.data_available) return;
                if (!document.body.contains(overlay)) return;
                guardarSnapshotInforme(info.empresa, info.ejercicio, falta, data, false);
                pintar();
            })
            .catch(() => {});
    }
}

// Attach to Global Scope or Init
window.loadTesoreriaData = loadTesoreriaData;
window.abrirInformeTesoreria = abrirInformeTesoreria;
window.tesoreriaCorte = window.tesoreriaCorte || 'auto';
document.addEventListener('click', (ev) => {
    const boton = ev.target && ev.target.closest ? ev.target.closest('#corte-cierre, #corte-hoy') : null;
    if (!boton) return;
    window.tesoreriaCorte = boton.id === 'corte-hoy' ? 'hoy' : 'cierre';
    loadTesoreriaData();
});
document.addEventListener('click', (ev) => {
    const boton = ev.target && ev.target.closest ? ev.target.closest('#btn-informe-tesoreria') : null;
    if (!boton) return;
    ev.preventDefault();
    abrirInformeTesoreria();
});

/* Event Listener for Tab Switching */
document.addEventListener('datia:subtab-change', (e) => {
    if (e.detail && e.detail.subTabId === 'sub-tesoreria') {
        loadTesoreriaData();
        // Resize Charts after visible
        setTimeout(() => {
            const charts = ['chart-tesoreria-clientes', 'chart-tesoreria-proveedores', 'chart-tesoreria-bancos', 'chart-tesoreria-evolucion'];
            if (window.echarts) {
                charts.forEach(id => {
                    const dom = document.getElementById(id);
                    if (dom) {
                        const inst = echarts.getInstanceByDom(dom);
                        if (inst) inst.resize();
                    }
                });
            }
        }, 300);
    }
});

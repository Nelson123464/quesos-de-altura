/* Portal del personal — mismas funciones que el panel de escritorio: ventas con cajero, turnos de caja con su
   reporte de cierre, desempeño por cajero, cierre mensual, inventario, bitácora, personal y reportes.
   Cada documento se puede VER, DESCARGAR, GUARDAR EN UNA USB (el navegador deja elegir la unidad) o ENVIAR POR
   CORREO con el PDF/Excel adjunto. Alcance por cargo: cajero = lo suyo, encargado = su local, gerencia = todo.
   Se carga antes de app.js y usa sus utilidades (api, post, esc, soles, fecha, aviso, estado). */
"use strict";

const ges = { opciones: null };
const NOMBRES_PAGO = { EFECTIVO: "Efectivo", YAPE_PLIN: "Yape/Plin", TARJETA: "Tarjeta", TRANSFERENCIA: "Transferencia" };

async function opcionesPersonal() {
  if (!ges.opciones) ges.opciones = await api("/api/personal/opciones");
  return ges.opciones;
}
function hoyISO() { return new Date().toISOString().slice(0, 10); }
function rangoInicial(o) {
  const fin = (o.ultima_fecha || hoyISO()).slice(0, 10);
  return { desde: fin.slice(0, 8) + "01", hasta: fin };
}
function leerHash() { return new URLSearchParams(location.hash.split("?")[1] || ""); }
function irCon(params) {
  const base = location.hash.split("?")[0];
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== "" && v != null));
  location.hash = base + (q.toString() ? "?" + q : "");
}
function textoAlcance(o) {
  return { propio: "Usted ve solo sus propias ventas y turnos.", local: "Usted ve las operaciones de su local.",
           empresa: "Usted ve toda la empresa." }[o.alcance];
}

/* ------------------------------------------------------------- archivos: ver, descargar, USB, correo */
async function obtenerReporte(tipo, formato, params) {
  const q = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v !== "" && v != null));
  const r = await fetch(`${API}/api/personal/reportes/${tipo}.${formato}?${q}`,
                        { headers: { Authorization: "Bearer " + estado.token } });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se pudo generar el reporte.");
  const disp = r.headers.get("Content-Disposition") || "";
  const nombre = (disp.match(/filename="([^"]+)"/) || [])[1] || `${tipo}.${formato}`;
  return { blob: await r.blob(), nombre };
}
async function obtenerComprobante(id) {
  const r = await fetch(`${API}/api/comprobantes/${id}.pdf`, { headers: { Authorization: "Bearer " + estado.token } });
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || "No se pudo obtener el comprobante.");
  const disp = r.headers.get("Content-Disposition") || "";
  return { blob: await r.blob(), nombre: (disp.match(/filename="([^"]+)"/) || [])[1] || `comprobante-${id}.pdf` };
}
function descargarBlob(blob, nombre) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob); a.download = nombre; document.body.appendChild(a); a.click();
  setTimeout(() => { URL.revokeObjectURL(a.href); a.remove(); }, 2000);
}
async function guardarEnUnidad(blob, nombre) {
  /* Chrome y Edge permiten elegir la carpeta destino (por ejemplo la memoria USB E:\). */
  if (window.showSaveFilePicker) {
    try {
      const ext = nombre.split(".").pop();
      const tipos = ext === "pdf" ? [{ description: "Documento PDF", accept: { "application/pdf": [".pdf"] } }]
        : [{ description: "Libro de Excel", accept: { "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet": [".xlsx"] } }];
      const h = await window.showSaveFilePicker({ suggestedName: nombre, types: tipos });
      const w = await h.createWritable(); await w.write(blob); await w.close();
      post("/api/personal/registro-copia", { archivo: h.name }).catch(() => {});
      aviso(`Guardado «${h.name}». Si es una USB, use «Expulsar» antes de retirarla.`);
    } catch (e) { if (e.name !== "AbortError") aviso("No se pudo guardar: " + e.message, true); }
  } else {
    descargarBlob(blob, nombre);
    aviso("Su navegador no deja elegir la unidad: el archivo quedó en Descargas; cópielo a la USB desde allí.");
  }
}
function verBlob(blob) { window.open(URL.createObjectURL(blob), "_blank"); }

/* Barra de entrega reutilizable para un reporte. */
function barraEntrega(tipo, params, conExcel = true) {
  const id = "e" + Math.random().toString(36).slice(2, 8);
  setTimeout(() => {
    const raiz = document.getElementById(id); if (!raiz) return;
    const accion = async (fmt, que, boton) => {
      boton.disabled = true;
      try { const { blob, nombre } = await obtenerReporte(tipo, fmt, params);
        if (que === "ver") verBlob(blob); else if (que === "usb") await guardarEnUnidad(blob, nombre); else descargarBlob(blob, nombre); }
      catch (e) { aviso(e.message, true); } finally { boton.disabled = false; }
    };
    raiz.querySelectorAll("[data-acc]").forEach((b) => b.addEventListener("click", () => {
      const [fmt, que] = b.dataset.acc.split(":"); accion(fmt, que, b);
    }));
    raiz.querySelector("[data-correo]")?.addEventListener("click", () => formularioCorreo(raiz, async (para, mensaje, formatos) =>
      post("/api/personal/reportes/enviar", { tipo, params, para, mensaje, formatos })));
  });
  const prueba = estado.perfil.solo_lectura;
  return `<div class="entrega" id="${id}">
    <span class="entrega-titulo">Documento</span>
    <button class="boton chico claro" data-acc="pdf:ver" ${prueba ? "disabled" : ""}>Ver PDF</button>
    <button class="boton chico claro" data-acc="pdf:bajar" ${prueba ? "disabled" : ""}>Descargar PDF</button>
    ${conExcel ? `<button class="boton chico claro" data-acc="xlsx:bajar" ${prueba ? "disabled" : ""}>Descargar Excel</button>` : ""}
    <button class="boton chico exito" data-acc="pdf:usb" ${prueba ? "disabled" : ""} title="Elija la memoria USB como destino">Guardar en USB…</button>
    ${conExcel ? `<button class="boton chico claro" data-acc="xlsx:usb" ${prueba ? "disabled" : ""}>Excel a USB…</button>` : ""}
    <button class="boton chico dorado" data-correo ${prueba ? "disabled" : ""}>Enviar por correo</button>
    ${prueba ? `<small class="vacio">La cuenta de prueba solo consulta.</small>` : ""}
    <div class="correo-form" hidden></div></div>`;
}
function formularioCorreo(raiz, enviar, conFormatos = true) {
  const caja = raiz.querySelector(".correo-form");
  if (!ges.opciones?.correo_configurado) {
    caja.hidden = false;
    caja.innerHTML = `<p class="error">Aún no hay cuenta de correo de envío. El gerente la configura en el sistema de escritorio
      (Gestión del gerente → «Correo de envío»). Mientras tanto, descargue el archivo y adjúntelo en su correo.</p>`;
    return;
  }
  caja.hidden = !caja.hidden;
  caja.innerHTML = `<form class="fila-correo">
      <label>Para (separe varios con coma)<input name="para" type="text" required placeholder="cliente@correo.com"></label>
      <label>Mensaje (opcional)<input name="mensaje" maxlength="500"></label>
      ${conFormatos ? `<label class="check"><input type="checkbox" name="xlsx"> Adjuntar también el Excel</label>` : ""}
      <button class="boton chico dorado" type="submit">Enviar</button></form>`;
  caja.querySelector("form").addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = new FormData(e.target); const b = e.target.querySelector("button"); b.disabled = true;
    try { const r = await enviar(d.get("para"), d.get("mensaje"), d.get("xlsx") ? ["pdf", "xlsx"] : ["pdf"]);
      aviso(r.mensaje || "Correo enviado."); caja.hidden = true; }
    catch (err) { aviso(err.message, true); } finally { b.disabled = false; }
  });
}
function botonesComprobante(id) {
  return `<span class="acciones"><button class="boton chico claro" data-cver="${id}">PDF</button>
    <button class="boton chico claro" data-cusb="${id}" title="Guardar en USB">USB</button>
    <button class="boton chico claro" data-cmail="${id}" title="Enviar por correo">Correo</button></span>`;
}
function activarComprobantes(raiz) {
  raiz.querySelectorAll("[data-cver]").forEach((b) => b.addEventListener("click", async () => {
    try { verBlob((await obtenerComprobante(b.dataset.cver)).blob); } catch (e) { aviso(e.message, true); } }));
  raiz.querySelectorAll("[data-cusb]").forEach((b) => b.addEventListener("click", async () => {
    try { const { blob, nombre } = await obtenerComprobante(b.dataset.cusb); await guardarEnUnidad(blob, nombre); }
    catch (e) { aviso(e.message, true); } }));
  raiz.querySelectorAll("[data-cmail]").forEach((b) => b.addEventListener("click", async () => {
    if (!ges.opciones?.correo_configurado) return aviso("Falta configurar el correo de envío en el sistema de escritorio.", true);
    const para = prompt("Correo del cliente:"); if (!para) return;
    try { aviso((await post(`/api/comprobantes/${b.dataset.cmail}/enviar`, { para })).mensaje); } catch (e) { aviso(e.message, true); }
  }));
}

/* Filtros comunes: fechas, cajero(a) y texto. */
function formularioFiltros(o, valores, { cajero = true, texto = true, fechas = true, local = false } = {}) {
  return `<form class="filtros" id="fFiltros">
    ${fechas ? `<label>Desde<input type="date" name="desde" value="${esc(valores.desde)}"></label>
    <label>Hasta<input type="date" name="hasta" value="${esc(valores.hasta)}"></label>` : ""}
    ${cajero && o.cajeros.length ? `<label>Cajero(a)<select name="id_usuario"><option value="">Todos</option>
      ${o.cajeros.map((c) => `<option value="${c.id}" ${String(c.id) === String(valores.id_usuario) ? "selected" : ""}>${esc(c.nombre)}</option>`).join("")}</select></label>` : ""}
    ${local && o.locales.length ? `<label>Local<select name="id_tienda"><option value="">Todos</option>
      ${o.locales.map((l) => `<option value="${l.id}" ${String(l.id) === String(valores.id_tienda) ? "selected" : ""}>${esc(l.nombre)}</option>`).join("")}</select></label>` : ""}
    ${texto ? `<label>Buscar<input name="texto" value="${esc(valores.texto || "")}" placeholder="Cliente, DNI/RUC o comprobante"></label>` : ""}
    <button class="boton chico" type="submit">Filtrar</button></form>`;
}
function activarFiltros() {
  document.getElementById("fFiltros")?.addEventListener("submit", (e) => {
    e.preventDefault(); irCon(Object.fromEntries(new FormData(e.target)));
  });
}
function valoresFiltro(o) {
  const h = leerHash(); const r = rangoInicial(o);
  return { desde: h.get("desde") || r.desde, hasta: h.get("hasta") || r.hasta, id_usuario: h.get("id_usuario") || "",
           id_tienda: h.get("id_tienda") || "", texto: h.get("texto") || "", periodo: h.get("periodo") || "",
           modulo: h.get("modulo") || "" };
}

/* ------------------------------------------------------------- vistas */
async function vistaVentasPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  const q = new URLSearchParams(Object.entries(v).filter(([, x]) => x));
  const d = await api("/api/personal/ventas?" + q);
  const params = { desde: v.desde, hasta: v.hasta, id_usuario: v.id_usuario, texto: v.texto };
  $vista.innerHTML = `<section class="intro"><h1>Ventas y comprobantes</h1><p>Cada venta indica quién cobró (cajero) y en qué
      turno de caja. ${textoAlcance(o)}</p></section>
    ${formularioFiltros(o, v)}
    <div class="rejilla kpi"><div class="kpi-caja"><span>Comprobantes</span><strong>${d.n.toLocaleString("es-PE")}</strong>
      <small>${d.n >= 1000 ? "se muestran los 1,000 más recientes" : "en el periodo"}</small></div>
      <div class="kpi-caja"><span>Total vendido</span><strong>${soles(d.total)}</strong><small>solo emitidas</small></div>
      <div class="kpi-caja"><span>Anuladas</span><strong>${d.anuladas}</strong><small>con nota de crédito</small></div></div>
    ${barraEntrega("ventas", params)}
    <div class="tabla"><table><thead><tr><th>Fecha</th><th>Comprobante</th><th>Cliente</th><th>Cobró</th><th>Local · turno</th>
      <th>Pago</th><th>Total</th><th>Estado</th><th></th></tr></thead><tbody>
      ${d.ventas.map((x) => `<tr><td>${esc(fecha(x.fecha))}</td><td><strong>${esc(x.comprobante)}</strong></td>
        <td>${esc(x.cliente)}<br><small>${esc(x.doc)}</small></td><td>${esc(x.cajero)}</td>
        <td>${esc(x.local)}<br><small>turno ${x.turno ?? "—"}</small></td><td>${esc(x.pagos)}</td><td>${soles(x.total)}</td>
        <td><span class="estado ${x.estado === "EMITIDA" ? "CONFIRMADO" : "RECHAZADO"}">${esc(x.estado)}</span></td>
        <td>${botonesComprobante(x.id_comprobante)}</td></tr>`).join("") || `<tr><td colspan="9" class="vacio">Sin ventas en el periodo.</td></tr>`}
    </tbody></table></div>`;
  activarFiltros(); activarComprobantes($vista);
}

async function vistaCajaPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  const h = leerHash();
  if (h.get("turno")) return vistaTurno(Number(h.get("turno")));
  const q = new URLSearchParams(Object.entries({ desde: v.desde, hasta: v.hasta, id_usuario: v.id_usuario }).filter(([, x]) => x));
  const { turnos } = await api("/api/personal/caja/turnos?" + q);
  $vista.innerHTML = `<section class="intro"><h1>Caja: turnos y arqueos</h1><p>Quién abrió y cerró cada caja, cuánto vendió y
      si el arqueo cuadró. Abra un turno para ver y entregar su reporte de cierre. ${textoAlcance(o)}</p></section>
    ${formularioFiltros(o, v, { texto: false })}
    <div class="tabla"><table><thead><tr><th>Turno</th><th>Cajero(a)</th><th>Local</th><th>Apertura</th><th>Cierre</th>
      <th>Ventas</th><th>Total</th><th>Teórico</th><th>Contado</th><th>Diferencia</th><th></th></tr></thead><tbody>
      ${turnos.map((t) => { const dif = t.estado === "CERRADO" ? Number(t.diferencia) : null;
        return `<tr><td><strong>N.° ${t.id}</strong></td><td>${esc(t.cajero)}</td><td>${esc(t.local)}</td>
        <td>${esc(fecha(t.fecha_apertura))}</td><td>${t.fecha_cierre ? esc(fecha(t.fecha_cierre)) : '<span class="estado PENDIENTE">ABIERTO</span>'}</td>
        <td>${t.n_ventas}</td><td>${soles(t.total_ventas)}</td><td>${soles(t.efectivo_teorico)}</td>
        <td>${dif === null ? "—" : soles(t.efectivo_contado)}</td>
        <td>${dif === null ? "—" : `<span class="${Math.abs(dif) < 0.005 ? "ok" : dif < 0 ? "mal" : "aviso-texto"}">${soles(dif)}</span>`}</td>
        <td><a class="boton chico claro" href="#/personal/caja?turno=${t.id}">Ver reporte</a></td></tr>`; }).join("")
        || `<tr><td colspan="11" class="vacio">Sin turnos en el periodo.</td></tr>`}
    </tbody></table></div>`;
  activarFiltros();
}

async function vistaTurno(id) {
  const d = await api(`/api/personal/caja/turnos/${id}`);
  const t = d.turno, r = d.resumen; const cerrado = t.estado === "CERRADO";
  const dif = cerrado ? Number(t.diferencia) : null;
  $vista.innerHTML = `<p><a href="#/personal/caja">← Volver a turnos</a></p>
    <section class="intro"><span class="eyebrow">${esc(t.local)}</span><h1>Turno de caja N.° ${t.id}</h1>
      <p><strong>Cajero(a):</strong> ${esc(t.cajero)} (${esc(t.usuario)}) · ${esc(t.cargo)} · Apertura ${esc(fecha(t.fecha_apertura))}
      · ${cerrado ? "Cierre " + esc(fecha(t.fecha_cierre)) : "<strong>Turno abierto</strong> (reporte parcial)"}</p></section>
    <div class="rejilla kpi">
      <div class="kpi-caja"><span>Ventas emitidas</span><strong>${d.n_ventas}</strong><small>${d.n_anuladas} anuladas</small></div>
      <div class="kpi-caja"><span>Total vendido</span><strong>${soles(d.total_ventas)}</strong><small>ticket ${soles(d.ticket_promedio)}</small></div>
      <div class="kpi-caja"><span>Efectivo teórico</span><strong>${soles(r.efectivo_teorico)}</strong><small>fondo ${soles(t.monto_apertura)}</small></div>
      <div class="kpi-caja"><span>Diferencia</span><strong class="${dif === null ? "" : Math.abs(dif) < 0.005 ? "ok" : dif < 0 ? "mal" : ""}">${dif === null ? "Pendiente" : soles(dif)}</strong>
        <small>${dif === null ? "se calcula al cerrar" : Math.abs(dif) < 0.005 ? "cuadra" : dif < 0 ? "faltante" : "sobrante"}</small></div></div>
    ${barraEntrega("turno", { id_turno: id })}
    <div class="rejilla dos"><section class="tarjeta"><h3>Movimiento por medio de pago</h3><div class="tabla"><table>
      <thead><tr><th>Medio</th><th>Ingresos</th><th>Egresos</th></tr></thead><tbody>
      ${Object.keys(NOMBRES_PAGO).map((k) => `<tr><td>${NOMBRES_PAGO[k]}</td><td>${soles(r["ingreso_" + k])}</td><td>${soles(r["egreso_" + k])}</td></tr>`).join("")}
      </tbody></table></div>${t.justificacion ? `<p><strong>Justificación:</strong> ${esc(t.justificacion)}</p>` : ""}</section>
    <section class="tarjeta"><h3>Arqueo físico</h3>${d.arqueo.length ? `<div class="tabla"><table><thead><tr><th>Denominación</th>
      <th>Cantidad</th><th>Subtotal</th></tr></thead><tbody>${d.arqueo.map((a) => `<tr><td>${soles(a.denominacion)}</td><td>${a.cantidad}</td>
      <td>${soles(a.subtotal)}</td></tr>`).join("")}<tr><td><strong>Total contado</strong></td><td></td><td><strong>${soles(t.efectivo_contado)}</strong></td></tr>
      </tbody></table></div>` : `<p class="vacio">El arqueo se registra al cerrar la caja.</p>`}</section></div>
    <h3 style="margin-top:18px">Comprobantes del turno</h3>
    <div class="tabla"><table><thead><tr><th>Hora</th><th>Comprobante</th><th>Cliente</th><th>Cobró</th><th>Total</th><th>Estado</th><th></th></tr></thead>
    <tbody>${d.ventas.map((x) => `<tr><td>${esc(x.fecha.slice(11, 16))}</td><td>${esc(x.comprobante)}</td><td>${esc(x.cliente)}</td>
      <td>${esc(x.cajero)}</td><td>${soles(x.total)}</td><td>${esc(x.estado)}</td><td>${botonesComprobante(x.id_comprobante)}</td></tr>`).join("")
      || `<tr><td colspan="7" class="vacio">Sin ventas.</td></tr>`}</tbody></table></div>`;
  activarComprobantes($vista);
}

async function vistaCajerosPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  const { cajeros } = await api(`/api/personal/cajeros?desde=${v.desde}&hasta=${v.hasta}${v.id_tienda ? "&id_tienda=" + v.id_tienda : ""}`);
  $vista.innerHTML = `<section class="intro"><h1>Desempeño por cajero</h1><p>Ventas, ticket promedio, anulaciones y resultado de
      los arqueos de cada persona que cobra en caja.</p></section>
    ${formularioFiltros(o, v, { cajero: false, texto: false, local: true })}
    ${barraEntrega("cajeros", { desde: v.desde, hasta: v.hasta, id_tienda: v.id_tienda })}
    <div class="tabla"><table><thead><tr><th>Cajero(a)</th><th>Local</th><th>Turnos</th><th>Ventas</th><th>Total</th><th>Ticket</th>
      <th>Descuentos</th><th>Anuladas</th><th>Faltantes</th><th>Sobrantes</th><th>Descuadres</th></tr></thead><tbody>
      ${cajeros.map((c) => `<tr><td><strong>${esc(c.nombre)}</strong><br><small>${esc(c.username)}</small></td><td>${esc(c.local)}</td>
        <td>${c.turnos}</td><td>${c.ventas}</td><td>${soles(c.total)}</td><td>${soles(c.ticket)}</td><td>${soles(c.descuentos)}</td>
        <td>${c.anuladas}</td><td class="${c.faltantes < 0 ? "mal" : ""}">${soles(c.faltantes)}</td><td>${soles(c.sobrantes)}</td>
        <td>${c.descuadres}</td></tr>`).join("") || `<tr><td colspan="11" class="vacio">Sin ventas en el periodo.</td></tr>`}
    </tbody></table></div>`;
  activarFiltros();
}

async function vistaCierrePersonal() {
  const periodo = leerHash().get("periodo") || "";
  const { cierre: c } = await api("/api/personal/cierre" + (periodo ? "?periodo=" + periodo : ""));
  $vista.innerHTML = `<section class="intro"><h1>Cierre mensual de caja</h1><p>Ventas cobradas frente a los egresos del plan
      de negocio${c.prorrateo < 1 ? ` (al día ${c.dias} de ${c.dias_mes}: egresos prorrateados ${(c.prorrateo * 100).toFixed(0)} %)` : ""}.</p></section>
    <form class="filtros" id="fMes"><label>Mes<input type="month" name="periodo" value="${esc(c.periodo)}"></label>
      <button class="boton chico" type="submit">Ver</button></form>
    <div class="rejilla kpi"><div class="kpi-caja"><span>Ventas cobradas</span><strong>${soles(c.ventas_cobradas)}</strong></div>
      <div class="kpi-caja"><span>Flujo neto</span><strong class="${c.flujo_neto >= 0 ? "ok" : "mal"}">${soles(c.flujo_neto)}</strong></div>
      <div class="kpi-caja"><span>Kg vendidos</span><strong>${Number(c.kg_vendidos).toFixed(1)}</strong><small>${Number(c.avance_kg).toFixed(1)} % de la meta</small></div>
      <div class="kpi-caja"><span>Avance de ventas</span><strong>${Number(c.avance_ventas).toFixed(1)} %</strong></div></div>
    ${barraEntrega("cierre", { periodo: c.periodo })}
    <div class="tabla"><table><thead><tr><th>Concepto</th><th>Importe</th></tr></thead><tbody>
      <tr><td>Ventas cobradas (todos los medios)</td><td>${soles(c.ventas_cobradas)}</td></tr>
      ${Object.entries(c.egresos).map(([k, x]) => `<tr><td>(−) ${esc(k)}</td><td>${soles(-x)}</td></tr>`).join("")}
      <tr><td><strong>FLUJO NETO DEL PERIODO</strong></td><td><strong>${soles(c.flujo_neto)}</strong></td></tr>
    </tbody></table></div>`;
  document.getElementById("fMes").addEventListener("submit", (e) => { e.preventDefault(); irCon(Object.fromEntries(new FormData(e.target))); });
}

async function vistaInventarioPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  const { inventario } = await api("/api/personal/inventario" + (v.id_tienda ? "?id_tienda=" + v.id_tienda : ""));
  const valor = inventario.reduce((s, x) => s + x.valor, 0);
  $vista.innerHTML = `<section class="intro"><h1>Inventario valorizado</h1><p>Stock por local al costo promedio, con lo que hay que reponer.</p></section>
    ${formularioFiltros(o, v, { cajero: false, texto: false, fechas: false, local: true })}
    <div class="rejilla kpi"><div class="kpi-caja"><span>Valor del inventario</span><strong>${soles(valor)}</strong></div>
      <div class="kpi-caja"><span>Por reponer</span><strong>${inventario.filter((x) => x.estado === "REPONER").length}</strong></div>
      <div class="kpi-caja"><span>Agotados</span><strong class="mal">${inventario.filter((x) => x.estado === "AGOTADO").length}</strong></div></div>
    ${barraEntrega("inventario", { id_tienda: v.id_tienda })}
    <div class="tabla"><table><thead><tr><th>Local</th><th>SKU</th><th>Producto</th><th>Stock</th><th>Mínimo</th><th>Valor</th><th>Estado</th></tr></thead>
    <tbody>${inventario.map((x) => `<tr><td>${esc(x.local)}</td><td>${esc(x.sku)}</td><td>${esc(x.producto)} ${esc(x.presentacion)}</td>
      <td>${x.stock}</td><td>${x.minimo}</td><td>${soles(x.valor)}</td>
      <td><span class="estado ${x.estado === "OK" ? "CONFIRMADO" : x.estado === "REPONER" ? "PENDIENTE" : "RECHAZADO"}">${x.estado}</span></td></tr>`).join("")}
    </tbody></table></div>`;
  activarFiltros();
}

async function vistaBitacoraPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  const q = new URLSearchParams(Object.entries({ desde: v.desde, hasta: v.hasta, id_usuario: v.id_usuario, modulo: v.modulo, texto: v.texto }).filter(([, x]) => x));
  const { eventos } = await api("/api/personal/bitacora?" + q);
  $vista.innerHTML = `<section class="intro"><h1>Bitácora de actividades</h1><p>Quién hizo qué, cuándo y desde dónde (escritorio o
      portal web). Los registros no se pueden modificar ni borrar.</p></section>
    ${formularioFiltros(o, v)}
    ${barraEntrega("bitacora", { desde: v.desde, hasta: v.hasta, id_usuario: v.id_usuario, modulo: v.modulo, texto: v.texto })}
    <div class="tabla"><table><thead><tr><th>Fecha y hora</th><th>Persona</th><th>Local</th><th>Módulo</th><th>Acción</th><th>Detalle</th><th>Origen</th></tr></thead>
    <tbody>${eventos.map((x) => `<tr class="${x.accion === "LOGIN_FALLIDO" || x.accion === "ANULACION" ? "fila-alerta" : ""}">
      <td>${esc(x.fecha.slice(0, 19))}</td><td>${esc(x.nombre || x.usuario)}<br><small>${esc((x.rol || "").toLowerCase())}</small></td>
      <td>${esc(x.local || "—")}</td><td>${esc(x.modulo)}</td><td>${esc(x.accion.replaceAll("_", " ").toLowerCase())}</td>
      <td>${esc(x.detalle || "")}</td><td>${esc(x.origen.toLowerCase())}</td></tr>`).join("") || `<tr><td colspan="7" class="vacio">Sin eventos.</td></tr>`}
    </tbody></table></div>`;
  activarFiltros();
}

async function vistaEquipoPersonal() {
  const { personal } = await api("/api/personal/personal");
  const o = await opcionesPersonal(); const puede = o.puede_personal;
  $vista.innerHTML = `<section class="intro"><h1>Personal y accesos</h1><p>Trabajadores con su cargo, local y último ingreso.
      ${puede ? "Puede activar, desactivar o generar un código de acceso nuevo (el anterior deja de servir)." : ""}</p></section>
    <div class="tabla"><table><thead><tr><th>Trabajador</th><th>Usuario</th><th>Cargo</th><th>Local</th><th>Último ingreso</th><th>Estado</th><th></th></tr></thead>
    <tbody>${personal.map((p) => `<tr><td><strong>${esc(p.nombre)}</strong></td><td>${esc(p.username)}${p.solo_lectura ? " <small>(prueba)</small>" : ""}</td>
      <td>${esc(p.cargo)}</td><td>${esc(p.local || "—")}</td><td>${p.ultimo_ingreso ? esc(fecha(p.ultimo_ingreso)) : "—"}</td>
      <td><span class="estado ${p.activo ? "CONFIRMADO" : "RECHAZADO"}">${p.activo ? "ACTIVO" : "INACTIVO"}</span></td>
      <td class="acciones">${puede && !p.solo_lectura && p.id !== estado.perfil.id_usuario ? `
        <button class="boton chico claro" data-est="${p.id}:${p.activo ? "desactivar" : "activar"}">${p.activo ? "Desactivar" : "Activar"}</button>
        ${["CAJERO", "VENDEDOR", "ENCARGADO"].includes(p.rol) ? `<button class="boton chico claro" data-cod="${p.id}">Nuevo código</button>` : ""}` : ""}</td></tr>`).join("")}
    </tbody></table></div>`;
  $vista.querySelectorAll("[data-est]").forEach((b) => b.addEventListener("click", async () => {
    const [id, acc] = b.dataset.est.split(":");
    if (!confirm(`¿${acc === "activar" ? "Activar" : "Desactivar"} a este trabajador?`)) return;
    try { await post(`/api/personal/personal/${id}/${acc}`); aviso("Listo."); vistaEquipoPersonal(); } catch (e) { aviso(e.message, true); }
  }));
  $vista.querySelectorAll("[data-cod]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("Se generará un código nuevo y el anterior dejará de funcionar. ¿Continuar?")) return;
    try { const r = await post(`/api/personal/personal/${b.dataset.cod}/codigo`);
      alert(`${r.mensaje}\n\nCódigo: ${r.codigo}\n\n(No se volverá a mostrar en el portal.)`); } catch (e) { aviso(e.message, true); }
  }));
}

async function vistaReportesPersonal() {
  const o = await opcionesPersonal(); const v = valoresFiltro(o);
  $vista.innerHTML = `<section class="intro"><h1>Reportes</h1><p>Elija un reporte: puede verlo, descargarlo, guardarlo en una
      memoria USB o enviarlo por correo con el PDF/Excel adjunto. ${textoAlcance(o)}</p></section>
    <div class="rejilla dos">${o.reportes.map((r) => `<section class="tarjeta"><h3>${esc(r.nombre)}</h3>
      <p class="vacio">${{ turno: "Elija el turno en «Caja» y use «Ver reporte».", cajeros: "Periodo actual: " + v.desde + " a " + v.hasta,
        ventas: "Periodo actual: " + v.desde + " a " + v.hasta, cierre: "Mes más reciente con ventas.",
        inventario: "Stock al momento.", bitacora: "Periodo actual: " + v.desde + " a " + v.hasta }[r.tipo]}</p>
      ${r.tipo === "turno" ? `<a class="boton chico" href="#/personal/caja">Ir a turnos de caja</a>`
        : barraEntrega(r.tipo, r.tipo === "cierre" ? { periodo: (o.ultima_fecha || "").slice(0, 7) }
          : { desde: v.desde, hasta: v.hasta })}</section>`).join("")}</div>
    ${o.correo_configurado ? "" : `<p class="vacio">Para enviar por correo, el gerente debe configurar la cuenta de envío en el sistema de escritorio.</p>`}`;
}

/* Rutas del personal que agrega este módulo (las usa el enrutador de app.js). */
const RUTAS_PERSONAL = {
  "/personal/ventas": vistaVentasPersonal, "/personal/caja": vistaCajaPersonal, "/personal/cajeros": vistaCajerosPersonal,
  "/personal/cierre": vistaCierrePersonal, "/personal/inventario": vistaInventarioPersonal,
  "/personal/bitacora": vistaBitacoraPersonal, "/personal/equipo": vistaEquipoPersonal, "/personal/reportes": vistaReportesPersonal,
};
function enlacesPersonal() {
  const o = ges.opciones; const rol = estado.perfil?.rol;
  const tipos = new Set((o?.reportes || []).map((r) => r.tipo));
  return [["#/personal", "Panel"], ["#/personal/pedidos", "Pedidos web"], ["#/personal/ventas", "Ventas"], ["#/personal/caja", "Caja"],
    tipos.has("cajeros") && ["#/personal/cajeros", "Cajeros"], tipos.has("cierre") && ["#/personal/cierre", "Cierre"],
    tipos.has("inventario") && ["#/personal/inventario", "Inventario"], o?.puede_bitacora && ["#/personal/bitacora", "Bitácora"],
    ["GERENTE", "ADMINISTRADOR"].includes(rol) && ["#/personal/equipo", "Personal"], ["#/personal/reportes", "Reportes"]]
    .filter(Boolean).map(([h, t]) => `<a href="${h}" ${location.hash.split("?")[0] === h ? 'aria-current="page"' : ""}>${t}</a>`).join("");
}

/* Portal de Quesos de Altura: clientes (pedidos y comprobantes) y personal (pedidos web, ventas, caja, reportes...).
   Las vistas de gestión del personal están en gestion.js (mismas funciones que el panel de escritorio).
   Habla con servidor_web.py; todo lo que se registra queda en la misma base del sistema de escritorio. */
"use strict";

const API = "";                       // mismo servidor que sirve el portal
const $vista = document.getElementById("vista");
const $nav = document.getElementById("nav");
const estado = { token: localStorage.getItem("qa_token") || "", perfil: null, catalogo: [], carrito: {} };

const soles = (n) => "S/ " + Number(n || 0).toLocaleString("es-PE", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const esc = (t) => String(t ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const fecha = (t) => (t || "").slice(0, 16).replace("T", " ");

function aviso(texto, mal = false) {
  const a = document.getElementById("aviso");
  a.textContent = texto; a.className = "aviso" + (mal ? " mal" : ""); a.hidden = false;
  clearTimeout(aviso.t); aviso.t = setTimeout(() => (a.hidden = true), 5000);
}

async function api(ruta, opciones = {}) {
  const cab = { "Content-Type": "application/json" };
  if (estado.token) cab.Authorization = "Bearer " + estado.token;
  const r = await fetch(API + ruta, { ...opciones, headers: { ...cab, ...(opciones.headers || {}) } });
  const datos = await r.json().catch(() => ({}));
  if (r.status === 401 && estado.token && ruta !== "/api/login") { salir(false); }
  if (!r.ok) throw new Error(datos.error || "No se pudo completar la operación.");
  return datos;
}
const post = (ruta, cuerpo) => api(ruta, { method: "POST", body: JSON.stringify(cuerpo || {}) });

async function descargarPdf(id) {
  try {
    const r = await fetch(`${API}/api/comprobantes/${id}.pdf`, { headers: { Authorization: "Bearer " + estado.token } });
    if (!r.ok) throw new Error((await r.json()).error);
    const url = URL.createObjectURL(await r.blob());
    window.open(url, "_blank");
  } catch (e) { aviso(e.message || "No se pudo abrir el comprobante.", true); }
}

/* ---------------------------------------------------------------- sesión */
function guardarSesion(token, perfil) {
  estado.token = token; estado.perfil = perfil; localStorage.setItem("qa_token", token);
}
async function salir(llamar = true) {
  if (llamar && estado.token) { try { await post("/api/logout"); } catch (_) { /* sin red */ } }
  estado.token = ""; estado.perfil = null; localStorage.removeItem("qa_token"); ges.opciones = null;
  location.hash = "#/ingresar"; pintarNav();
}
function pintarNav() {
  const p = estado.perfil;
  if (!p) {
    $nav.innerHTML = `<a href="#/">Catálogo</a><a href="#/ingresar">Iniciar sesión</a><a href="#/registro">Crear cuenta</a>`;
  } else if (p.tipo === "CLIENTE") {
    $nav.innerHTML = `<span class="quien">${esc(p.nombre)}</span><a href="#/cliente">Hacer pedido</a>
      <a href="#/mis-pedidos">Mis pedidos</a><button id="btnSalir">Cerrar sesión</button>`;
  } else {
    $nav.innerHTML = `<span class="quien">${esc(p.nombre)} · ${esc(p.cargo)}</span>${enlacesPersonal()}
      <button id="btnSalir">Cerrar sesión</button>`;
  }
  document.getElementById("btnSalir")?.addEventListener("click", () => salir());
}

/* ---------------------------------------------------------------- vistas públicas */
function tarjetaProducto(p, conCantidad) {
  const agotado = !p.disponible;
  return `<article class="producto">
    <span class="linea">Línea ${esc(p.linea)} · ${esc(p.maduracion)}</span>
    <h3>${esc(p.nombre_corto)}</h3>
    <span>${esc(p.presentacion === "1KG" ? "Pieza de 1 kg" : "Cuña al vacío de " + p.presentacion.replace("G", " g"))}</span>
    <span class="precio">${soles(p.precio)}</span>
    ${estado.perfil?.canal === "Mayorista" ? `<small>Precio mayorista: ${soles(p.precio_mayorista)}</small>` : ""}
    <span class="stock ${agotado ? "agotado" : ""}">${agotado ? "Agotado por ahora" : "Disponible en planta"}</span>
    ${conCantidad ? `<div class="cantidad"><input type="number" min="0" max="${Math.min(p.stock, 200)}" value="${estado.carrito[p.sku] || 0}"
       data-sku="${esc(p.sku)}" aria-label="Cantidad de ${esc(p.nombre_corto)} ${esc(p.presentacion)}" ${agotado ? "disabled" : ""}><span>unidades</span></div>` : ""}
  </article>`;
}

async function vistaCatalogo() {
  const { productos } = await api("/api/catalogo");
  estado.catalogo = productos;
  $vista.innerHTML = `<section class="intro"><span class="eyebrow">ARTESANÍA ANDINA · PUNO, PERÚ</span>
      <h1>Nuestros quesos, en tiempo real</h1>
      <p>Precios y disponibilidad salen directamente del sistema de la planta. Inicie sesión o cree su cuenta para hacer
      un pedido y descargar sus comprobantes.</p>
      <p><a class="boton dorado" href="#/ingresar">Iniciar sesión</a> <a class="boton claro" href="#/registro">Crear cuenta</a></p></section>
    <div class="productos">${productos.map((p) => tarjetaProducto(p, false)).join("")}</div>`;
}

function vistaIngresar() {
  $vista.innerHTML = `<section class="tarjeta login">
    <h2>Iniciar sesión</h2>
    <div class="pestanas" role="tablist">
      <button role="tab" aria-selected="true" data-tipo="cliente">Soy cliente</button>
      <button role="tab" aria-selected="false" data-tipo="personal">Personal de la empresa</button>
    </div>
    <form id="fLogin">
      <label id="lblUsuario">DNI o RUC<input name="usuario" required autocomplete="username"></label>
      <label>Contraseña o código de acceso<input name="clave" type="password" required autocomplete="current-password"></label>
      <button class="boton" type="submit">Ingresar</button>
      <p id="ayudaLogin" class="vacio">¿Primera vez? <a href="#/registro">Cree su cuenta de cliente</a>.</p>
    </form></section>`;
  let tipo = "cliente";
  $vista.querySelectorAll("[data-tipo]").forEach((b) => b.addEventListener("click", () => {
    tipo = b.dataset.tipo;
    $vista.querySelectorAll("[data-tipo]").forEach((x) => x.setAttribute("aria-selected", String(x === b)));
    document.getElementById("lblUsuario").firstChild.textContent = tipo === "cliente" ? "DNI o RUC" : "Usuario";
    document.getElementById("ayudaLogin").innerHTML = tipo === "cliente"
      ? '¿Primera vez? <a href="#/registro">Cree su cuenta de cliente</a>.'
      : "Use el mismo usuario y la misma clave o código de acceso del sistema de la empresa.";
  }));
  document.getElementById("fLogin").addEventListener("submit", async (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(e.target));
    const boton = e.target.querySelector('button[type="submit"]');
    if (boton.disabled) return;                       // evita enviar dos veces mientras espera
    boton.disabled = true; boton.textContent = "Ingresando…";
    try {
      const r = await post("/api/login", tipo === "cliente" ? { tipo, doc: d.usuario, clave: d.clave }
                                                            : { tipo, usuario: d.usuario, clave: d.clave });
      guardarSesion(r.token, r.perfil); pintarNav();
      location.hash = r.perfil.tipo === "CLIENTE" ? "#/cliente" : "#/personal";
    } catch (err) { aviso(err.message, true); boton.disabled = false; boton.textContent = "Ingresar"; }
  });
}

function vistaRegistro() {
  $vista.innerHTML = `<section class="tarjeta login" style="max-width:620px">
    <h2>Crear cuenta de cliente</h2>
    <p class="vacio">Si ya compró en nuestra planta o en ferias, use el mismo DNI o RUC: veremos su historial.</p>
    <form id="fReg">
      <div class="fila"><label>DNI o RUC<input name="doc" required inputmode="numeric" maxlength="11"></label>
        <label>Celular (WhatsApp)<input name="telefono" inputmode="tel" maxlength="12"></label></div>
      <label>Nombre o razón social<input name="nombre" required></label>
      <div class="fila"><label>Correo<input name="email" type="email"></label><label>Ciudad<input name="ciudad" value="Puno"></label></div>
      <label>Contraseña (mínimo 6 caracteres)<input name="clave" type="password" minlength="6" required autocomplete="new-password"></label>
      <button class="boton dorado" type="submit">Crear mi cuenta</button>
    </form></section>`;
  document.getElementById("fReg").addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      const r = await post("/api/clientes/registro", Object.fromEntries(new FormData(e.target)));
      guardarSesion(r.token, r.perfil); pintarNav(); aviso("Cuenta creada. ¡Bienvenido!"); location.hash = "#/cliente";
    } catch (err) { aviso(err.message, true); }
  });
}

/* ---------------------------------------------------------------- cliente */
function totalCarrito() {
  let t = 0;
  for (const p of estado.catalogo) {
    const q = estado.carrito[p.sku] || 0;
    t += q * (estado.perfil?.canal === "Mayorista" ? p.precio_mayorista : p.precio);
  }
  return t;
}
function pintarCarrito() {
  const lineas = estado.catalogo.filter((p) => estado.carrito[p.sku] > 0);
  document.getElementById("listaCarrito").innerHTML = lineas.length
    ? lineas.map((p) => `<li><span>${estado.carrito[p.sku]} × ${esc(p.nombre_corto)} ${esc(p.presentacion)}</span>
        <span>${soles(estado.carrito[p.sku] * (estado.perfil?.canal === "Mayorista" ? p.precio_mayorista : p.precio))}</span></li>`).join("")
    : `<li class="vacio">Elija cantidades en el catálogo.</li>`;
  document.getElementById("totalCarrito").textContent = soles(totalCarrito());
}

async function vistaCliente() {
  const { productos } = await api("/api/catalogo");
  estado.catalogo = productos;
  const esRuc = (estado.perfil.doc || "").length === 11;
  $vista.innerHTML = `<section class="intro"><span class="eyebrow">HOLA, ${esc(estado.perfil.nombre)}</span>
      <h1>Arme su pedido</h1><p>Elija las cantidades. El pedido queda registrado en nuestro sistema y le confirmamos
      disponibilidad, precio final y envío. Al confirmarlo, su comprobante aparecerá en «Mis pedidos».</p></section>
    <div class="dos-columnas"><div class="productos">${productos.map((p) => tarjetaProducto(p, true)).join("")}</div>
      <aside class="tarjeta carrito"><h3>Su pedido</h3><ul id="listaCarrito"></ul>
        <div class="total"><span>Total estimado</span><span id="totalCarrito">S/ 0.00</span></div>
        <form id="fPedido">
          <label>Tipo de pedido<select name="tipo_pedido"><option>Consumo personal</option><option>Caja de cata</option>
            <option>Restaurante</option><option>Tienda / reventa</option><option>Regalo</option></select></label>
          <div class="fila"><label>Ciudad<input name="ciudad" required value="Puno"></label>
            <label>Forma de pago<select name="forma_pago"><option value="TRANSFERENCIA">Transferencia</option>
              <option value="YAPE_PLIN">Yape / Plin</option><option value="EFECTIVO">Efectivo contra entrega</option>
              <option value="TARJETA">Tarjeta al entregar</option></select></label></div>
          <label>Dirección de entrega<input name="direccion" placeholder="Calle, número, referencia"></label>
          <label>Comprobante<select name="comprobante"><option value="BOLETA">Boleta</option>
            ${esRuc ? '<option value="FACTURA" selected>Factura</option>' : ""}</select></label>
          <label>Comentarios<textarea name="comentario" rows="2" maxlength="500"></textarea></label>
          <button class="boton dorado" type="submit">Enviar pedido</button>
        </form></aside></div>`;
  $vista.querySelectorAll("input[data-sku]").forEach((i) => i.addEventListener("input", () => {
    const max = Number(i.max || 0); let v = Math.max(0, Math.min(max, parseInt(i.value || "0", 10) || 0));
    if (String(v) !== i.value && i.value !== "") i.value = v;
    estado.carrito[i.dataset.sku] = v; pintarCarrito();
  }));
  pintarCarrito();
  document.getElementById("fPedido").addEventListener("submit", async (e) => {
    e.preventDefault();
    const items = Object.entries(estado.carrito).filter(([, q]) => q > 0).map(([sku, cantidad]) => ({ sku, cantidad }));
    if (!items.length) return aviso("Elija al menos un queso.", true);
    try {
      const r = await post("/api/pedidos", { items, ...Object.fromEntries(new FormData(e.target)) });
      estado.carrito = {}; aviso(r.mensaje); location.hash = "#/mis-pedidos";
    } catch (err) { aviso(err.message, true); }
  });
}

async function vistaMisPedidos() {
  const { pedidos } = await api("/api/mis-pedidos");
  $vista.innerHTML = `<section class="intro"><h1>Mis pedidos</h1><p>Estado de sus pedidos y comprobantes electrónicos.</p></section>
    ${pedidos.length ? `<div class="tabla"><table><thead><tr><th>Pedido</th><th>Fecha</th><th>Detalle</th><th>Total</th>
      <th>Estado</th><th>Comprobante</th><th></th></tr></thead><tbody>${pedidos.map((p) => `<tr>
        <td><strong>${esc(p.codigo)}</strong></td><td>${esc(fecha(p.fecha))}</td>
        <td>${p.detalle.map((d) => `${d.cantidad} × ${esc(d.nombre.split(" (")[0])} ${esc(d.presentacion)}`).join("<br>")}</td>
        <td>${soles(p.total_estimado)}</td><td><span class="estado ${esc(p.estado)}">${esc(p.estado)}</span>
          ${p.motivo_rechazo ? `<br><small>${esc(p.motivo_rechazo)}</small>` : ""}</td>
        <td>${p.id_comprobante ? `<button class="boton chico" data-pdf="${p.id_comprobante}">${esc(p.numero_comprobante)} (PDF)</button>
          <button class="boton chico claro" data-cusb="${p.id_comprobante}" title="Guardar en su computadora o USB">Guardar…</button>` : "—"}</td>
        <td>${p.estado === "PENDIENTE" ? `<button class="boton chico claro" data-cancelar="${p.id}">Cancelar</button>` : ""}</td>
      </tr>`).join("")}</tbody></table></div>` : `<p class="vacio">Todavía no tiene pedidos. <a href="#/cliente">Haga el primero</a>.</p>`}`;
  $vista.querySelectorAll("[data-pdf]").forEach((b) => b.addEventListener("click", () => descargarPdf(b.dataset.pdf)));
  activarComprobantes($vista);
  $vista.querySelectorAll("[data-cancelar]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("¿Cancelar este pedido?")) return;
    try { await post(`/api/mis-pedidos/${b.dataset.cancelar}/cancelar`, {}); aviso("Pedido cancelado."); vistaMisPedidos(); }
    catch (err) { aviso(err.message, true); }
  }));
}

/* ---------------------------------------------------------------- personal */
function bandaPrueba() {
  return estado.perfil.solo_lectura ? `<div class="banda-prueba">Cuenta de prueba: solo lectura. Puede consultar,
    pero no confirmar ni rechazar pedidos.</div>` : "";
}
const puedeAtender = () => !estado.perfil.solo_lectura && ["GERENTE", "ADMINISTRADOR", "ENCARGADO", "CAJERO"].includes(estado.perfil.rol);

async function vistaPersonal() {
  const { resumen: r } = await api("/api/personal/resumen");
  $vista.innerHTML = `<section class="intro"><span class="eyebrow">${esc(estado.perfil.cargo)}</span>
      <h1>Hola, ${esc(estado.perfil.nombre)}</h1><p>Resumen de ${esc(r.mes)} con los mismos datos del sistema de la planta.</p></section>
    ${bandaPrueba()}
    <div class="rejilla kpi">
      <div class="kpi-caja"><span>Ventas del mes</span><strong>${soles(r.ventas)}</strong><small>meta ${soles(r.meta_ventas)}</small></div>
      <div class="kpi-caja"><span>Kg vendidos</span><strong>${Number(r.kg).toFixed(1)}</strong><small>meta ${r.meta_kg} kg</small></div>
      <div class="kpi-caja"><span>Margen bruto</span><strong>${Number(r.margen_pct).toFixed(1)} %</strong><small>${r.tickets} ventas</small></div>
      <div class="kpi-caja"><span>Pedidos web pendientes</span><strong>${r.pedidos_pendientes}</strong><small>${soles(r.monto_pendiente)}</small></div>
    </div>
    <div class="rejilla dos" style="margin-top:18px">
      <section class="tarjeta"><h3>Pedidos web</h3><p>${r.pedidos_pendientes ? `Hay ${r.pedidos_pendientes} pedido(s) por atender.` : "No hay pedidos pendientes."}</p>
        <a class="boton dorado" href="#/personal/pedidos">Ver pedidos web</a></section>
      <section class="tarjeta"><h3>Alertas de stock</h3>${r.alertas.length ? `<div class="tabla"><table><thead><tr><th>SKU</th><th>Stock</th>
        <th>Mínimo</th><th>Estado</th></tr></thead><tbody>${r.alertas.map((a) => `<tr><td>${esc(a.sku)}</td><td>${a.stock}</td>
        <td>${a.minimo}</td><td>${esc(a.estado)}</td></tr>`).join("")}</tbody></table></div>` : `<p class="vacio">Sin alertas.</p>`}</section>
    </div>`;
}

async function vistaPedidosPersonal() {
  const filtro = new URLSearchParams(location.hash.split("?")[1] || "").get("estado") ?? "PENDIENTE";
  const { pedidos } = await api(`/api/personal/pedidos${filtro ? "?estado=" + filtro : ""}`);
  const ok = puedeAtender();
  $vista.innerHTML = `<section class="intro"><h1>Pedidos web</h1><p>Al confirmar, el pedido se registra como venta en la
      planta (stock, kardex, caja y comprobante) y el cliente ve su comprobante en su cuenta.</p></section>
    ${bandaPrueba()}
    <p class="acciones">${["PENDIENTE", "CONFIRMADO", "RECHAZADO", "CANCELADO", ""].map((e) =>
      `<a class="boton chico ${e === filtro ? "" : "claro"}" href="#/personal/pedidos?estado=${e}">${e || "Todos"}</a>`).join("")}</p>
    ${pedidos.length ? `<div class="tabla"><table><thead><tr><th>Pedido</th><th>Cliente</th><th>Detalle</th><th>Entrega y pago</th>
      <th>Total</th><th>Estado</th><th>Acciones</th></tr></thead><tbody>${pedidos.map((p) => `<tr>
      <td><strong>${esc(p.codigo)}</strong><br><small>${esc(fecha(p.fecha))}</small></td>
      <td>${esc(p.cliente)}<br><small>${esc(p.nro_doc)} · ${esc(p.canal || "")}${p.telefono ? " · " + esc(p.telefono) : ""}</small></td>
      <td>${p.detalle.map((d) => `${d.cantidad} × ${esc(d.sku)}`).join("<br>")}${p.comentario ? `<br><small>“${esc(p.comentario)}”</small>` : ""}</td>
      <td>${esc(p.ciudad || "")}${p.direccion ? "<br><small>" + esc(p.direccion) + "</small>" : ""}<br><small>${esc(p.forma_pago)} · ${esc(p.comprobante)}</small></td>
      <td>${soles(p.total_estimado)}</td>
      <td><span class="estado ${esc(p.estado)}">${esc(p.estado)}</span>${p.atendido_por ? `<br><small>${esc(p.atendido_por)}</small>` : ""}</td>
      <td class="acciones">${p.estado === "PENDIENTE" ? `<button class="boton chico exito" data-ok="${p.id}" ${ok ? "" : "disabled"}>Confirmar</button>
        <button class="boton chico peligro" data-no="${p.id}" ${ok ? "" : "disabled"}>Rechazar</button>` : ""}
        ${p.id_comprobante ? `<button class="boton chico claro" data-pdf="${p.id_comprobante}">${esc(p.numero_comprobante)}</button>` : ""}</td>
    </tr>`).join("")}</tbody></table></div>` : `<p class="vacio">No hay pedidos en este estado.</p>`}`;
  $vista.querySelectorAll("[data-pdf]").forEach((b) => b.addEventListener("click", () => descargarPdf(b.dataset.pdf)));
  $vista.querySelectorAll("[data-ok]").forEach((b) => b.addEventListener("click", async () => {
    if (!confirm("¿Confirmar el pedido y registrar la venta con su comprobante?")) return;
    try { const r = await post(`/api/personal/pedidos/${b.dataset.ok}/confirmar`, {});
      aviso(`Venta registrada: ${r.venta.comprobante} por ${soles(r.venta.total)}.`); vistaPedidosPersonal(); }
    catch (err) { aviso(err.message, true); }
  }));
  $vista.querySelectorAll("[data-no]").forEach((b) => b.addEventListener("click", async () => {
    const motivo = prompt("Motivo del rechazo (el cliente lo verá):", "Sin stock suficiente para la fecha pedida");
    if (!motivo) return;
    try { await post(`/api/personal/pedidos/${b.dataset.no}/rechazar`, { motivo }); aviso("Pedido rechazado."); vistaPedidosPersonal(); }
    catch (err) { aviso(err.message, true); }
  }));
}

/* ---------------------------------------------------------------- enrutador */
async function enrutar() {
  const ruta = location.hash.replace(/^#/, "").split("?")[0] || "/";
  if (estado.token && !estado.perfil) {
    try { estado.perfil = (await api("/api/yo")).perfil; } catch (_) { estado.token = ""; localStorage.removeItem("qa_token"); }
  }
  if (estado.perfil?.tipo === "PERSONAL") { try { await opcionesPersonal(); } catch (_) { /* se reintenta luego */ } }
  pintarNav();
  const p = estado.perfil;
  try {
    if (ruta === "/ingresar") return vistaIngresar();
    if (ruta === "/registro") return vistaRegistro();
    if (ruta.startsWith("/personal")) {
      if (p?.tipo !== "PERSONAL") { location.hash = "#/ingresar"; return; }
      if (RUTAS_PERSONAL[ruta]) return await RUTAS_PERSONAL[ruta]();
      return ruta === "/personal/pedidos" ? vistaPedidosPersonal() : vistaPersonal();
    }
    if (ruta === "/cliente" || ruta === "/mis-pedidos") {
      if (p?.tipo !== "CLIENTE") { location.hash = "#/ingresar"; return; }
      return ruta === "/cliente" ? vistaCliente() : vistaMisPedidos();
    }
    if (p?.tipo === "CLIENTE") { location.hash = "#/cliente"; return; }
    if (p?.tipo === "PERSONAL") { location.hash = "#/personal"; return; }
    return vistaCatalogo();
  } catch (e) {
    window.scrollTo(0, 0);
    $vista.innerHTML = `<p class="error">${esc(e.message || "No se pudo conectar con el servidor de la empresa.")}</p>`;
  }
}
window.addEventListener("hashchange", enrutar);
enrutar();

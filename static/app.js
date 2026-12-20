let S = { user: null, csrf: "" };
const $ = (s, r = document) => r.querySelector(s);
const view = $("#view");
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const ICON = {
  basket: `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9h18l-1.8 9.4a2 2 0 0 1-2 1.6H6.8a2 2 0 0 1-2-1.6z"/><path d="M8 9l3-5M16 9l-3-5"/><path d="M9.5 13v4M12 13v4M14.5 13v4"/></svg>`,
  plus: `<svg class="ic" viewBox="0 0 24 24" aria-hidden="true"><path d="M3 9h18l-1.8 9.4a2 2 0 0 1-2 1.6H6.8a2 2 0 0 1-2-1.6z"/><path d="M8 9l3-5M16 9l-3-5"/><path d="M12 12.5v5M9.5 15h5"/></svg>`,
};
const img = (src, alt, cls = "") => `<img class="${cls}" src="${esc(src)}" alt="${esc(alt)}" loading="lazy" onerror="this.onerror=null;this.src='/static/img/part.svg'">`;
async function cartCount() {
  const b = $("#cartn"); if (!b) return;
  const c = await fetch("/api/cart").then(r => r.ok ? r.json() : { items: [] }).catch(() => ({ items: [] }));
  const n = c.items.reduce((a, i) => a + i.qty, 0);
  b.textContent = n; b.hidden = !n;
}
const money = n => "₹" + Number(n || 0).toLocaleString("en-IN", { minimumFractionDigits: 2, maximumFractionDigits: 2 });

function toast(msg, bad) {
  const t = $("#toast"); t.textContent = msg; t.className = "show" + (bad ? " err" : "");
  clearTimeout(toast.t); toast.t = setTimeout(() => t.className = "", 3000);
}
async function api(path, method = "GET", data) {
  const opt = { method, headers: { "X-CSRF-Token": S.csrf } };
  if (data !== undefined) { opt.headers["Content-Type"] = "application/json"; opt.body = JSON.stringify(data); }
  const r = await fetch("/api" + path, opt);
  const j = await r.json().catch(() => ({}));
  if (!r.ok) { toast(j.error || "Something went wrong", true); const e = new Error(j.error); e.isApi = true; throw e; }
  return j;
}
const safe = fn => async (...a) => {
  try { await fn(...a); }
  catch (e) { if (e.isApi) return; console.error(e); toast("Unexpected error. Please try again.", true); }
};

async function boot() {
  const m = await fetch("/api/me").then(r => r.json());
  S.user = m.user; S.csrf = m.csrf;
  renderNav(); go(location.hash.slice(1) || "shop");
}
function renderNav() {
  const u = S.user, l = (id, t) => `<a data-r="${id}">${t}</a>`;
  let h = l("shop", "Shop");
  if (!u) h += l("login", "Login") + l("register", "Register");
  else if (u.role === "admin") h += l("inventory", "Inventory") + l("suppliers", "Suppliers") + l("orders", "Orders") + l("reports", "Reports");
  else h += l("cart", `${ICON.basket} Basket <span id="cartn" class="badge" hidden></span>`) + l("orders", "My orders");
  if (u) h += `<a id="out">Logout (${esc(u.name)})</a>`;
  $("#nav").innerHTML = h;
  document.querySelectorAll("#nav a[data-r]").forEach(a => a.onclick = () => go(a.dataset.r));
  cartCount();
  const o = $("#out"); if (o) o.onclick = async () => { await api("/logout", "POST"); await boot(); go("shop"); };
}
function go(route, arg) {
  location.hash = route;
  document.querySelectorAll("#nav a").forEach(a => a.classList.toggle("on", a.dataset.r === route));
  const needs = { cart: 0, orders: 0, inventory: 1, suppliers: 1, reports: 1 };
  const known = ["shop", "login", "register", "cart", "orders", "inventory", "suppliers", "reports"];
  if (!known.includes(route)) route = "shop";
  if (route in needs && !S.user) route = "login";
  if (needs[route] === 1 && S.user?.role !== "admin") route = "shop";
  pages[route](arg);
}

const pages = {};
// ---------------------------------------------------------------- auth
pages.login = () => {
  view.innerHTML = `<form class="card auth"><h2>Login</h2>
    <label>Email<input name="email" type="email" required></label>
    <label>Password<input name="password" type="password" required></label>
    <button>Login</button></form>`;
  $("form").onsubmit = safe(async e => {
    e.preventDefault(); const f = Object.fromEntries(new FormData(e.target));
    const r = await api("/login", "POST", f); await boot(); go(r.role === "admin" ? "inventory" : "shop");
  });
};
pages.register = () => {
  view.innerHTML = `<form class="card auth"><h2>Create account</h2>
    <label>Name<input name="name" required></label>
    <label>Email<input name="email" type="email" required></label>
    <label>Phone<input name="phone"></label>
    <label>GSTIN (optional, for business invoices)<input name="gstin" maxlength="15" style="text-transform:uppercase"></label>
    <label>Password (8+ characters)<input name="password" type="password" minlength="8" required></label>
    <button>Register</button></form>`;
  $("form").onsubmit = safe(async e => {
    e.preventDefault(); await api("/register", "POST", Object.fromEntries(new FormData(e.target)));
    await boot(); toast("Welcome!"); go("shop");
  });
};

// ---------------------------------------------------------------- shop
pages.shop = async () => {
  const v = await api("/vehicles");
  const makes = [...new Set(v.vehicles.map(x => x.make))];
  view.innerHTML = `<section class="hero"><div><div class="kick">Cars · Bikes · Performance</div><h2>Race-ready <em>spare parts</em></h2>
    <p>Genuine brakes, filters, ignition and electrical parts for your car or bike. Pick your vehicle and get back on the track.</p>
    <div class="chips"><span>Brakes</span><span>Filters</span><span>Ignition</span><span>Electrical</span></div></div>
    ${img("/static/img/hero.svg", "Sports car and superbike", "heroimg")}</section>
    <div class="card"><h2>Find spare parts</h2><div class="row">
    <label>Search<input id="q" placeholder="name, SKU, brand"></label>
    <label>Category<select id="cat"><option value="">All</option>${v.categories.map(c => `<option>${esc(c)}</option>`).join("")}</select></label>
    <label>Make<select id="make"><option value="">Any</option>${makes.map(c => `<option>${esc(c)}</option>`).join("")}</select></label>
    <label>Model<select id="model"><option value="">Any</option></select></label>
    <label>Year<input id="year" type="number" min="1980" max="2100" style="width:90px"></label>
    <button id="go">Search</button></div></div><div id="parts" class="grid"></div>`;
  $("#make").onchange = () => {
    $("#model").innerHTML = `<option value="">Any</option>` + v.vehicles.filter(x => x.make === $("#make").value).map(x => `<option>${esc(x.model)}</option>`).join("");
  };
  const search = safe(async () => {
    const p = new URLSearchParams();
    [["q", "#q"], ["category", "#cat"], ["make", "#make"], ["model", "#model"], ["year", "#year"]].forEach(([k, s]) => { if ($(s).value) p.set(k, $(s).value); });
    const parts = await api("/parts?" + p);
    $("#parts").innerHTML = parts.map(x => `<div class="card product">${img(x.image, x.name, "pimg")}<h3>${esc(x.name)}</h3>
      <div class="mute">${esc(x.sku)} · ${esc(x.brand)} · ${esc(x.category)}</div>
      <div class="price">${money(x.price)} <span class="mute">+ ${x.gst_rate}% GST</span></div>
      <div class="mute">Fits: ${x.compat.map(c => `${esc(c.make)} ${esc(c.model)} ${c.year_from || ""}-${c.year_to || ""}`).join("; ") || "universal"}</div>
      <p>${x.available > 0 ? `<span class="tag paid">${x.available} in stock</span>` : `<span class="tag cancelled">Out of stock</span>`}</p>
      ${S.user?.role === "customer" ? `<button data-id="${x.id}" ${x.available ? "" : "disabled"}>${ICON.plus} Add to basket</button>` : ""}</div>`).join("") || `<p class="mute">No parts found.</p>`;
    document.querySelectorAll("#parts button[data-id]").forEach(b => b.onclick = safe(async () => {
      const cart = await api("/cart"); const cur = cart.items.find(i => i.part_id == b.dataset.id)?.qty || 0;
      await api("/cart", "POST", { part_id: +b.dataset.id, qty: cur + 1 }); toast("Added to basket"); cartCount();
    }));
    if (!S.user) $("#parts").insertAdjacentHTML("afterbegin", `<p class="mute">Log in to add parts to your basket.</p>`);
  });
  $("#go").onclick = search; $("#q").onkeydown = e => e.key === "Enter" && search(); search();
};

// ---------------------------------------------------------------- cart
pages.cart = safe(async () => {
  const c = await api("/cart");
  view.innerHTML = `<div class="card"><h2>${ICON.basket} Your basket</h2>${c.items.length ? `<table><tr><th>Part</th><th class="n">Price</th><th>Qty</th><th class="n">GST</th><th class="n">Line</th><th></th></tr>
    ${c.items.map(i => `<tr><td class="partcell">${img(i.image, i.name, "thumb")}<span>${esc(i.name)}<div class="mute">${esc(i.sku)}</div></span></td><td class="n">${money(i.price)}</td>
    <td><input type="number" min="1" max="${i.available}" value="${i.qty}" data-id="${i.part_id}" style="width:70px"></td>
    <td class="n">${i.gst_rate}%</td><td class="n">${money(i.line)}</td><td><button class="sec" data-rm="${i.part_id}">Remove</button></td></tr>`).join("")}
    </table><p class="n" style="text-align:right">Subtotal ${money(c.subtotal)}<br>GST ${money(c.tax)}<br><b>Total ${money(c.total)}</b></p>
    <button id="place">${ICON.basket} Place order</button>` : `<div class="empty">${img("/static/img/basket-empty.svg", "Empty basket", "emptyimg")}<p class="mute">Your basket is empty.</p><button id="shopnow">Browse parts</button></div>`}</div>`;
  document.querySelectorAll("input[data-id]").forEach(i => i.onchange = safe(async () => { await api("/cart", "POST", { part_id: +i.dataset.id, qty: +i.value }); pages.cart(); }));
  document.querySelectorAll("[data-rm]").forEach(b => b.onclick = safe(async () => { await api("/cart", "POST", { part_id: +b.dataset.rm, qty: 0 }); pages.cart(); }));
  const sn = $("#shopnow"); if (sn) sn.onclick = () => go("shop");
  cartCount();
  const p = $("#place"); if (p) p.onclick = safe(async () => { const r = await api("/orders", "POST"); toast("Order placed. Stock reserved - please pay."); go("orders"); });
});

// -------------------------------------------------------------- orders
pages.orders = safe(async () => {
  const os = await api("/orders"), admin = S.user.role === "admin";
  view.innerHTML = `<div class="card"><h2>${admin ? "All orders" : "My orders"}</h2><table>
    <tr><th>#</th>${admin ? "<th>Customer</th>" : ""}<th>Date</th><th>Items</th><th class="n">Total</th><th>Status</th><th></th></tr>
    ${os.map(o => `<tr><td>${o.id}</td>${admin ? `<td>${esc(o.customer)}</td>` : ""}<td>${esc(o.created_at)}</td>
    <td>${o.items.map(i => `${esc(i.name)} ×${i.qty}`).join("<br>")}</td><td class="n">${money(o.total)}</td>
    <td><span class="tag ${o.status}">${o.status}</span>${o.status === "pending" && o.expires_at ? `<div class="mute">Pay before ${esc(o.expires_at)}</div>` : ""}</td><td>
    ${o.status === "pending" ? `<button data-pay="${o.id}">Pay</button> <button class="bad" data-cancel="${o.id}">Cancel</button>` : ""}
    ${o.status === "paid" ? `<button class="sec" data-bill="${o.id}">Bill</button>` : ""}</td></tr>`).join("") || `<tr><td class="mute">No orders yet.</td></tr>`}</table></div>`;
  document.querySelectorAll("[data-pay]").forEach(b => b.onclick = () => payDialog(+b.dataset.pay));
  document.querySelectorAll("[data-cancel]").forEach(b => b.onclick = safe(async () => {
    if (!confirm("Cancel this order?")) return; await api(`/orders/${b.dataset.cancel}/cancel`, "POST"); toast("Order cancelled"); pages.orders();
  }));
  document.querySelectorAll("[data-bill]").forEach(b => b.onclick = () => pages.bill(+b.dataset.bill));
});
function payDialog(id) {
  const opts = ["upi", "card"].concat(S.user.role === "admin" ? ["cash"] : []);
  view.innerHTML = `<form class="card auth"><h2>Pay for order #${id}</h2><p class="mute">Payment is simulated; no real money moves.</p>
    <label>Method<select name="method">${opts.map(o => `<option value="${o}">${o.toUpperCase()}</option>`).join("")}</select></label>
    <button>Confirm payment</button> <button type="button" class="sec" id="back">Back</button></form>`;
  $("#back").onclick = () => pages.orders();
  $("form").onsubmit = safe(async e => { e.preventDefault(); await api(`/orders/${id}/pay`, "POST", { method: e.target.method.value }); toast("Payment successful"); pages.bill(id); });
}
pages.bill = safe(async id => {
  const b = await api(`/orders/${id}/bill`), inter = b.igst > 0;
  view.innerHTML = `<div class="card invoice"><h2>${esc(b.shop)}</h2><div class="mute">GSTIN ${esc(b.gstin)}</div><hr>
    <p><b>Tax invoice ${esc(b.invoice_no)}</b><br>Date: ${esc(b.paid_at)}<br>Customer: ${esc(b.customer)}${b.customer_gstin ? `<br>Customer GSTIN: ${esc(b.customer_gstin)}` : ""}
    <br>Supply: ${esc(b.supply)}<br>Payment: ${esc(b.payment_method).toUpperCase()} (${esc(b.payment_ref)})</p>
    <table><tr><th>Item</th><th>HSN</th><th class="n">Qty</th><th class="n">Rate</th><th class="n">Taxable</th><th class="n">${inter ? "IGST" : "CGST"}</th>${inter ? "" : '<th class="n">SGST</th>'}</tr>
    ${b.items.map(i => `<tr><td>${esc(i.name)}<div class="mute">${esc(i.sku)}</div></td><td>${esc(i.hsn || "-")}</td><td class="n">${i.qty}</td><td class="n">${money(i.unit_price)}</td><td class="n">${money(i.line)}</td>
      <td class="n">${inter ? `${money(i.igst)} <span class="mute">${i.gst_rate}%</span>` : `${money(i.cgst)} <span class="mute">${i.gst_rate / 2}%</span>`}</td>${inter ? "" : `<td class="n">${money(i.sgst)} <span class="mute">${i.gst_rate / 2}%</span></td>`}</tr>`).join("")}</table>
    <p style="text-align:right">Taxable value ${money(b.subtotal)}<br>${inter ? `IGST ${money(b.igst)}` : `CGST ${money(b.cgst)}<br>SGST ${money(b.sgst)}`}<br><b>Total ${money(b.total)}</b></p>
    <button class="noprint" onclick="window.print()">Print</button> <button class="sec noprint" id="back">Back</button></div>`;
  $("#back").onclick = () => go("orders");
});

// ----------------------------------------------------------- inventory
pages.inventory = safe(async () => {
  const [parts, sups] = await Promise.all([api("/parts"), api("/admin/suppliers")]);
  const sn = id => sups.find(s => s.id === id)?.name || "-";
  view.innerHTML = `<div class="card"><div class="row"><h2 style="margin:0">Inventory</h2><button id="new">+ New part</button></div>
    <table><tr><th>SKU</th><th>Part</th><th class="n">Price</th><th class="n">Cost</th><th class="n">GST</th><th class="n">Stock</th><th class="n">Reserved</th><th>Supplier</th><th></th></tr>
    ${parts.map(p => `<tr><td>${esc(p.sku)}</td><td class="partcell">${img(p.image, p.name, "thumb")}<span>${esc(p.name)}<div class="mute">${esc(p.brand)} · ${esc(p.category)}</div></span></td><td class="n">${money(p.price)}</td><td class="n">${money(p.cost)}</td>
    <td class="n">${p.gst_rate}%</td><td class="n ${p.available <= p.min_stock ? "low" : ""}">${p.stock}</td><td class="n">${p.reserved}</td><td>${esc(sn(p.supplier_id))}</td>
    <td><button class="sec" data-ed="${p.id}">Edit</button> <button class="sec" data-rs="${p.id}">+Stock</button> <button class="bad" data-del="${p.id}">Delete</button></td></tr>`).join("")}</table></div>`;
  $("#new").onclick = () => partForm(null, sups);
  document.querySelectorAll("[data-ed]").forEach(b => b.onclick = () => partForm(parts.find(p => p.id == b.dataset.ed), sups));
  document.querySelectorAll("[data-rs]").forEach(b => b.onclick = safe(async () => {
    const q = parseInt(prompt("Quantity received?")); if (!(q > 0)) return;
    await api(`/admin/parts/${b.dataset.rs}/restock`, "POST", { qty: q }); toast("Stock updated"); pages.inventory();
  }));
  document.querySelectorAll("[data-del]").forEach(b => b.onclick = safe(async () => {
    if (!confirm("Remove this part from the catalogue?")) return; await api(`/admin/parts/${b.dataset.del}`, "DELETE"); pages.inventory();
  }));
});
function partForm(p, sups) {
  p = p ? { ...p, image: p.custom_image } : { gst_rate: 18, stock: 0, min_stock: 5, compat: [] };
  const f = (n, l, t = "text", ex = "") => `<label>${l}<input name="${n}" type="${t}" value="${esc(p[n] ?? "")}" ${ex}></label>`;
  view.innerHTML = `<form class="card"><h2>${p.id ? "Edit" : "New"} part</h2><div class="row">
    ${f("sku", "SKU", "text", "required")}${f("name", "Name", "text", "required")}${f("category", "Category")}${f("brand", "Brand")}${f("hsn", "HSN code", "text", 'pattern="\\d{4,8}" maxlength="8"')}</div><div class="row">
    ${f("price", "Price (₹)", "number", 'step="0.01" min="0" required')}${f("cost", "Cost (₹)", "number", 'step="0.01" min="0"')}${f("gst_rate", "GST %", "number", 'step="0.01" min="0" max="100"')}
    ${f("stock", "Stock", "number", 'min="0"')}${f("min_stock", "Reorder level", "number", 'min="0"')}
    <label>Supplier<select name="supplier_id"><option value="">-</option>${sups.map(s => `<option value="${s.id}" ${s.id === p.supplier_id ? "selected" : ""}>${esc(s.name)}</option>`).join("")}</select></label></div>
    <div class="row">${f("image", "Image link (https://… or leave blank for the default picture)", "text", 'maxlength="500" placeholder="https://"')}</div>
    <label>Compatible vehicles (one per line: Make, Model, YearFrom, YearTo)
    <textarea name="compat" rows="4">${p.compat.map(c => [c.make, c.model, c.year_from ?? "", c.year_to ?? ""].join(", ")).join("\n")}</textarea></label><br>
    <button>Save</button> <button type="button" class="sec" id="back">Cancel</button></form>`;
  $("#back").onclick = () => pages.inventory();
  $("form").onsubmit = safe(async e => {
    e.preventDefault(); const d = Object.fromEntries(new FormData(e.target));
    d.compat = d.compat.split("\n").map(l => l.split(",").map(s => s.trim())).filter(a => a[0] && a[1]).map(a => ({ make: a[0], model: a[1], year_from: a[2], year_to: a[3] }));
    await api(p.id ? `/admin/parts/${p.id}` : "/admin/parts", p.id ? "PUT" : "POST", d); toast("Saved"); pages.inventory();
  });
}

// ----------------------------------------------------------- suppliers
pages.suppliers = safe(async () => {
  const s = await api("/admin/suppliers"), ro = await api("/admin/reorder");
  view.innerHTML = `<div class="card"><h2>Suppliers</h2><table><tr><th>Name</th><th>Contact</th><th>Phone</th><th>Email</th><th></th></tr>
    ${s.map(x => `<tr><td>${esc(x.name)}</td><td>${esc(x.contact)}</td><td>${esc(x.phone)}</td><td>${esc(x.email)}</td><td><button class="sec" data-ed="${x.id}">Edit</button> <button class="bad" data-del="${x.id}">Delete</button></td></tr>`).join("")}</table>
    <h3 style="margin-top:16px">Add supplier</h3><form id="sf" class="row">
    <label>Name<input name="name" required></label><label>Contact<input name="contact"></label><label>Phone<input name="phone"></label><label>Email<input name="email" type="email"></label><label>Address<input name="address"></label><button>Add</button></form></div>
    <div class="card"><h2>Reorder list</h2>${Object.keys(ro).length ? Object.entries(ro).map(([k, items]) => `<h3>${esc(k)}</h3><table><tr><th>SKU</th><th>Part</th><th class="n">Available</th><th class="n">Suggested order</th></tr>
    ${items.map(i => `<tr><td>${esc(i.sku)}</td><td>${esc(i.name)}</td><td class="n low">${i.available}</td><td class="n">${i.suggested_qty}</td></tr>`).join("")}</table>`).join("") : `<p class="mute">Nothing to reorder.</p>`}</div>`;
  $("#sf").onsubmit = safe(async e => { e.preventDefault(); await api("/admin/suppliers", "POST", Object.fromEntries(new FormData(e.target))); pages.suppliers(); });
  document.querySelectorAll("[data-del]").forEach(b => b.onclick = safe(async () => { if (!confirm("Delete supplier?")) return; await api(`/admin/suppliers/${b.dataset.del}`, "DELETE"); pages.suppliers(); }));
  document.querySelectorAll("[data-ed]").forEach(b => b.onclick = safe(async () => {
    const x = s.find(q => q.id == b.dataset.ed); const name = prompt("Name", x.name); if (!name) return;
    await api(`/admin/suppliers/${x.id}`, "PUT", { ...x, name, contact: prompt("Contact", x.contact || "") ?? x.contact, phone: prompt("Phone", x.phone || "") ?? x.phone }); pages.suppliers();
  }));
});

// ------------------------------------------------------------- reports
pages.reports = safe(async () => {
  const from = $("#from")?.value || "", to = $("#to")?.value || "";
  const r = await api(`/admin/reports?from=${from}&to=${to}`);
  view.innerHTML = `<div class="card"><h2>Reports</h2><div class="row"><label>From<input id="from" type="date" value="${from}"></label><label>To<input id="to" type="date" value="${to}"></label>
    <button id="apply">Apply</button><a href="/api/admin/reports.csv?from=${from}&to=${to}"><button class="sec" type="button">Export CSV</button></a></div>
    <div class="stats"><div class="stat">Paid orders<b>${r.orders}</b></div><div class="stat">Revenue<b>${money(r.revenue)}</b></div><div class="stat">GST collected<b>${money(r.tax)}</b></div>
    <div class="stat">Profit (ex-GST)<b>${money(r.profit)}</b></div><div class="stat">Stock at cost<b>${money(r.inventory_cost)}</b></div><div class="stat">Stock at price<b>${money(r.inventory_value)}</b></div></div></div>
    <div class="card"><h3>Top sellers</h3><table><tr><th>SKU</th><th>Part</th><th class="n">Qty</th><th class="n">Revenue</th></tr>${r.top.map(t => `<tr><td>${esc(t.sku)}</td><td>${esc(t.name)}</td><td class="n">${t.qty}</td><td class="n">${money(t.revenue)}</td></tr>`).join("") || `<tr><td class="mute">No sales.</td></tr>`}</table></div>
    <div class="card"><h3>Daily sales</h3><table><tr><th>Day</th><th class="n">Orders</th><th class="n">Total</th></tr>${r.daily.map(d => `<tr><td>${d.day}</td><td class="n">${d.orders}</td><td class="n">${money(d.total)}</td></tr>`).join("") || `<tr><td class="mute">No sales.</td></tr>`}</table></div>
    <div class="card"><h3>Low stock</h3><table><tr><th>SKU</th><th>Part</th><th class="n">Stock</th><th class="n">Reserved</th><th class="n">Reorder level</th></tr>${r.low_stock.map(l => `<tr><td>${esc(l.sku)}</td><td>${esc(l.name)}</td><td class="n low">${l.stock}</td><td class="n">${l.reserved}</td><td class="n">${l.min_stock}</td></tr>`).join("") || `<tr><td class="mute">All stocked.</td></tr>`}</table></div>`;
  $("#apply").onclick = pages.reports;
});

boot();

// Mobile: tag each table cell with its column heading so CSS can show rows as labelled cards.
function labelCells() {
  view.querySelectorAll("table").forEach(t => {
    const heads = [...t.querySelectorAll("th")].map(h => h.textContent.trim());
    if (!heads.length) return;
    t.querySelectorAll("tr").forEach(tr => [...tr.children].forEach((td, i) => {
      if (td.tagName === "TD" && !td.hasAttribute("data-label")) td.setAttribute("data-label", tr.children.length === 1 ? "" : heads[i] || "");
    }));
  });
}
new MutationObserver(labelCells).observe(view, { childList: true, subtree: true });

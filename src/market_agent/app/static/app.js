"use strict";
const $ = id => document.getElementById(id);
const SLEEVES = [["engine", "מנוע השווקים", "--c1"], ["ideas", "רעיונות הסוכן", "--c2"], ["cash", "ריבית (BOXX)", "--c3"], ["free", "מזומן", "--c4"]];
const usd = x => (x < 0 ? "-" : "") + "$" + Math.abs(Math.round(x)).toLocaleString("en-US");
const sgn = x => (x > 0 ? "+" : "") + usd(x);
const pct = x => (Math.abs(x) < 0.0005 ? "0" : (x * 100).toFixed(Math.abs(x) < 0.1 ? 1 : 0)) + "%";
const el = (tag, props = {}, ...kids) => { const e = document.createElement(tag); Object.assign(e, props); kids.forEach(k => e.append(k)); return e; };
const num = (text, cls = "") => el("span", { className: "n " + cls, textContent: text });
const tz = { timeZone: "Asia/Jerusalem", hour: "2-digit", minute: "2-digit" };
let lastMsg = 0, seenMsg = +(localStorage.getItem("seen") || 0), tab = "home";

async function api(path, opts = {}) {
  const r = await fetch(path, { credentials: "same-origin", ...opts, headers: { "content-type": "application/json", "x-app": "1", ...(opts.headers || {}) } });
  if (r.status === 401) { show("login"); throw new Error("login"); }
  if (!r.ok) { let m = r.statusText; try { m = (await r.json()).detail || m; } catch (e) {} throw new Error(m); }
  return r.json();
}
function show(id) {
  for (const s of ["login", "home", "feed"]) $(s).hidden = s !== id;
  $("tabs").hidden = id === "login";
  document.querySelectorAll("nav button").forEach(b => b.setAttribute("aria-selected", b.dataset.t === id));
  if (id !== "login") tab = id;
  if (id === "feed") { seenMsg = lastMsg; localStorage.setItem("seen", seenMsg); $("unread").hidden = true; }
}

function renderStatus(d) {
  const eq = d.equity, s = { ...d.sleeves, free: Math.max(0, d.cash) };
  $("updated").textContent = "עודכן " + new Date(d.time).toLocaleTimeString("he-IL", tz) + " שעון ישראל";
  const M = { on: ["מסחר אוטומטי פועל", "--good"], paused: ["קניות עצורות", "--warn"], off: ["מסחר אוטומטי כבוי", "--ink2"] }[d.mode];
  $("mode").replaceChildren(el("i", { style: `background:var(${M[1]})` }), M[0]);
  $("equity").textContent = usd(eq);
  $("change").replaceChildren(...(d.change == null ? ["השינוי היומי יופיע אחרי הסיכום הראשון"] :
    ["מאז הסיכום הקודם: ", num(sgn(d.change), d.change >= 0 ? "up" : "down")]));
  const parts = SLEEVES.filter(([k]) => s[k] > 0.5);
  $("bar").replaceChildren(...parts.map(([k, , c]) => el("span", { style: `flex:${s[k]};background:var(${c})`, title: "" })));
  $("bar").setAttribute("aria-label", parts.map(([k, n]) => `${n} ${pct(s[k] / eq)}`).join(", "));
  $("sleeves").replaceChildren(...SLEEVES.filter(([k]) => k !== "free" || s.free > 0.5).map(([k, n, c]) => {
    const extra = d.pnl && d.pnl[k] != null && k !== "cash" && k !== "free" ? [" ", num(sgn(d.pnl[k]), d.pnl[k] >= 0 ? "up" : "down")] : [];
    return el("div", { className: "row" }, el("b", { style: `background:var(${c})` }), el("span", {}, n, ...extra),
      num(usd(s[k] || 0)), el("span", { className: "p n", textContent: pct((s[k] || 0) / eq) }));
  }));
  $("dead").textContent = d.dead.length ? `לא נספר: ${d.dead.map(x => x.symbol + " " + usd(x.value)).join(", ")} (חברה שנקנתה, חשבון הדמו לא משלם עליה)` : "";
  const paused = d.mode === "paused";
  $("pauseBtn").textContent = paused ? "▶ המשך קניות" : "⏸ עצור קניות";
  $("pauseBtn").className = paused ? "primary" : "danger";
  $("pauseBtn").dataset.paused = paused ? "1" : "";
  $("stoppedCard").hidden = !d.stopped.length;
  $("stoppedCard").textContent = d.stopped.length ? "🛑 עצרו אחרי הפסד של 10%: " + d.stopped.map(k => SLEEVES.find(x => x[0] === k)[1]).join(", ") + ". 'המשך קניות' מפעיל אותם שוב." : "";
  const names = { engine: "מנוע", ideas: "רעיון", cash: "ריבית", manual: "ידני" };
  $("pos").replaceChildren(...(d.positions.length ? d.positions.map(p => el("tr", {},
    el("td", {}, el("div", { textContent: p.name }), el("div", { className: "muted", textContent: `${p.symbol} · ${names[p.sleeve]}` })),
    el("td", { className: "r" }, num(usd(p.value)), el("div", { className: "muted" }, num(pct(p.pct)))),
    el("td", {}, num(sgn(p.pnl), p.pnl >= 0 ? "up" : "down"), el("div", { className: "muted" }, num((p.pnl_pct >= 0 ? "+" : "") + (p.pnl_pct * 100).toFixed(1) + "%")))))
    : [el("tr", {}, el("td", { className: "muted", textContent: "אין פוזיציות עדיין" }))]));
  const h = d.health, alive = h.running !== false;
  const age = h.last_log_et ? Math.round((Date.now() - Date.parse(h.last_log_et.replace(" ", "T") + etOffset())) / 60000) : null;
  $("health").replaceChildren(
    el("div", {}, (alive ? "🟢 המערכת רצה" : "🔴 המערכת לא רצה")),
    el("div", { className: "muted", textContent: age == null ? "" : `פעולה אחרונה ביומן: לפני ${age < 60 ? age + " דקות" : Math.round(age / 60) + " שעות"}` }),
    el("div", { className: "muted", textContent: d.engine_month ? `חלוקת המנוע האחרונה: ${d.engine_month}` : "המנוע עוד לא חילק כסף. זה קורה במחזור הראשון כשהשוק פתוח." }));
}
function etOffset() {           // the log is in US Eastern time; -05:00 in winter, -04:00 in summer
  const p = new Intl.DateTimeFormat("en-US", { timeZone: "America/New_York", timeZoneName: "shortOffset" }).formatToParts(new Date());
  const o = (p.find(x => x.type === "timeZoneName") || {}).value || "GMT-5"; const h = parseInt(o.replace("GMT", "")) || -5;
  return (h < 0 ? "-" : "+") + String(Math.abs(h)).padStart(2, "0") + ":00";
}

function renderMsgs(list, prepend) {
  const nodes = list.map(m => el("div", { className: "msg" + (m.urgent ? " urgent" : "") },
    el("time", { textContent: new Date(m.ts).toLocaleString("he-IL", { ...tz, day: "numeric", month: "numeric" }) }), m.text));
  if (prepend) $("msgs").prepend(...nodes); else $("msgs").replaceChildren(...(nodes.length ? nodes : [el("p", { className: "muted", textContent: "אין הודעות עדיין" })]));
  if (list.length) lastMsg = Math.max(lastMsg, list[0].id);
  $("unread").hidden = tab === "feed" || lastMsg <= seenMsg;
  if (tab === "feed") { seenMsg = lastMsg; localStorage.setItem("seen", seenMsg); }
}
async function refresh(first) {
  try {
    renderStatus(await api("/api/status"));
    const m = await api("/api/messages?after=" + (first ? 0 : lastMsg));
    if (first || m.length) renderMsgs(m, !first);
  } catch (e) { if (e.message !== "login") $("updated").textContent = "⚠ " + e.message; }
}

$("loginForm").onsubmit = async ev => {
  ev.preventDefault(); $("loginErr").textContent = "";
  try { await api("/api/login", { method: "POST", body: JSON.stringify({ password: $("pw").value }) }); $("pw").value = ""; show("home"); refresh(true); }
  catch (e) { $("loginErr").textContent = e.message; }
};
$("pauseBtn").onclick = async () => {
  const resume = !!$("pauseBtn").dataset.paused;
  if (!confirm(resume ? "להמשיך לקנות?" : "לעצור קניות חדשות? מכירות לפי סטופ, יעד ויום 10 ממשיכות.")) return;
  try { await api(resume ? "/api/resume" : "/api/pause", { method: "POST" }); refresh(true); } catch (e) { alert(e.message); }
};
document.querySelectorAll("nav button").forEach(b => b.onclick = () => show(b.dataset.t));

const standalone = matchMedia("(display-mode: standalone)").matches || navigator.standalone;
function pushState() {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    $("pushBtn").disabled = true;
    $("pushHint").textContent = /iPhone|iPad/.test(navigator.userAgent) && !standalone
      ? "באייפון: שיתוף ← 'הוסף למסך הבית', ואז לפתוח מהאייקון ולהפעיל התראות." : "הדפדפן הזה לא תומך בהתראות.";
    return;
  }
  if (Notification.permission === "granted") { $("pushBtn").textContent = "🔔 התראות פועלות"; }
}
$("pushBtn").onclick = async () => {
  try {
    if (await Notification.requestPermission() !== "granted") { $("pushHint").textContent = "ההתראות נחסמו. אפשר להפעיל אותן בהגדרות הטלפון."; return; }
    const reg = await navigator.serviceWorker.ready, { key } = await api("/api/push/key");
    const pad = "=".repeat((4 - key.length % 4) % 4), raw = atob((key + pad).replace(/-/g, "+").replace(/_/g, "/"));
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(raw, c => c.charCodeAt(0)) });
    const r = await api("/api/push/subscribe", { method: "POST", body: JSON.stringify(sub.toJSON()) });
    $("pushBtn").textContent = "🔔 התראות פועלות"; $("pushHint").textContent = r.delivered ? "נשלחה התראת בדיקה." : "";
  } catch (e) { $("pushHint").textContent = "לא הצלחתי להפעיל התראות: " + e.message; }
};

if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js");
pushState();
const start = location.hash === "#feed" ? "feed" : "home";
api("/api/status").then(d => { show(start); renderStatus(d); refresh(true); }).catch(e => { if (e.message !== "login") { show("home"); $("updated").textContent = "⚠ " + e.message; } });
setInterval(() => { if (!document.hidden && $("login").hidden) refresh(false); }, 30000);
document.addEventListener("visibilitychange", () => { if (!document.hidden && $("login").hidden) refresh(false); });

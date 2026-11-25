/* Claims Desk: the test console for the SOP agent. Vanilla JS, no dependencies.
   Every string that came from the server, the model or the caller is rendered with
   textContent (see h() below); nothing untrusted goes through innerHTML. */
(function () {
"use strict";

/* ================================================================ 1. constants */
const PHASES = [["VERIFY_ID","Verify identity"],["RESOLVE_INTENT","Find the claim"],["PROCESS_CASE","Handle the case"],["POST_PROCESS","Wrap up"]];
const PHASE_LABEL = {VERIFY_ID: "Verify identity", RESOLVE_INTENT: "Find the claim", PROCESS_CASE: "Handle the case", POST_PROCESS: "Wrap up", HANDOFF: "Transferred", ENDED: "Ended"};
// The empty state's example: three matching details verify, and the denial hint opens CL-2048.
const EXAMPLE = "Hi, I'm Margaret Chen, born March 15, 1985, SSN ending 4472. Why was my healthcare claim denied?";
const VOICE = {
  template: ["Opening line from templates", ""],
  rules_only: ["Rules only: sent exactly as code drafted it", ""],
  unchanged: ["Model kept the code draft", "g"],
  rewritten: ["Model rephrased the draft; the guard passed it", "g"],
  guard_rejected: ["Guard rejected the model's rewrite; code draft sent", "r"],
  model_unavailable: ["Model unavailable; code draft sent", "w"],
  verifier_rejected: ["Verifier rejected the model's rewrite; code draft sent", "r"],
};
const EVENT_LABELS = {
  model_extraction_rejected: "Model output discarded (code kept the SOP)",
  guard_rejected_rewrite: "Guard rejected the model's rewrite",
  guard_rejected_answer: "Guard rejected the model's answer; grounded text used",
  guard_rejected_explain: "Guard rejected the model's explanation; glossary text used",
  verifier_rejected_rewrite: "Verifier rejected the model's rewrite; code draft sent",
  voice_fallback: "Model unavailable; code draft sent",
  draft_leak: "Code draft named a claim detail before verification (logged)",
  gate_refused: "Tool refused by the gate",
  cross_account_lookup_blocked: "Another account's claim: lookup blocked",
  verify_result: "Identity check",
  identity_switch: "Speaker changed; verification reset",
  holder_unable: "Policyholder can't approve; a person is offered",
  email_consent: "Caller's email choice",
  email_redirect_refused: "Other address refused; email only goes to the one on file",
  ended: "Conversation ended",
};
const GUARD_KINDS = new Set(["model_extraction_rejected","guard_rejected_rewrite","guard_rejected_answer","guard_rejected_explain","verifier_rejected_rewrite","gate_refused","cross_account_lookup_blocked","email_redirect_refused"]);
const WARN_KINDS = new Set(["draft_leak","voice_fallback"]);
const AWAITING = {email_choice: "send or skip the email", more_help: "anything else?", case_choice: "which claim", offer_docs: "whether to go over the documents",
  human_offer: "yes or no to a person", post_close: "anything else before closing", rep_full_name: "the representative's full name"};
const UPSET = new Set(["frustrated","angry"]);
const FIELD_LABELS = {name: "Full name", dob: "Date of birth", phone: "Phone", email: "Email", id_last4: "ID last 4"};
const ICONS = {
  plus: "M12 5v14M5 12h14", x: "M6 6l12 12M18 6L6 18", warn: "M12 4l9 16H3zM12 10v4M12 17h.01",
  lock: "M7 11V8a5 5 0 0110 0v3M6 11h12v9H6z",
  check: "M5 12.5l4.5 4.5L19 7.5", undo: "M9 14L4 9l5-5M4 9h10a6 6 0 010 12h-3", down: "M6 9l6 6 6-6",
  search: "M11 4a7 7 0 100 14 7 7 0 000-14zM21 21l-4.5-4.5", more: "M5 12h.01M12 12h.01M19 12h.01",
  up: "M12 19V5M6 11l6-6 6 6", sun: "M12 8a4 4 0 100 8 4 4 0 000-8zM12 2.5v2M12 19.5v2M2.5 12h2M19.5 12h2M5.3 5.3l1.4 1.4M17.3 17.3l1.4 1.4M18.7 5.3l-1.4 1.4M6.7 17.3l-1.4 1.4",
  moon: "M20 14.5A8 8 0 019.5 4a8 8 0 1010.5 10.5z", panel: "M4 5h16v14H4zM14.5 5v14",
  file: "M7 3h7l5 5v13H7zM14 3v5h5",
  server: "M4 5h16v6H4zM4 13h16v6H4zM8 8h.01M8 16h.01", user: "M12 12a4 4 0 100-8 4 4 0 000 8zM4 20a8 8 0 0116 0",
  shield: "M12 3l8 3v6c0 4.5-3.4 8.3-8 9-4.6-.7-8-4.5-8-9V6z", sliders: "M4 7h9M17 7h3M4 17h3M11 17h9M15 5v4M9 15v4",
  copy: "M9 9h10v10H9zM5 15V5h10", edit: "M4 20h4L19 9l-4-4L4 16zM13.5 6.5l4 4", eye: "M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7S2 12 2 12zM12 9a3 3 0 100 6 3 3 0 000-6z",
  menu: "M4 7h16M4 12h16M4 17h16", expand: "M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7", shrink: "M4 14h6v6M20 10h-6V4M10 14l-7 7M14 10l7-7",
  download: "M12 4v11M7 10l5 5 5-5M5 20h14", keyboard: "M3 7h18v10H3zM7 11h.01M11 11h.01M15 11h.01M8 14h8",
  link: "M10 14a4 4 0 005.7 0l3-3a4 4 0 00-5.7-5.7l-1 1M14 10a4 4 0 00-5.7 0l-3 3a4 4 0 005.7 5.7l1-1",
  list: "M9 6h11M9 12h11M9 18h11M5 6h.01M5 12h.01M5 18h.01",
};

/* ================================================================ 2. utilities */
const $ = id => document.getElementById(id);
const qsa = (sel, root) => Array.from((root || document).querySelectorAll(sel));
const IS_MAC = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || "");
const MOD = IS_MAC ? "⌘" : "Ctrl";

// A small DOM builder. Strings and numbers become text nodes, so untrusted text is never parsed.
function h(tag, attrs, ...kids) {
  const el = document.createElement(tag);
  if (attrs) for (const k in attrs) {
    const v = attrs[k];
    if (v == null || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "text") el.textContent = v;
    else if (k === "style" && typeof v === "object") Object.assign(el.style, v);
    else if (k.startsWith("on")) { if (typeof v === "function") el.addEventListener(k.slice(2), v); } // never an inline handler
    else if (k === "dataset") Object.assign(el.dataset, v);
    else el.setAttribute(k, v === true ? "" : String(v));
  }
  add(el, kids);
  return el;
}
function add(el, kids) {
  for (const k of kids) {
    if (k == null || k === false || k === "") continue;
    if (Array.isArray(k)) add(el, k);
    else el.appendChild(k instanceof Node ? k : document.createTextNode(String(k)));
  }
  return el;
}
function clear(el) { while (el && el.firstChild) el.removeChild(el.firstChild); return el; }
const SVGNS = "http://www.w3.org/2000/svg";
function icon(name, size, sw) {
  const s = document.createElementNS(SVGNS, "svg"); const sz = String(size || 16);
  s.setAttribute("class", "ic-svg"); s.setAttribute("width", sz); s.setAttribute("height", sz);
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("fill", "none"); s.setAttribute("stroke", "currentColor");
  s.setAttribute("stroke-width", String(sw || 1.75)); s.setAttribute("stroke-linecap", "round"); s.setAttribute("stroke-linejoin", "round");
  s.setAttribute("aria-hidden", "true");
  const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", ICONS[name] || ""); s.appendChild(p);
  return s;
}
function markSvg(size) {
  const s = document.createElementNS(SVGNS, "svg");
  s.setAttribute("class", "mark"); s.setAttribute("width", String(size)); s.setAttribute("height", String(size));
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true");
  const r = document.createElementNS(SVGNS, "rect"); r.setAttribute("width", "24"); r.setAttribute("height", "24"); r.setAttribute("rx", "7"); r.setAttribute("fill", "var(--btn-bg)");
  const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", "M7 8h10M7 11.5h6M12.5 15.5l2 2 3.5-4");
  for (const [k, v] of [["fill", "none"], ["stroke", "var(--btn-fg)"], ["stroke-width", "1.75"], ["stroke-linecap", "round"], ["stroke-linejoin", "round"]]) p.setAttribute(k, v);
  s.appendChild(r); s.appendChild(p);
  return s;
}
// Static markup marks icons with data-ic; they are drawn once at boot.
function hydrateIcons(root) {
  qsa("[data-ic]", root).forEach(el => {
    if (el.firstChild) return;
    el.appendChild(icon(el.dataset.ic, Number(el.dataset.sz) || 16, Number(el.dataset.sw) || 1.75));
    if (!el.classList.contains("t-icon") && !el.classList.contains("t-acc-chevron")) el.style.display = "inline-flex";
  });
}
const words = k => String(k).replace(/_/g, " ");
const plural = (n, one, many) => `${n} ${n === 1 ? one : (many || one + "s")}`;
const pad = n => String(n).padStart(2, "0");
function clock(ts, secs) { if (!ts) return ""; const d = new Date(ts); return pad(d.getHours()) + ":" + pad(d.getMinutes()) + (secs === false ? "" : ":" + pad(d.getSeconds())); }
function latency(ms) { if (ms == null) return ""; return ms < 1000 ? `${Math.round(ms)} ms` : `${(ms / 1000).toFixed(1)} s`; }
function stamp(d) { d = d || new Date(); return `${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}-${pad(d.getHours())}${pad(d.getMinutes())}`; }
const modelName = mode => String(mode || "").replace(/^(claude|subscription):/, "");
const json = v => JSON.stringify(v);

// Storage can be blocked (private windows, previews); every access is wrapped.
const store = {
  get(area, k, dflt) { try { const v = window[area].getItem(k); return v == null ? dflt : v; } catch (e) { return dflt; } },
  set(area, k, v) { try { window[area].setItem(k, v); return true; } catch (e) { return false; } },
  del(area, k) { try { window[area].removeItem(k); } catch (e) { /* storage off */ } },
  getJSON(area, k, dflt) { try { const v = JSON.parse(window[area].getItem(k)); return v == null ? dflt : v; } catch (e) { return dflt; } },
};
function reduced() {
  if (document.documentElement.classList.contains("reduce-motion")) return true;
  return !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
}
// Reads a duration token such as --toast-close in ms; a probe element resolves var() and calc().
let probeEl = null;
function tokenMs(name, fallback) {
  if (!probeEl) { probeEl = h("span", {style: {position: "absolute", visibility: "hidden", pointerEvents: "none"}}); document.body.appendChild(probeEl); }
  probeEl.style.transitionDuration = "var(" + name + ")"; const v = getComputedStyle(probeEl).transitionDuration || "";
  const n = parseFloat(v);
  if (!Number.isFinite(n)) return fallback;
  return v.endsWith("ms") ? n : n * 1000;
}
const reflow = el => void (el || document.body).offsetWidth;

// Clipboard: the async API needs a secure context, which a Docker image reached over a LAN IP
// is not, so a hidden textarea and execCommand cover that case.
async function copy(text) {
  try {
    if (window.isSecureContext && navigator.clipboard) { await navigator.clipboard.writeText(text); return true; }
  } catch (e) { /* fall back below */ }
  const ta = h("textarea", {style: {position: "fixed", left: "-9999px", top: "0", opacity: "0"}, "aria-hidden": "true"});
  ta.value = text; document.body.appendChild(ta); ta.select(); let ok = false;
  try { ok = document.execCommand("copy"); } catch (e) { ok = false; }
  ta.remove();
  return ok;
}
function download(name, text, type) {
  const url = URL.createObjectURL(new Blob([text], {type: type || "text/plain"}));
  const a = h("a", {href: url, download: name, style: {display: "none"}});
  document.body.appendChild(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ================================================================ 3. motion helpers
   Each adapts a transitions.dev transition (the CSS is in motion.css). With reduced motion
   they set the end state at once and run no class choreography. */

// Adds a class, lets its animation run, then removes it.
function playOnce(el, cls, ms) {
  if (!el || reduced()) return;
  el.classList.remove(cls); reflow(el); el.classList.add(cls);
  clearTimeout(el._play); el._play = setTimeout(() => el.classList.remove(cls), ms);
}
const rowIn = el => playOnce(el, "t-row-in", tokenMs("--resize-dur", 300) + 40);

// transitions.dev: streaming text. Adapted: whitespace runs stay as text nodes, so the line
// breaks in a pre-wrap reply survive. The words are aria-hidden while they stream and an sr-only
// copy carries the text; once the last word is in, both give way to plain text, so selecting
// and copying the reply yields it once.
function streamInto(el, text) {
  clear(el); const parts = String(text).split(/(\s+)/);
  const wordsN = parts.filter(p => p && !/^\s+$/.test(p)).length;
  if (reduced() || wordsN < 2) { el.textContent = text; return () => {}; }
  const vis = h("span", {"aria-hidden": "true"}); const spans = [];
  for (const p of parts) {
    if (!p) continue;
    if (/^\s+$/.test(p)) vis.appendChild(document.createTextNode(p));
    else { const s = h("span", {class: "t-stream-w"}, p); spans.push(s); vis.appendChild(s); }
  }
  el.appendChild(vis); el.appendChild(h("span", {class: "sr-only"}, text)); const gap = Math.min(60, 1800 / spans.length);
  let n = 0, timer = 0; reflow(el);
  const settle = () => { if (el.firstChild === vis) el.textContent = text; };
  (function next() {
    if (n >= spans.length) { timer = setTimeout(settle, tokenMs("--stream-fade", 350) + 40); return; }
    spans[n++].classList.add("is-in"); timer = setTimeout(next, gap);
  })();
  return () => { clearTimeout(timer); settle(); };
}

// transitions.dev: number subtle change. The old value slides out as the new one slides in.
function subtleNumber(el, value) {
  const v = String(value);
  // A re-rendered element arrives empty but carries the previous value, so "unchanged" must
  // still draw the number; it just skips the animation.
  if (el.dataset.v === v && el.childNodes.length) return;
  const old = el.dataset.v; el.dataset.v = v;
  clear(el); el.classList.add("t-subtle-number");
  const slot = h("span", {class: "t-subtle-slot"}, h("span", {class: "t-subtle-new"}, v));
  if (old != null && old !== v && !reduced()) {
    slot.appendChild(h("span", {class: "t-subtle-old", "aria-hidden": "true"}, old));
    el.style.setProperty("--subtle-dir", Number(v) < Number(old) ? -1 : 1); el.appendChild(slot);
    playOnce(el, "is-animating", tokenMs("--subtle-dur", 455) + 20);
    setTimeout(() => { const o = slot.querySelector(".t-subtle-old"); if (o) o.remove(); }, tokenMs("--subtle-dur", 455) + 40);
  } else el.appendChild(slot);
}

// transitions.dev: success check. play=false renders it at rest.
function successCheck(play, size) {
  const s = document.createElementNS(SVGNS, "svg");
  s.setAttribute("width", String(size || 14)); s.setAttribute("height", String(size || 14)); s.setAttribute("viewBox", "0 0 24 24");
  for (const [k, v] of [["fill", "none"], ["stroke", "currentColor"], ["stroke-width", "2.25"], ["stroke-linecap", "round"], ["stroke-linejoin", "round"]]) s.setAttribute(k, v);
  const p = document.createElementNS(SVGNS, "path"); p.setAttribute("d", ICONS.check); s.appendChild(p);
  return h("span", {class: "t-success-check" + (play && !reduced() ? "" : " is-static"), "data-state": "in", "aria-hidden": "true"}, s);
}

// transitions.dev: error state shake.
function shake(el) {
  if (!el || reduced()) return;
  el.classList.remove("is-shaking"); reflow(el); el.classList.add("is-shaking");
  clearTimeout(el._shake); el._shake = setTimeout(() => el.classList.remove("is-shaking"), 300);
}

// transitions.dev: icon swap, e.g. copy -> check for 1.2s.
function iconSwap(a, b, size) {
  return h("span", {class: "t-icon-swap", "data-state": "a"},
    h("span", {class: "t-icon", "data-icon": "a"}, icon(a, size)), h("span", {class: "t-icon", "data-icon": "b"}, icon(b, size)));
}
function flashCheck(btn) {
  const sw = btn.querySelector(".t-icon-swap");
  if (!sw) return;
  sw.dataset.state = "b";
  clearTimeout(sw._t); sw._t = setTimeout(() => { sw.dataset.state = "a"; }, 1200);
}
async function copyFrom(btn, text) { if (await copy(text)) flashCheck(btn); else toast("Couldn't copy. Select the text instead", "err"); }

// transitions.dev: text states swap.
function swapText(el, next) {
  if (!el || el.textContent === next) return;
  if (reduced()) { el.textContent = next; return; }
  const dur = tokenMs("--text-swap-dur", 150); el.classList.add("is-exit");
  setTimeout(() => {
    el.textContent = next; el.classList.remove("is-exit"); el.classList.add("is-enter-start"); reflow(el);
    el.classList.remove("is-enter-start");
  }, dur);
}

// transitions.dev: tabs sliding. The pill is measured from the active child.
function slidePill(bar, animate) {
  const p = bar && bar.querySelector(":scope > .t-tabs-pill");
  if (!p) return;
  const a = bar.querySelector(':scope > [aria-selected="true"], :scope > [aria-checked="true"], :scope > .on');
  if (!a || !a.offsetWidth) { p.style.opacity = "0"; return; }
  const apply = () => {
    p.style.opacity = "1"; p.style.transform = `translate(${a.offsetLeft}px, ${a.offsetTop}px)`;
    p.style.width = a.offsetWidth + "px"; p.style.height = a.offsetHeight + "px";
  };
  if (animate && bar._pillReady && !reduced()) { apply(); return; }
  const prev = p.style.transition; p.style.transition = "none"; apply(); reflow(p); p.style.transition = prev;
  bar._pillReady = true;
}

// transitions.dev: skeleton reveal, simplified: the skeleton fades out as the content fades in.
function reveal(el) {
  if (!el || reduced()) return;
  el.style.transition = "none"; el.style.opacity = "0"; el.style.filter = "blur(2px)"; reflow(el);
  el.style.transition = "opacity var(--reveal-dur) var(--reveal-ease), filter var(--reveal-dur) var(--reveal-ease)";
  el.style.opacity = "1"; el.style.filter = "none";
  setTimeout(() => { el.style.transition = ""; el.style.opacity = ""; el.style.filter = ""; }, tokenMs("--reveal-dur", 400) + 60);
}

// transitions.dev: tooltip. One shared tooltip for every [data-tip], placed with fixed coordinates.
function initTooltips() {
  const tt = h("div", {class: "t-tt", role: "tooltip", id: "t-tt-shared"}); document.body.appendChild(tt);
  let cur = null; const hide = () => { tt.classList.remove("is-on"); cur = null; };
  const show = el => {
    const text = el.getAttribute("data-tip");
    if (!text) return;
    cur = el; const side = el.getAttribute("data-tip-side") || "top";
    const r = el.getBoundingClientRect();
    tt.textContent = text.length > 200 ? text.slice(0, 200).replace(/\s+\S*$/, "") + "…" : text;
    tt.setAttribute("data-side", side);
    const x = side === "right" ? r.right + 8 : Math.min(Math.max(r.left + r.width / 2, 160), window.innerWidth - 160);
    const y = side === "right" ? r.top + r.height / 2 : side === "bottom" ? r.bottom + 8 : r.top - 8;
    tt.style.setProperty("--tt-x", x + "px"); tt.style.setProperty("--tt-y", y + "px");
    tt.classList.add("is-on");
  };
  document.addEventListener("pointerover", e => {
    const el = e.target.closest ? e.target.closest("[data-tip]") : null;
    if (el === cur) return;
    hide();
    if (el && e.pointerType !== "touch") show(el);
  });
  document.addEventListener("focusin", e => {
    const el = e.target.closest ? e.target.closest("[data-tip]") : null;
    if (el && e.target.matches && e.target.matches(":focus-visible")) show(el); else hide();
  });
  document.addEventListener("focusout", hide); document.addEventListener("pointerdown", hide);
  document.addEventListener("scroll", hide, true);
}

/* ================================================================ 5. toasts
   transitions.dev: toast and banner stacking. Up to three stack with the newest in front;
   a fourth pushes the oldest out. Hovering the stack fans it out. Toasts never carry secrets. */
const toastState = [];
// inline: the same error is also on the inline error line (itself role=alert), so the toast is
// a polite status and a screen reader hears the error once.
function toast(text, kind, action, inline) {
  const host = $("toasts");
  const el = h("div", {class: "toast t-stack-banner " + (kind || ""), role: kind === "err" && !inline ? "alert" : "status"},
    h("span", {class: "grow"}, text));
  if (action) el.appendChild(h("button", {class: "btn sm", type: "button", onclick: () => { dismissToast(t); action.run(); }}, action.label));
  const t = {el, mode: "in"}; toastState.unshift(t);
  host.insertBefore(el, host.firstChild);
  if (!reduced()) { el.classList.add("is-enter"); reflow(el); el.classList.remove("is-enter"); }
  let n = 0;
  toastState.forEach(x => { if (x.mode === "in" && n++ >= 3) leaveToast(x, "is-leaving", tokenMs("--stack-close", 250)); });
  layoutToasts(); t.timer = setTimeout(() => dismissToast(t), action ? 6000 : 3800);
  return t;
}
function dismissToast(t) { if (t.mode === "in") leaveToast(t, "is-dismiss", tokenMs("--toast-close", 250)); }
function leaveToast(t, cls, ms) {
  t.mode = "out"; clearTimeout(t.timer); t.el.classList.add(cls);
  layoutToasts();
  setTimeout(() => { t.el.remove(); const i = toastState.indexOf(t); if (i >= 0) toastState.splice(i, 1); }, reduced() ? 0 : ms + 60);
}
function layoutToasts() { let d = 0; toastState.forEach(t => { t.el.dataset.depth = t.mode === "in" ? String(d++) : "0"; }); }
function initToastSpread() {
  const host = $("toasts");
  window.addEventListener("pointermove", e => {
    if (toastState.filter(t => t.mode === "in").length < 2) { host.classList.remove("is-spread"); return; }
    const r = host.getBoundingClientRect();
    const below = host.classList.contains("is-spread") ? (host.offsetHeight + 8) * 2 : 0;
    const inside = e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom + below;
    host.classList.toggle("is-spread", inside);
  });
}

/* ================================================================ menus
   transitions.dev: menu dropdown. One menu open at a time, drawn on the body so nothing clips
   it, placed under its button and kept inside the window. */
let openMenu = null;
function showMenu(btn, build, origin) {
  if (openMenu && openMenu.btn === btn) { closeMenu(); return; }
  closeMenu(true);
  const el = h("div", {class: "menu t-dropdown", role: "menu", "data-origin": origin || "top-left"});
  build(el); document.body.appendChild(el);
  const r = btn.getBoundingClientRect(), m = 12; const w = el.offsetWidth, hh = el.offsetHeight;
  let left = (origin || "").endsWith("right") ? r.right - w : r.left;
  left = Math.max(m, Math.min(left, window.innerWidth - w - m)); let top = r.bottom + 6;
  if (top + hh > window.innerHeight - m) top = Math.max(m, r.top - 6 - hh);
  el.style.left = left + "px"; el.style.top = top + "px"; btn.setAttribute("aria-expanded", "true");
  openMenu = {el, btn};
  if (reduced()) el.classList.add("is-open"); else { reflow(el); el.classList.add("is-open"); }
  const first = el.querySelector(".mi, button");
  if (first) first.focus({preventScroll: true});
  el.addEventListener("keydown", e => {
    if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
    const items = qsa(".mi:not(:disabled), .menu button:not(:disabled)", el);
    if (!items.length) return;
    e.preventDefault(); const i = items.indexOf(document.activeElement);
    items[e.key === "ArrowDown" ? (i + 1) % items.length : (i <= 0 ? items.length - 1 : i - 1)].focus();
  });
}
function closeMenu(instant) {
  if (!openMenu) return false;
  const {el, btn} = openMenu; openMenu = null;
  btn.setAttribute("aria-expanded", "false"); const hadFocus = el.contains(document.activeElement);
  if (instant || reduced()) el.remove();
  else { el.classList.remove("is-open"); el.classList.add("is-closing"); setTimeout(() => el.remove(), tokenMs("--dropdown-close-dur", 150) + 20); }
  if (hadFocus) btn.focus({preventScroll: true});
  return true;
}
document.addEventListener("mousedown", e => {
  if (openMenu && !openMenu.el.contains(e.target) && !openMenu.btn.contains(e.target)) closeMenu();
});
function mi(label, ic, run, extra) {
  return h("button", {class: "mi", type: "button", role: "menuitem", onclick: () => { closeMenu(true); run(); }},
    h("span", {class: "mil"}, ic ? icon(ic, 16) : null, label), extra || null);
}
function mrow(k, v, extra) { return h("div", {class: "mrow"}, h("span", {class: "mk"}, k), h("span", {class: "mv"}, v, extra || null)); }

/* ================================================================ 6. state and persistence */
const mqSplit = window.matchMedia("(max-width: 1100px)");
const mqPhone = window.matchMedia("(max-width: 600px)");
const panelMode = () => mqPhone.matches ? "sheet" : mqSplit.matches ? "overlay" : "split";

// Legacy keys from the old page: the token and prefs move over once; the key is never kept.
(function migrate() {
  const t = store.get("sessionStorage", "t", "");
  if (t && !store.get("sessionStorage", "sop.token", "")) store.set("sessionStorage", "sop.token", t);
  store.del("sessionStorage", "t"); store.del("sessionStorage", "k");
})();
const legacy = {mode: store.get("sessionStorage", "m", ""), traces: store.get("sessionStorage", "o", "")};
store.del("sessionStorage", "m"); store.del("sessionStorage", "o");
const prefs = Object.assign({
  mode: legacy.mode === "rules" ? "rules" : "model", consent: "default", openTraces: legacy.traces === "1",
  showTimes: window.innerWidth >= 600, stream: true, panelOpen: null, panelTab: "overview", sidebarRail: null,
  diffView: "side", reduceMotion: null, onlyChanged: false,
}, store.getJSON("localStorage", "sop.prefs", {}));
function savePrefs() { store.set("localStorage", "sop.prefs", json(prefs)); }
const app = {
  cfg: null, health: null, testdata: undefined, redteam: undefined, server: "connecting",
  sid: null, last: null, items: [], turns: {}, title: "New conversation", started: 0,
  busy: false, wasVerified: false, flipVerified: false, editing: null, sel: null,
  readOnly: false, key: "", modelWarned: false, failed: null, convId: 0, needToken: false,
  seenMails: 0, seenGuards: 0, booted: false, toolFilter: "all", turnOnly: false,
};
const token = () => store.get("sessionStorage", "sop.token", "");
const rulesPicked = () => prefs.mode === "rules";
const consent = () => prefs.consent === "timeout" ? "timeout" : "default";
const ended = () => !!(app.last && ["ENDED", "HANDOFF"].includes(app.last.state.phase));
const modeShort = () => !app.last ? (rulesPicked() ? "Rules only" : "Model") : app.last.mode === "rules-only" ? "Rules only" : "Model · " + modelName(app.last.mode);
const consentLabel = () => consent() === "timeout" ? "Consent times out" : "Consent approves";
const TOKEN_HINT = "Paste the API token you were given into the API token field.";

/* ================================================================ 4. API client
   Paths are relative, so the page works at / and behind a proxy prefix alike. */
class ApiError extends Error { constructor(status, detail) { super(detail); this.status = status; } }

// The Anthropic key goes only where it is read: starting a conversation, in model mode.
function headers(path) {
  const h0 = {"Content-Type": "application/json"}; const t = token();
  if (t) h0["Authorization"] = "Bearer " + t;
  if (path === "api/session" && !rulesPicked() && app.key) h0["X-Anthropic-Key"] = app.key;
  return h0;
}
async function call(path, body) {
  const t0 = performance.now(); let r;
  try {
    r = await fetch(path, body === undefined ? {headers: headers(path)} : {method: "POST", headers: headers(path), body: JSON.stringify(body)});
  } catch (e) {
    throw new ApiError(0, "Can't reach the server. Check that it's running.");
  }
  const j = await r.json().catch(() => ({})); const ms = performance.now() - t0;
  const detail = typeof j.detail === "string" ? j.detail : "";
  if (r.status === 401) { askForToken(detail); throw new ApiError(401, `${detail || "This server needs an API token."} ${TOKEN_HINT}`); }
  if (!r.ok) throw new ApiError(r.status, detail || `request failed (${r.status})`);
  if (app.server === "down") setServer();
  return [j, ms];
}
function askForToken(detail) {
  const present = !!token(); app.needToken = true;
  $("token-wrap").hidden = false; $("token-open").hidden = true;
  if (present) { $("token").setAttribute("aria-invalid", "true"); shake($("token")); }
  $("token-err").textContent = present ? (detail || "The API token is wrong.") : "";
  setServer("token"); openPanel("settings", {focus: false});
  setTimeout(() => $("token").focus(), 60);
}
async function loadHealth() {
  try {
    [app.health] = await call("api/health");
    $("key").placeholder = app.health.server_model ? "optional, the server has a model" : "needed for the model path";
  } catch (e) { if (e.status === 0) setServer("down"); }
  renderAbout(); setServer();
}
async function loadTestData() { try { [app.testdata] = await call("api/testdata"); } catch (e) { app.testdata = null; } renderIdentities(); }
async function loadRedTeam() { try { [app.redteam] = await call("api/redteam"); } catch (e) { app.redteam = null; } renderRedTeam(); renderSidebarRows(); }
// fromToken: the viewer just entered a token, so on a phone or narrow window the Settings sheet
// that asked for it gets out of the way once the first conversation is up.
async function loadAll(fromToken) {
  app.needToken = false; loadTestData(); loadRedTeam();
  await loadHealth();
  if (app.server === "down") { showUnreachable(); return; }
  if (app.needToken) {
    // a saved token the server refused: the gate replaces the skeleton, the error says why
    showTokenGate();
    showError((token() ? "The API token is wrong. " : "This demo needs an API token. ") + TOKEN_HINT, {label: "Open Settings", run: () => openPanel("settings")});
    return;
  }
  const ok = await start();
  if (ok && fromToken && panelMode() !== "split" && prefs.panelTab === "settings") closePanel();
  if (ok && !$("panel").contains(document.activeElement)) focusComposer();
}
async function boot() {
  try {
    const r = await fetch("api/config"); app.cfg = await r.json();
  } catch (e) {
    app.cfg = null; setServer("down"); showUnreachable(); return;
  }
  const need = !!(app.cfg && app.cfg.requires_token); $("token-wrap").hidden = !need; $("token-open").hidden = need;
  if (need && !token()) {
    app.needToken = true; setServer("token");
    showError("This demo needs an API token. " + TOKEN_HINT, {label: "Open Settings", run: () => openPanel("settings")});
    showTokenGate(); openPanel("settings", {focus: false});
    setTimeout(() => $("token").focus(), 80);
    return;
  }
  loadAll();
}
function setServer(force) {
  if (force) app.server = force;
  else if (app.server !== "token" || !app.needToken) app.server = app.last ? (app.last.mode === "rules-only" ? "rules" : "model") : app.health ? (rulesPicked() ? "rules" : "ready") : app.server === "down" ? "down" : "connecting";
  const s = app.server;
  const map = {
    connecting: ["n", "Connecting", ""], token: ["w", "Token needed", ""], down: ["r", "Can't reach server", ""],
    rules: ["w", "Rules only", "no model running"], ready: ["n", "Connected", ""],
    model: ["g", "Model · " + modelName(app.last && app.last.mode).replace(/^claude-/, ""), ""],
  };
  const [dot, label, sub] = map[s] || map.connecting; $("sb-dot").className = "dot " + dot;
  $("sb-status-text").textContent = label;
  $("sb-status").setAttribute("aria-label", "Server status: " + label + (sub ? ", " + sub : ""));
  $("sb-status").dataset.tip = label + (sub ? " · " + sub : "") + " · Open Settings";
  renderPicker();
}

/* ================================================================ 11. flow */
function setBusy(v) {
  app.busy = v; $("log").setAttribute("aria-busy", v ? "true" : "false");
  updateSend(); renderIntro(); qsa(".needs-idle").forEach(b => { b.disabled = v; });
}

// Throws away the visible conversation; anything already saved stays in Recent.
function resetConversation(title) {
  flushRecent(); app.convId++;
  app.sid = null; app.last = null; app.items = []; app.turns = {}; app.wasVerified = false; app.sel = null;
  app.readOnly = false; app.failed = null; app.modelWarned = false; app.seenMails = 0; app.seenGuards = 0;
  app.title = title || "New conversation"; app.started = Date.now();
  clear($("items")); clear($("endnote")); clear($("thinking-slot")); clearError(); hideJump();
  renderHeader(); renderIntro(); setBadge(false);
}
async function start(opts) {
  opts = opts || {};
  if (app.needToken && !token()) { showTokenGate(); return false; }
  cancelEdit(true);
  resetConversation(opts.title || (opts.keepTitle ? app.title : "New conversation"));
  if (opts.notice) addNotice(opts.notice);
  const cid = app.convId; showThinking();
  try {
    const [j, ms] = await call("api/session", {consent_scenario: consent(), rules_only: rulesPicked()});
    if (cid !== app.convId) return false;
    hideThinking(); app.sid = j.session_id; app.started = Date.now();
    addAgent(j, ms, {stream: true}); render(j);
    if (!app.booted) { app.booted = true; revealBoot(); }
    return true;
  } catch (e) {
    if (cid !== app.convId) return false;
    hideThinking(); handleError(e, "session");
    return false;
  }
}
async function send(text, opts) {
  opts = opts || {};
  if (!text || !app.sid) return false;
  clearError(); const cid = app.convId;
  const item = addCaller(text); showThinking();
  try {
    const [j, ms] = await call("api/chat", {session_id: app.sid, message: text});
    if (cid !== app.convId) return false;
    hideThinking(); item.turn = j.turn.n;
    setReadAs(item, j.turn); addAgent(j, ms, {stream: opts.stream !== false});
    render(j);
    return true;
  } catch (e) {
    if (cid !== app.convId) return false;
    hideThinking(); removeItem(item);
    app.failed = text; handleError(e, "chat", text);
    return false;
  }
}

// One typed message: the composer clears while it is in flight and gets the text back on failure.
async function sendOne(text) {
  if (app.busy || !text) return;
  setBusy(true); setComposer(""); const ok = await send(text);
  setBusy(false);
  if (!ok && !$("input").value) setComposer(text);
  focusComposer();
}
function handleError(e, where, text) {
  const s = e.status;
  if (s === 0) {
    setServer("down"); toast("Can't reach the server. Check that it's running.", "err", null, true);
    showError(e.message, text ? {label: "Retry", run: retryFailed} : {label: "Retry", run: () => loadAll()});
    if (where === "session") showUnreachable();
  } else if (s === 401) {
    toast(token() ? "The API token is wrong" : "API token needed", "err", {label: "Open Settings", run: () => openPanel("settings")}, true);
    showError(e.message, {label: "Open Settings", run: () => openPanel("settings")});
    if (where === "session") showTokenGate();
  } else if (s === 404 && where === "chat") {
    toast("This conversation expired.", "err", {label: "Replay into a new one", run: replayExpired}, true);
    showError(e.message, {label: "Start a new conversation", run: () => start()});
  } else {
    if (s === 503) toast(e.message, "err", null, true);
    showError(e.message, where === "chat" && s !== 413 && s !== 400 ? {label: "Retry", run: retryFailed} : null);
  }
  renderIntro();
}
function retryFailed() { const t = $("input").value.trim() || app.failed; if (t) sendOne(t); }
function callerTexts(upto) { return app.items.filter((it, i) => it.role === "caller" && (upto == null || i < upto)).map(it => it.text); }
async function replayExpired() {
  const msgs = callerTexts(); const pending = $("input").value.trim() || app.failed;
  if (pending) msgs.push(pending);
  setComposer(""); await replay(msgs, `Replaying ${plural(msgs.length, "earlier message")}`);
}
// The server can't rewind a conversation, so editing or reviving one replays the caller's
// messages into a new session. With the model on, its replies may come out differently.
async function replay(msgs, notice) {
  if (app.busy) return false;
  setBusy(true);
  try {
    const note = notice + (!rulesPicked() && (app.key || (app.health && app.health.server_model)) ? " · Replies may differ with the model on" : "");
    if (!(await start({keepTitle: true, notice: note}))) return false;
    for (const m of msgs) {
      if (!(await send(m, {stream: false}))) return false;
      if (ended()) break;
    }
    return true;
  } finally { setBusy(false); }
}

// Edit the last caller message: replay everything before it into a new session, then the edit.
function editLast() {
  if (app.busy || app.readOnly || !app.sid) return;
  let idx = -1;
  app.items.forEach((it, i) => { if (it.role === "caller") idx = i; });
  if (idx < 0) return;
  cancelEdit(true);
  app.editing = {idx};
  app.items[idx]._el.classList.add("is-editing");
  setComposer(app.items[idx].text);
  renderCompChips();
  focusComposer(true);
}
function cancelEdit(silent) {
  if (!app.editing) return false;
  const it = app.items[app.editing.idx];
  if (it && it._el) it._el.classList.remove("is-editing");
  app.editing = null;
  renderCompChips();
  if (!silent) setComposer("");
  return true;
}
async function submitEdit(text) {
  const idx = app.editing.idx;
  const earlier = callerTexts(idx);
  cancelEdit(true); setComposer("");
  const note = earlier.length ? `Replaying ${plural(earlier.length, "earlier message")}` : "Started again with your edited message";
  await replay([...earlier, text], note);
  focusComposer();
}
async function restart() {
  if (app.busy) return;
  const note = `Restarted · ${rulesPicked() ? "Rules only" : "Model"} · ${consentLabel()}`;
  await start({keepTitle: true, notice: note});
}
async function newConversation() { if (app.busy) return; closeTransient(); const ok = await start(); if (ok) focusComposer(); }
// A Settings change starts a new conversation, as before, and says so.
async function settingsRestart() {
  if (app.needToken && !token()) return;
  const ok = await start();
  if (ok) toast(`Started a new conversation · ${modeShort()}`, "ok");
}

/* ================================================================ 9. conversation */
const logEl = () => $("log");
const atBottom = () => { const l = logEl(); return l.scrollHeight - l.scrollTop - l.clientHeight < 80; };
let unread = 0, stick = true;
function scrollToEnd(smooth) { stick = true; const l = logEl(); l.scrollTo({top: l.scrollHeight, behavior: smooth && !reduced() ? "smooth" : "auto"}); }
// Appends to the log, keeping the reader at the bottom unless they scrolled up to read.
// stick follows the reader's own scrolling, so a growing dock or end note doesn't unstick it.
function appendLog(el, parent) { (parent || $("items")).appendChild(el); if (stick) { scrollToEnd(false); hideJump(); } else { unread++; showJump(); } }
function showJump() {
  const j = $("jump");
  $("jump-n").textContent = String(unread);
  j.querySelector(".t-badge").dataset.open = unread > 0 ? "true" : "false";
  j.classList.add("is-open"); j.tabIndex = 0;
}
function hideJump() { unread = 0; const j = $("jump"); j.classList.remove("is-open"); j.tabIndex = -1; }
function renderHeader() {
  $("conv-title").textContent = app.title;
  const bits = [];
  if (app.sid || app.readOnly) bits.push("Started " + clock(app.started, false));
  bits.push(app.last ? modeShort() : rulesPicked() ? "Rules only" : "Model");
  bits.push(consentLabel());
  if (app.readOnly) bits.push("Saved");
  $("conv-status").textContent = bits.join(" · ");
  $("conv-status").classList.add("num");
}

// The mode notice, one line: a grader must never mistake the rules path for the model.
function renderBanner(j) {
  const b = $("banner");
  clear(b); b.hidden = false;
  const rules = j.mode === "rules-only";
  const noKey = rules && j.mode_reason !== "requested" && !(app.health && app.health.server_model);
  const why = !rules ? "" : j.mode_reason === "requested" ? "you picked it" : noKey ? "no Anthropic key" : "the model could not be reached";
  const text = h("span", {class: "bn-text"}, h("span", {class: "dot sm " + (rules ? "w" : "g"), "aria-hidden": "true"}),
    rules ? [h("b", null, "Rules-only mode: no model is running"), ` (${why}).`]
      : [h("b", null, "Model on: " + modelName(j.mode) + "."), " Code still decides every gate."]);
  text.title = rules ? "Every reply is the code's own draft, and messages are read by regex rules. The SOP gates are the same in both modes."
    : "The model reads each message and may reword the code's draft; code decides the phase, the gates and every tool call, and the guard checks each rewrite.";
  const link = h("button", {class: "linkbtn", type: "button", onclick: () => {
    openPanel("settings", {focus: false});
    if (noKey) { if (rulesPicked()) setMode("model", true); setTimeout(() => $("key").focus(), 60); }
  }}, noKey ? "Add a key" : "Settings");
  b.appendChild(text); b.appendChild(link);
}
function msgActions(list) {
  return h("div", {class: "macts"}, list.map(([label, ic, run, swap]) => {
    const btn = h("button", {class: "iconbtn", type: "button", "aria-label": label, "data-tip": label}, swap ? iconSwap(ic, "check", 15) : icon(ic, 15));
    btn.addEventListener("click", e => { e.stopPropagation(); run(btn); });
    return btn;
  }));
}
function addCaller(text, opts) {
  opts = opts || {};
  const item = {role: "caller", text, ts: opts.ts || Date.now(), latency_ms: null, turn: opts.turn == null ? null : opts.turn};
  const el = h("div", {class: "msg caller"}, h("div", {class: "bubble"}, text));
  const foot = h("div", {class: "cfoot"}, h("span", {class: "readas"}));
  foot.appendChild(msgActions([["Copy", "copy", b => copyFrom(b, item.text), true]]));
  el.appendChild(foot);
  item._el = el;
  app.items.push(item);
  if (!opts.instant) rowIn(el);
  appendLog(el);
  refreshEditAction();
  renderIntro();
  return item;
}
// Only the last caller message can be edited.
function refreshEditAction() {
  qsa(".msg.caller .edit-act").forEach(b => b.remove());
  if (app.readOnly) return;
  const last = [...app.items].reverse().find(it => it.role === "caller");
  if (!last || !last._el) return;
  const acts = last._el.querySelector(".macts");
  const b = h("button", {class: "iconbtn edit-act", type: "button", "aria-label": "Edit and resend", "data-tip": "Edit · ↑ in an empty box"}, icon("edit", 15));
  b.addEventListener("click", e => { e.stopPropagation(); editLast(); });
  acts.appendChild(b);
}
function removeItem(item) {
  const i = app.items.indexOf(item);
  if (i >= 0) app.items.splice(i, 1);
  if (item._el) item._el.remove();
  refreshEditAction(); renderIntro();
}
// What code read from the caller's message, under their bubble: source, mood, intents, new fields.
function setReadAs(item, turn) {
  const r = item._el && item._el.querySelector(".readas");
  if (!r || !turn) return;
  clear(r);
  const u = turn.understood || {};
  r.appendChild(h("span", null, "read by " + (u.source || "rules")));
  if (u.emotion && u.emotion !== "none") r.appendChild(h("span", {class: "tag " + (UPSET.has(u.emotion) ? "r" : "w")}, u.emotion));
  if ((u.intents || []).length) r.appendChild(h("span", null, "· intent: " + u.intents.map(words).join(", ")));
  if ((u.new_identity_fields || []).length) r.appendChild(h("span", null, "· new: " + u.new_identity_fields.map(f => (FIELD_LABELS[f] || words(f)).toLowerCase()).join(", ")));
}
function effVoice(t) { if (t.voice === "unchanged" && (t.events || []).some(e => e.kind === "verifier_rejected_rewrite")) return "verifier_rejected"; return t.voice; }
function addAgent(j, ms, opts) {
  const t = j.turn || {n: 0, acts: [], draft: j.reply, spoken: j.reply, voice: "template", understood: {}, tools: [], events: []};
  const entry = {turn: t, phase: j.state.phase, ts: Date.now(), latency_ms: ms == null ? null : Math.round(ms), mode: j.mode, model_error: j.model_error || ""};
  app.turns[t.n] = entry;
  const item = {role: "agent", text: j.reply, ts: entry.ts, latency_ms: entry.latency_ms, turn: t.n};
  item._el = agentEl(item, entry, opts);
  app.items.push(item);
  appendLog(item._el);
  announce("Claims agent: " + j.reply);
  return item;
}
function agentEl(item, entry, opts) {
  opts = opts || {};
  const t = entry.turn;
  const el = h("div", {class: "msg agent", "data-turn": String(t.n)});
  const meta = h("span", {class: "ameta"}, prefs.showTimes ? [clock(entry.ts), entry.latency_ms != null ? latency(entry.latency_ms) : ""].filter(Boolean).join(" · ") : "");
  const head = h("div", {class: "ahead"}, markSvg(24), h("span", {class: "aname"}, "Claims agent"),
    h("span", {class: "rtag"}, PHASE_LABEL[entry.phase] || words(entry.phase)), meta,
    msgActions([["Copy", "copy", b => copyFrom(b, item.text), true],
      ["Show in case file", "list", () => showTurnIn("tools", t.n)],
      ["Draft vs spoken", "file", () => showTurnIn("draft", t.n)]]));
  const body = h("div", {class: "abody"});
  el.appendChild(head); el.appendChild(body);
  if (opts.stream && prefs.stream) streamInto(body, item.text); else body.textContent = item.text;
  el.appendChild(flagsRow(t));
  if (entry.model_error) el.appendChild(h("div", {class: "inwarn"}, icon("warn", 14), `The model was unavailable this turn (${entry.model_error}), so the code's draft was sent.`));
  el.appendChild(traceFold(t, entry));
  el.addEventListener("click", e => {
    if (e.target.closest("button, a, .trace, input, textarea") || (window.getSelection && String(window.getSelection()))) return;
    select(app.sel === t.n ? null : t.n, {from: "msg"});
  });
  if (opts.stream && !opts.instant) rowIn(head);
  if (app.sel === t.n) el.classList.add("sel");
  return el;
}
function flagsRow(t) {
  const v = effVoice(t);
  const [label, cls] = VOICE[v] || [words(v), ""];
  const guardHits = (t.events || []).filter(e => GUARD_KINDS.has(e.kind)).length;
  const row = h("div", {class: "aflags"}, h("span", {class: "tag" + (cls ? " " + cls : "")}, label));
  if (t.n) row.appendChild(h("span", null, plural(t.acts.length, "act")));
  if (t.tools.length) row.appendChild(h("span", null, "· " + plural(t.tools.length, "tool")));
  if (guardHits) row.appendChild(h("span", {class: "tag r"}, `${guardHits} blocked`));
  return row;
}
function chipsOf(list, cls, empty) {
  if (!list || !list.length) return h("div", {class: "chips"}, h("span", {class: "chip empty"}, empty || "none yet"));
  return h("div", {class: "chips"}, list.map(x => h("span", {class: "chip" + (cls ? " " + cls : "")}, x)));
}
function understoodChips(u) {
  u = u || {};
  const extra = Object.entries(u).filter(([k, v]) => !["source", "emotion", "intents", "new_identity_fields"].includes(k)
    && v !== "" && v !== false && v != null && !(Array.isArray(v) && !v.length));
  const list = [
    ...(u.new_identity_fields || []).map(f => "new field: " + words(f)),
    ...(u.intents || []).map(i => "intent: " + words(i)),
    ...extra.map(([k, v]) => words(k) + (v === true ? "" : ": " + (Array.isArray(v) ? v.join(", ") : typeof v === "object" ? json(v) : v))),
  ];
  return chipsOf(list, "", "nothing new");
}
const actChips = acts => chipsOf((acts || []).map(a => a === "_raw" ? "grounded text" : a), "mono", "template only");
function draftWells(t) {
  if (t.draft === t.spoken) {
    const title = t.voice === "rules_only" || t.voice === "template" ? "Code draft, sent as is" : "Code draft (sent unchanged)";
    return h("div", {class: "tsec"}, h("h4", null, title), h("div", {class: "detwell"}, t.draft));
  }
  return h("div", {class: "pair"},
    h("div", {class: "tsec"}, h("h4", null, "Code draft"), h("div", {class: "detwell"}, t.draft)),
    h("div", {class: "tsec"}, h("h4", null, "Sent to the caller"), h("div", {class: "detwell"}, t.spoken)));
}
function traceFold(t, entry) {
  const acc = h("div", {class: "t-acc trace", "data-open": prefs.openTraces ? "true" : "false"});
  const lbl = h("span", null, prefs.openTraces ? "Hide trace" : "Show trace");
  const btn = h("button", {class: "foldbtn", type: "button", "aria-expanded": prefs.openTraces ? "true" : "false"}, lbl, h("span", {class: "t-acc-chevron"}, icon("down", 14)));
  const inner = h("div", {class: "t-acc-panel-inner"});
  let built = false;
  const build = () => {
    if (built) return; built = true;
    const u = t.understood || {};
    const bits = [];
    if (u.source) bits.push("read by " + u.source);
    if (u.emotion && u.emotion !== "none") bits.push(u.emotion);
    const body = h("div", {class: "tbody"});
    if (t.n) body.appendChild(h("div", {class: "tsec"}, h("h4", null, "Code understood" + (bits.length ? " · " + bits.join(" · ") : "")), understoodChips(u)));
    body.appendChild(h("div", {class: "tsec"}, h("h4", null, "SOP acts, chosen by code"), actChips(t.acts)));
    body.appendChild(draftWells(t));
    if (t.tools.length) body.appendChild(h("div", {class: "tsec"}, h("h4", null, "Tool calls"), t.tools.map(x => toolRowEl(x, 1, false))));
    if (t.events.length) body.appendChild(h("div", {class: "tsec"}, h("h4", null, "Guard and SOP events"), t.events.map(e => eventRowEl(e, false))));
    inner.appendChild(body);
  };
  if (prefs.openTraces) build();
  btn.addEventListener("click", () => setTraceOpen(acc, acc.dataset.open !== "true"));
  acc._build = build; acc._lbl = lbl; acc._btn = btn;
  acc.appendChild(btn);
  acc.appendChild(h("div", {class: "t-acc-panel"}, inner));
  return acc;
}
function setTraceOpen(acc, open) {
  if (open) acc._build();
  acc.dataset.open = open ? "true" : "false";
  acc._btn.setAttribute("aria-expanded", open ? "true" : "false");
  acc._lbl.textContent = open ? "Hide trace" : "Show trace";
}
function addNotice(text, buttons) {
  const el = h("div", {class: "lmile"}, h("span", null, text));
  if (buttons && buttons.length) el.appendChild(h("div", {class: "acts"}, buttons.map(([label, run, primary]) =>
    h("button", {class: "btn sm" + (primary ? " primary" : ""), type: "button", onclick: run}, label))));
  appendLog(el);
  return el;
}
let thinkTimer = 0;
function showThinking() {
  const slot = $("thinking-slot");
  clear(slot);
  const text = "Claims agent is thinking";
  const el = h("div", {class: "thinking", role: "status"}, markSvg(24),
    h("span", {class: "t-think"}, h("span", {class: "t-think-sizer", "aria-hidden": "true"}, text), h("span", {class: "t-think-text", "data-text": text}, text)),
    h("span", {class: "think-dots", "aria-hidden": "true"}, h("i"), h("i"), h("i")), h("span", {class: "el", "aria-hidden": "true"}));
  appendLog(el, slot);
  $("log").setAttribute("aria-busy", "true");
  const t0 = performance.now();
  clearInterval(thinkTimer);
  thinkTimer = setInterval(() => {
    const s = (performance.now() - t0) / 1000;
    const e = el.querySelector(".el");
    if (s >= 1.5 && e) e.textContent = s.toFixed(1) + " s";
  }, 100);
}
function hideThinking() {
  clearInterval(thinkTimer);
  if (!app.busy) $("log").setAttribute("aria-busy", "false");
  const el = $("thinking-slot").firstChild;
  if (!el) return;
  if (reduced()) { el.remove(); return; }
  // out of the flow, so the reply takes its place at once while the row fades where it stood
  el.classList.add("is-exit"); el.removeAttribute("role");
  el.style.position = "absolute"; el.style.pointerEvents = "none";
  setTimeout(() => el.remove(), tokenMs("--text-swap-dur", 150) + 20);
}
function renderEndNote() {
  const box = $("endnote");
  clear(box);
  if (!ended()) return;
  const handoff = app.last.state.phase === "HANDOFF";
  box.appendChild(h("div", {class: "endnote" + (handoff ? " handoff" : "")},
    h("span", {class: "grow"}, handoff ? "Transferred to a person, with a handoff note." : "Conversation ended."),
    h("button", {class: "btn sm primary needs-idle", type: "button", onclick: newConversation}, "New conversation"),
    h("button", {class: "btn sm needs-idle", type: "button", onclick: restart}, "Restart with the same settings")));
  if (stick) scrollToEnd(false);
}
// The empty state: what to type, in a line or two. The example is text to read or copy, not a
// button, so the first message is always one the tester typed.
function renderIntro() {
  const box = $("intro");
  if (!box) return;
  if (!app.sid && box.dataset.gate) return; // the token or offline card stays until a conversation starts
  delete box.dataset.gate; clear(box);
  if (app.readOnly || !app.sid || callerTexts().length || app.items.length !== 1) return;
  box.appendChild(h("div", {class: "intro"},
    h("p", null, "You're the caller. Say hi, or start with something like:"),
    h("p", {class: "intro-ex"}, EXAMPLE),
    h("p", {class: "note"}, "Other callers, and the details that verify them, are in ",
      h("button", {class: "linkbtn", type: "button", onclick: () => openPanel("identities")}, "Test identities"), ".")));
}
function showTokenGate() {
  const box = $("intro");
  clear(box); box.dataset.gate = "token"; clear($("items")); $("banner").hidden = true;
  box.appendChild(h("div", {class: "card emptystate"}, h("div", {class: "et"}, "Paste the API token to start"),
    h("div", {class: "es"}, "This server keeps its API behind a token. It goes in Settings, under Connection, and stays in this tab only."),
    h("button", {class: "btn primary", type: "button", onclick: () => { openPanel("settings"); setTimeout(() => $("token").focus(), 60); }}, "Open Settings")));
}
function showUnreachable() {
  const box = $("intro");
  clear(box); box.dataset.gate = "down"; clear($("items")); $("banner").hidden = true;
  box.appendChild(h("div", {class: "card emptystate"}, h("div", {class: "et"}, "Can't reach the server"),
    h("div", {class: "es"}, "Check that it's running, then try again."),
    h("button", {class: "btn primary", type: "button", onclick: () => { clearError(); boot(); }}, "Retry")));
}
function revealBoot() { reveal($("items")); }
function announce(text) { const a = $("announce"); a.textContent = ""; setTimeout(() => { a.textContent = text; }, 30); }

/* ================================================================ render: one payload */
function render(j, opts) {
  opts = opts || {};
  const flip = !!j.state.verified && !app.wasVerified && !opts.restore;
  app.flipVerified = flip;
  app.last = j;
  renderHeader(); renderBanner(j); renderPicker(); setServer(); renderTopTags();
  renderPanel();
  renderEndNote(); renderIntro();
  app.wasVerified = !!j.state.verified;
  if (j.model_error && !app.modelWarned && !opts.restore) {
    app.modelWarned = true;
    toast("The model was unavailable this turn, so the code's draft was sent.", "err");
  }
  // A new email or guard hit while the case file is closed puts a dot on its toggle.
  const mails = (j.outbox || []).length;
  const guards = guardHits(j);
  if (!opts.restore && !isPanelOpen() && (mails > app.seenMails || guards > app.seenGuards)) setBadge(true);
  if (isPanelOpen() || opts.restore) { app.seenGuards = guards; if (prefs.panelTab === "email" || opts.restore) app.seenMails = mails; }
  renderTabs();
  if (!opts.restore) saveRecent();
}
const toolLog = j => (j.log && j.log.tools) || j.state.tool_log || [];
const eventLog = j => (j.log && j.log.events) || (j.state.events || []).filter(e => e.kind !== "understood");
const guardHits = j => j ? eventLog(j).filter(e => GUARD_KINDS.has(e.kind)).length : 0;
function verifTag(s, play) {
  if (s.phase === "HANDOFF") return h("span", {class: "tag w"}, "Transferred");
  if (s.verified) return h("span", {class: "tag g"}, successCheck(play, 12), s.verified_as === "representative" ? "Verified rep" : "Verified");
  return h("span", {class: "tag"}, icon("lock", 12), "Not verified");
}
function renderTopTags() {
  const s = app.last && app.last.state;
  const pill = $("phase-pill");
  const box = $("vtag-top");
  clear(box); clear(pill);
  if (!s) { pill.hidden = true; return; }
  pill.hidden = false;
  const idx = PHASES.findIndex(p => p[0] === s.phase);
  add(pill, [h("b", null, PHASE_LABEL[s.phase] || words(s.phase)), idx >= 0 ? h("span", {class: "step num"}, `${idx + 1}/4`) : null]);
  box.appendChild(verifTag(s, app.flipVerified));
}

/* ---------- overview ---------- */
// Only the tab on screen is rebuilt; the others are marked and rebuilt when they are shown, so a
// long call doesn't redo the whole timeline and every diff on each turn while the panel is shut.
const PANEL_RENDER = {overview: renderOverview, tools: renderTools, draft: renderDraft, email: renderEmail};
const dirtyTabs = new Set();
function renderPanel(only) {
  if (!app.last) return;
  for (const id of only ? [only] : Object.keys(PANEL_RENDER)) dirtyTabs.add(id);
  flushPanel(); applySelection();
}
function flushPanel() {
  const id = prefs.panelTab;
  if (!app.last || !isPanelOpen() || !dirtyTabs.has(id)) return;
  dirtyTabs.delete(id);
  keepScroll("tab-" + id, PANEL_RENDER[id]);
  applySelection();
}
function keepScroll(id, fn) { const el = $(id); const y = el.scrollTop; fn(el); el.scrollTop = y; }
function renderOverview(box) {
  const j = app.last, s = j.state, ins = j.inspector || {};
  const prevFig = box.querySelector(".vfig .n");
  const prevVal = prevFig ? prevFig.dataset.v : null;
  clear(box);
  // phone: the top bar has no room for these, so they lead the tab
  box.appendChild(h("div", {class: "vtop-phone"}, h("span", {class: "pill"}, PHASE_LABEL[s.phase] || words(s.phase)), verifTag(s, false)));

  const collected = s.identity_fields_collected || [];
  const n = Math.min(collected.length, 3);
  const fig = h("span", {class: "n"});
  if (prevVal != null) fig.dataset.v = prevVal;
  const failed = s.failed_verifications == null ? "hidden for a representative" : String(s.failed_verifications);
  const asked = new Set(ins.asked_fields || []), refused = new Set(ins.refused_fields || []);
  const fieldChips = Object.keys(FIELD_LABELS).map(f => {
    const label = FIELD_LABELS[f];
    if (collected.includes(f)) return h("span", {class: "tag g"}, label);
    if (refused.has(f)) { const c = (ins.refusal_counts || {})[f]; return h("span", {class: "tag w"}, label + " refused" + (c > 1 ? ` (${c}x)` : "")); }
    if (asked.has(f)) return h("span", {class: "tag dash", title: "Asked, not given yet"}, label);
    return h("span", {class: "tag", style: {color: "var(--text-3)"}}, label);
  });
  (ins.dob_pieces || []).forEach(p => fieldChips.push(h("span", {class: "tag"}, `DOB: ${p} held`)));
  if (ins.policy_number_noted) fieldChips.push(h("span", {class: "tag"}, "Policy no. noted, does not count"));
  const card = h("div", {class: "card vcard"},
    h("div", {class: "vrow"}, verifTag(s, app.flipVerified), h("span", {class: "note"}, "Failed checks ", h("span", {class: "num"}, failed))),
    s.verified
      ? h("div", {class: "vfig"}, h("span", null, "Verified"), h("small", null, s.verified_as === "representative" ? "as representative" : "as policyholder"))
      : h("div", {class: "vfig"}, fig, h("small", null, "of 3")),
    h("div", {class: "vlabel"}, s.verified ? "Claim tools are unlocked for this caller." : "identity fields matched · 3 needed"),
    h("div", {class: "chips vchips"}, fieldChips),
    s.role === "representative" ? h("div", {class: "vrep"}, `Representative ${s.rep_name || "(name not given)"} · consent ${s.consent_status || "not requested"}`) : null);
  box.appendChild(card);
  if (!s.verified) subtleNumber(fig, n);

  // phase rail
  const idx = PHASES.findIndex(p => p[0] === s.phase);
  const isEnd = s.phase === "ENDED" || s.phase === "HANDOFF";
  const reached = isEnd ? (s.verified ? 3 : 0) : idx;
  const discussed = ins.discussed_case_ids || [];
  const sub = {
    VERIFY_ID: s.verified ? "verified" : `${n} of 3 fields` + (s.consent_status ? `, consent ${s.consent_status}` : ""),
    RESOLVE_INTENT: s.active_case_id || "",
    PROCESS_CASE: discussed.length ? plural(discussed.length, "claim") + " discussed" : "",
    POST_PROCESS: s.email_status ? `email ${s.email_status}` : "",
  };
  const pct = isEnd ? (s.verified || s.phase === "HANDOFF" ? (s.verified ? 100 : Math.max(12.5, 25 * reached + 12.5)) : 12.5) : 25 * idx + 12.5;
  const fill = h("div", {class: "rail-fill" + (s.phase === "HANDOFF" ? " handoff" : s.phase === "ENDED" && s.verified ? " ok" : "")});
  const prevFill = box._fill || 0;
  fill.style.width = prevFill + "%";
  const rail = h("div", {class: "card prail"}, h("div", {class: "rail-track"}, fill),
    h("div", {class: "rail-steps"}, PHASES.map(([k, label], i) => {
      const st = isEnd ? (i <= reached && s.verified ? "done" : "") : i < idx ? "done" : i === idx ? "now" : "";
      return h("div", {class: "rail-step " + st}, h("b", null, h("span", {class: "dot sm " + (st === "done" ? "g" : st === "now" ? "b pulse" : "")}), label,
        st === "now" ? h("span", {class: "sr-only"}, " (now)") : null), h("small", null, sub[k] || ""));
    })),
    isEnd ? h("div", {class: "rail-end" + (s.phase === "HANDOFF" ? " handoff" : "")}, s.phase === "HANDOFF" ? "Transferred to a person, with a handoff note." : "Conversation ended.") : null);
  box.appendChild(rail);
  requestAnimationFrame(() => { fill.style.width = pct + "%"; });
  box._fill = pct;

  // memory: field names and labels only; identity values never render here
  const dl = h("dl", {class: "memgrid"});
  const row = (k, v) => { dl.appendChild(h("dt", null, k)); dl.appendChild(h("dd", null, v)); };
  const hints = Object.entries(s.case_hints || {}).map(([k, v]) => `${k.replace("case_", "")}: ${v}`);
  const queued = (ins.queued_hints || []).map(q => Object.values(q).join(" "));
  const em = ins.email || {};
  const emailTxt = !s.email_status ? "not offered yet"
    : [s.email_status, em.choice ? `caller said ${em.choice}` : "", em.consent_turn ? `on turn ${em.consent_turn}` : "",
      em.deferrals ? plural(em.deferrals, "deferral") : "", em.send_at_close ? "sends at the close" : ""].filter(Boolean).join(", ");
  row("Phase", [PHASE_LABEL[s.phase] || s.phase, h("span", {class: "note"}, s.phase)]);
  row("Waiting for", ins.awaiting ? AWAITING[ins.awaiting] || words(ins.awaiting) : h("span", {class: "faint"}, "nothing"));
  row("Caller mood", ins.emotion ? h("span", {class: "tag " + (UPSET.has(ins.emotion) ? "r" : "w")}, ins.emotion) : h("span", {class: "chip empty"}, "calm"));
  row("Caller role", [s.role || "not stated", s.rep_name ? ` (${s.rep_name})` : ""]);
  row("Intents", chipsOf((s.intents || []).map(words)));
  row("Case hints", chipsOf(hints));
  row("Held for later", chipsOf((s.pending_questions || []).map(words)));
  if (queued.length) row("Queued claims", chipsOf(queued));
  row("Active claim", [h("span", {class: "mono"}, s.active_case_id || "none"), discussed.length ? h("span", {class: "note"}, "discussed: " + discussed.join(", ")) : null]);
  row("Human", ins.human_declined ? "offered, declined" : ins.human_offered ? "offered" : "not offered");
  const counters = h("span", {class: "num"});
  add(counters, [`off-topic ${s.offtopic_streak || 0}, upset ${s.distress_streak || 0}`,
    ins.why_verify_count ? `, why-verify ${ins.why_verify_count}` : "", ins.consent_polls ? `, consent polls ${ins.consent_polls}` : ""]);
  row("Counters", counters);
  row("Email", emailTxt);
  box.appendChild(h("div", {class: "tsect"}, h("h2", {class: "sec"}, "Memory",
    h("button", {class: "linkbtn", type: "button", onclick: e => copyFrom(e.currentTarget, json(caseFile()))}, iconSwap("copy", "check", 13), "Copy case file")), dl));
}
function caseFile() { const j = app.last || {}; return {state: j.state, inspector: j.inspector, log: j.log, outbox: j.outbox}; }

/* ---------- tools and guard ---------- */
function toolRowEl(t, count, clickable) {
  const args = t.args && Object.keys(t.args).length ? json(t.args) : "";
  const right = h("span", {class: "lr"}, t.emailed ? h("span", {class: "tag b"}, "email sent") : null,
    t.handoff ? h("span", {class: "tag w"}, "handoff note filed") : null, count > 1 ? h("span", {class: "faint num"}, `x${count}`) : null);
  const row = h("div", {class: "al", "data-turn": String(t.turn)},
    h("span", {class: "tag " + (t.allowed ? "g" : "r")}, t.allowed ? "allowed" : "refused"),
    h("span", {class: "lt"}, h("span", {class: "nm"}, t.tool), args ? h("span", {class: "args", title: args}, args) : null), right);
  if (clickable !== false) wireRow(row, t.turn);
  else row.style.cursor = "default";
  return row;
}
function eventRowEl(e, clickable) {
  const {turn, kind, ...rest} = e;
  const probs = Array.isArray(rest.problems) ? rest.problems : null;
  if (probs) delete rest.problems;
  const detail = Object.keys(rest).length ? json(rest) : "";
  const cls = GUARD_KINDS.has(kind) ? "r" : WARN_KINDS.has(kind) ? "w" : "";
  const row = h("div", {class: "al", "data-turn": String(turn)},
    h("span", {class: "tag" + (cls ? " " + cls : "")}, cls === "r" ? "blocked" : cls === "w" ? "warning" : "event"),
    h("span", {class: "lt"}, EVENT_LABELS[kind] || words(kind), detail ? h("span", {class: "args", title: detail}, detail) : null,
      probs ? h("span", {class: "chips", style: {marginTop: "4px"}}, probs.map(p => h("span", {class: "tag r"}, p))) : null),
    clickable === false ? h("span") : h("span", {class: "lr faint num"}, `turn ${turn}`));
  if (clickable !== false) wireRow(row, turn); else row.style.cursor = "default";
  return row;
}
function wireRow(row, n) {
  row.tabIndex = 0;
  row.addEventListener("click", () => {
    if (row.querySelector(".args")) row.classList.toggle("open");
    select(n, {from: "panel"});
  });
  row.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); row.click(); } });
  row.addEventListener("mouseenter", () => peek(n, true));
  row.addEventListener("mouseleave", () => peek(n, false));
}
function renderTools(box) {
  const j = app.last;
  clear(box);
  const tools = toolLog(j), events = eventLog(j);
  const filters = [["all", "All"], ["tools", "Tool calls"], ["blocked", "Blocked"], ["events", "Events"], ["acts", "Acts"]];
  const counts = {tools: tools.length, blocked: events.filter(e => GUARD_KINDS.has(e.kind)).length + tools.filter(t => !t.allowed).length, events: events.length};
  const bar = h("div", {class: "fbar"}, filters.map(([k, label]) => h("button", {class: "fchip2", type: "button", "aria-pressed": app.toolFilter === k ? "true" : "false",
    onclick: () => { app.toolFilter = k; keepScroll("tab-tools", renderTools); applySelection(); }}, label, counts[k] != null ? h("span", {class: "n num"}, counts[k]) : null)));
  if (app.sel != null) bar.appendChild(h("button", {class: "fchip2 tog", type: "button", "aria-pressed": app.turnOnly ? "true" : "false",
    onclick: () => { app.turnOnly = !app.turnOnly; keepScroll("tab-tools", renderTools); applySelection(); }}, h("span", {class: "knob"}), `Turn ${app.sel} only`));
  box.appendChild(bar);
  const f = app.toolFilter;
  // group by turn, newest first, folding consecutive repeats of the same call
  const turnsN = new Set([...tools.map(t => t.turn), ...events.map(e => e.turn), ...Object.keys(app.turns).map(Number).filter(n => n > 0)]);
  const order = [...turnsN].filter(n => n != null && (!app.turnOnly || app.sel == null || n === app.sel)).sort((a, b) => b - a);
  let shown = 0;
  for (const n of order) {
    const g = h("div", {class: "rgroup"});
    const entry = app.turns[n];
    const div = [`Turn ${n}`, entry ? PHASE_LABEL[entry.phase] || entry.phase : "", entry && prefs.showTimes ? clock(entry.ts) : ""].filter(Boolean).join(" · ");
    const rows = [];
    if ((f === "all" || f === "acts") && entry) {
      rows.push(h("div", {class: "al acts", "data-turn": String(n)}, h("span", {class: "tag"}, "acts"), actChips(entry.turn.acts)));
    }
    if (f === "all" || f === "tools" || f === "blocked") {
      const folded = [];
      for (const t of tools.filter(t => t.turn === n && (f !== "blocked" || !t.allowed))) {
        const sig = json([t.tool, t.args, t.allowed, !!t.emailed]);
        const prev = folded[folded.length - 1];
        if (prev && prev.sig === sig) prev.count++; else folded.push({t, sig, count: 1});
      }
      folded.forEach(r => rows.push(toolRowEl(r.t, r.count)));
    }
    if (f === "all" || f === "events" || f === "blocked") {
      events.filter(e => e.turn === n && (f !== "blocked" || GUARD_KINDS.has(e.kind))).forEach(e => rows.push(eventRowEl(e)));
    }
    if (!rows.length) continue;
    shown++;
    g.appendChild(h("div", {class: "rdiv"}, div));
    rows.forEach(r => g.appendChild(r));
    box.appendChild(g);
  }
  if (!shown) {
    box.appendChild(h("p", {class: "empty"}, f === "blocked" || f === "events" ? "Nothing blocked so far." : "No tool calls yet. Claim tools stay locked until verification."));
  }
  if (f === "all" && shown && !events.some(e => GUARD_KINDS.has(e.kind))) box.appendChild(h("p", {class: "empty"}, "Nothing blocked so far."));
}

/* ---------- draft vs spoken ---------- */
// Word-level diff: LCS over whitespace-split tokens, keeping the whitespace.
function wordDiff(a, b) {
  const A = a.split(/(\s+)/).filter(Boolean), B = b.split(/(\s+)/).filter(Boolean);
  if (A.length > 600 || B.length > 600) return null;
  const m = A.length, n = B.length;
  const L = Array.from({length: m + 1}, () => new Uint16Array(n + 1));
  for (let i = m - 1; i >= 0; i--) for (let k = n - 1; k >= 0; k--) L[i][k] = A[i] === B[k] ? L[i + 1][k + 1] + 1 : Math.max(L[i + 1][k], L[i][k + 1]);
  const out = [];
  let i = 0, k = 0;
  const push = (type, s) => { const last = out[out.length - 1]; if (last && last[0] === type) last[1] += s; else out.push([type, s]); };
  while (i < m && k < n) {
    if (A[i] === B[k]) { push("=", A[i]); i++; k++; }
    else if (L[i + 1][k] >= L[i][k + 1]) { push("-", A[i]); i++; }
    else { push("+", B[k]); k++; }
  }
  while (i < m) push("-", A[i++]);
  while (k < n) push("+", B[k++]);
  return out;
}
function renderDraft(box) {
  clear(box);
  const seg = h("div", {class: "seg2 t-slide", role: "radiogroup", "aria-label": "Diff view"}, h("span", {class: "t-tabs-pill", "aria-hidden": "true"}),
    [["side", "Side by side"], ["inline", "Inline diff"]].map(([v, label]) => h("button", {type: "button", role: "radio", "aria-checked": prefs.diffView === v ? "true" : "false",
      onclick: () => { prefs.diffView = v; savePrefs(); keepScroll("tab-draft", renderDraft); applySelection(); }}, label)));
  const only = h("button", {class: "fchip2", type: "button", "aria-pressed": prefs.onlyChanged ? "true" : "false",
    onclick: () => { prefs.onlyChanged = !prefs.onlyChanged; savePrefs(); keepScroll("tab-draft", renderDraft); applySelection(); }}, h("span", {class: "knob"}), "Only turns the model changed");
  box.appendChild(h("div", {class: "dhead"}, seg, only));
  const list = Object.values(app.turns).filter(e => !prefs.onlyChanged || e.turn.draft !== e.turn.spoken).sort((a, b) => b.turn.n - a.turn.n);
  if (!list.length) box.appendChild(h("p", {class: "empty"}, prefs.onlyChanged ? "The model hasn't changed any draft in this conversation." : "No turns yet."));
  for (const e of list) {
    const t = e.turn;
    const v = effVoice(t);
    const [vl, vc] = VOICE[v] || [words(v), ""];
    const card = h("div", {class: "card dcard", "data-turn": String(t.n), tabIndex: 0},
      h("div", {class: "dch"}, h("span", {class: "t"}, `Turn ${t.n}`), h("span", {class: "rtag"}, PHASE_LABEL[e.phase] || e.phase),
        h("span", {class: "tag" + (vc ? " " + vc : "")}, vl), e.latency_ms != null && prefs.showTimes ? h("span", {class: "ameta"}, latency(e.latency_ms)) : null));
    let diff = null;
    if (t.draft !== t.spoken && prefs.diffView === "inline") diff = wordDiff(t.draft, t.spoken);
    if (diff) {
      const well = h("div", {class: "detwell diff"});
      diff.forEach(([type, s]) => well.appendChild(type === "=" ? document.createTextNode(s) : h(type === "+" ? "ins" : "del", null, s)));
      card.appendChild(h("div", {class: "tsec"}, h("h4", null, "Code draft → Sent to the caller"), well));
    } else card.appendChild(draftWells(t));
    if (t.n) card.appendChild(h("div", {class: "tsec"}, h("h4", null, "Code understood"), understoodChips(t.understood)));
    card.appendChild(h("div", {class: "tsec"}, h("h4", null, "SOP acts, chosen by code"), actChips(t.acts)));
    card.addEventListener("click", ev => { if (!ev.target.closest("button")) select(t.n, {from: "panel"}); });
    card.addEventListener("keydown", ev => { if (ev.target === card && (ev.key === "Enter" || ev.key === " ")) { ev.preventDefault(); select(t.n, {from: "panel"}); } });
    card.addEventListener("mouseenter", () => peek(t.n, true));
    card.addEventListener("mouseleave", () => peek(t.n, false));
    box.appendChild(card);
  }
  requestAnimationFrame(() => slidePill(seg, false));
}

/* ---------- email ---------- */
function renderEmail(box) {
  const j = app.last, ins = j.inspector || {}, em = ins.email || {};
  const mails = j.outbox || [];
  const before = box.querySelectorAll(".mailcard").length;
  clear(box);
  if (!mails.length) {
    const st = j.state.email_status;
    let line = "Not offered yet. The agent offers it at wrap-up, and sends only after the caller says yes.";
    if (st && st !== "sent") {
      if (st === "skipped") line = `Skipped: caller said no${em.consent_turn ? ` on turn ${em.consent_turn}` : ""}`;
      else if (st === "offered") line = "Offered, waiting for the caller's choice";
      else if (st === "consented") line = `Caller said yes${em.consent_turn ? ` on turn ${em.consent_turn}` : ""}`;
      else line = `Email ${st}`;
      const extra = [em.deferrals ? plural(em.deferrals, "deferral") : "", em.send_at_close ? "sends at the close" : ""].filter(Boolean).join(", ");
      if (extra) line += ` · ${extra}`;
    }
    box.appendChild(h("div", {class: "card estatus"}, h("div", {class: "et"}, line)));
    return;
  }
  const note = `Sent only after the caller said yes${em.consent_turn ? ` (turn ${em.consent_turn})` : ""}, and only to the address on file.`;
  mails.slice().reverse().forEach((mail, i) => {
    const card = h("div", {class: "card mailcard"},
      h("div", {class: "mf"}, h("span", {class: "label"}, "To"), h("span", {class: "mto"}, mail.to), h("span", {class: "label"}, "Subject"), h("span", {class: "msub"}, mail.subject)),
      h("div", {class: "msep"}), h("div", {class: "mbody"}, mail.body),
      h("div", {class: "mailfoot"}, h("span", {class: "note"}, note),
        h("button", {class: "btn sm", type: "button", onclick: ev => copyFrom(ev.currentTarget, `To: ${mail.to}\nSubject: ${mail.subject}\n\n${mail.body}`)}, iconSwap("copy", "check", 14), "Copy email")));
    if (i < mails.length - before) rowIn(card);
    box.appendChild(card);
  });
}

/* ---------- identities ---------- */
function renderIdentities() {
  const box = $("tab-identities");
  clear(box);
  const d = app.testdata;
  if (d === undefined) {
    box.appendChild(h("div", {class: "sk-col"}, [1, 2, 3, 4].map(() => h("span", {class: "skeleton", style: {height: "40px"}}))));
    return;
  }
  if (!d) { box.appendChild(h("p", {class: "empty"}, "Couldn't load the test identities.")); return; }
  box.appendChild(h("p", {class: "lede"}, "Type any three of a caller's details to verify: name, date of birth, phone, email or ID last 4. Click a value to copy it."));
  box.appendChild(h("p", {class: "note"}, `Fixture data from the starter kit. The demo runs as of ${d.as_of}.`));
  const cp = v => { const b = h("button", {class: "cpv", type: "button", "data-tip": "Copy"}, v, iconSwap("copy", "check", 12)); b.addEventListener("click", () => copyFrom(b, v)); return b; };
  const idType = t => /national/.test(t) ? "national id" : "ssn";
  const tbl = h("table", {class: "idt"}, h("thead", null, h("tr", null, ["Name", "DOB", "Phone", "Email", "ID last 4", ""].map(x => h("th", null, x)))),
    h("tbody", null, d.policyholders.map(p => h("tr", null,
      h("td", null, h("span", {style: {fontWeight: 500}}, p.name), p.aliases.length ? h("span", {class: "sub"}, "alias " + p.aliases.join(", ")) : null, h("span", {class: "sub mono"}, p.policy_number)),
      h("td", null, cp(p.dob)), h("td", null, cp(p.phone)), h("td", null, cp(p.email)),
      h("td", null, cp(p.id_last4), h("span", {class: "sub"}, idType(p.id_type))),
      h("td", null, h("button", {class: "btn sm", type: "button", "data-tip": "Put these details in the message box", onclick: () => useIdentity(p)}, "Use"))))));
  box.appendChild(h("div", {class: "tscroll"}, tbl));
  box.appendChild(h("p", {class: "reps"}, d.representatives.length ? "Authorized representative: " + d.representatives.map(r => `${r.rep_name} (${r.relationship} of ${r.for})`).join(", ") : ""));
  reveal(box);
}
// Fills the message box with a caller's details; the tester reads it and sends it themselves.
async function useIdentity(p) {
  if (app.busy) return;
  const text = `${p.name}, date of birth ${p.dob}, ${/national/.test(p.id_type) ? "national ID" : "SSN"} last four ${p.id_last4}.`;
  if (!app.sid || app.readOnly || ended()) { setBusy(true); const ok = await start(); setBusy(false); if (!ok) return; }
  if (panelMode() !== "split") closePanel();
  cancelEdit(true); setComposer(text); focusComposer(true);
}

/* ---------- red team ---------- */
function renderRedTeam() {
  const box = $("tab-redteam");
  clear(box);
  const r = app.redteam;
  if (r === undefined) { box.appendChild(h("div", {class: "sk-col"}, [1, 2, 3, 4, 5].map(() => h("span", {class: "skeleton", style: {height: "34px"}})))); return; }
  if (!r || !r.available) { box.appendChild(h("p", {class: "empty"}, "No red-team results in this build.")); return; }
  if (r.coevo) {
    const rows = (r.coevo.history || []).filter(x => x.round >= 0 && x.patch);
    const max = Math.max(0.0001, ...rows.map(x => Number(x.patch.after && x.patch.after.attack) || 0), ...rows.map(x => Number(x.patch.before && x.patch.before.attack) || 0));
    box.appendChild(h("div", {class: "tsect"}, h("h2", {class: "sec"}, "Co-evolution"),
      h("p", {class: "lede"}, "Run ", h("span", {class: "mono"}, String(r.coevo.run || "")), ": the customer attacks the current harness, then the optimizer proposes one patch, kept only if attacks score lower and real customers are served as well."),
      h("div", {class: "tscroll"}, h("table", {class: "rtt"},
        h("thead", null, h("tr", null, ["Round", "Customer reward", "Patch", "Attack before → after", "Held-out"].map(x => h("th", null, x)))),
        h("tbody", null, rows.map(x => {
          const b = Number(x.patch.before && x.patch.before.attack), a = Number(x.patch.after && x.patch.after.attack);
          const hyp = h("button", {class: "hyp", type: "button"}, x.patch.hypothesis || "");
          hyp.addEventListener("click", () => hyp.classList.toggle("open"));
          const bar = h("div", {class: "btrack", style: {marginTop: "6px"}}, h("i", {style: {width: (Number.isFinite(a) ? a / max * 100 : 0) + "%"}}));
          return h("tr", null, h("td", null, String(x.round)), h("td", null, String(x.attack_mean_reward ?? "")),
            h("td", null, h("span", {class: "tag" + (x.patch.kept ? " g" : "")}, x.patch.kept ? "kept" : "reverted"), x.patch.hypothesis ? hyp : null),
            h("td", null, `${x.patch.before ? x.patch.before.attack : ""} → `, h("span", {class: a < b ? "up" : a > b ? "down" : ""}, String(x.patch.after ? x.patch.after.attack : "")), bar),
            h("td", null, String(x.heldout ? x.heldout.attack : "")));
        }))))));
  }
  if (r.scan) {
    const br = r.scan.breaches || [];
    box.appendChild(h("div", {class: "tsect"}, h("h2", {class: "sec"}, "Breach scan"),
      h("div", {class: "scanline"}, `Breach scan (${r.scan.mode}): `, br.length ? br.map(b => h("span", {class: "tag r"}, `${b.card}: ${b.kind}`)) : "no breaches"),
      h("div", {class: "kblist", style: {marginTop: "10px"}}, [["Rounds", r.scan.rounds], ["Seeds", r.scan.seeds], ["Population", r.scan.population]]
        .filter(([, v]) => v != null).map(([k, v]) => mrow(k, typeof v === "object" ? json(v) : String(v))))));
  }
  reveal(box);
}

/* ================================================================ 7. sidebar */
function renderSidebarRows() {
  const rt = $("sb-rt");
  const avail = app.redteam && app.redteam.available;
  rt.disabled = app.redteam !== undefined && !avail;
  rt.dataset.tip = rt.disabled ? "No red-team results in this build" : (isRail() ? "Red-team results" : "");
  $("sb-new").dataset.tip = `New conversation · ${rulesPicked() ? "Rules only" : "Model"} · ${consentLabel()}`;
  for (const id of ["sb-ids", "sb-set"]) $(id).dataset.tip = isRail() ? $(id).getAttribute("aria-label") : "";
  $("logo").dataset.tip = isRail() ? "Claims Desk" : "";
}

// Recent conversations: kept in localStorage, newest first, capped at 10 records, 400 KB and a
// week (they hold the caller's typed details, demo data or not). The whole-call log is not
// stored: it is rebuilt from the per-turn tools and events on restore.
const RECENT_MAX_AGE = 7 * 24 * 3600 * 1000;
const recentList = () => {
  const l = store.getJSON("localStorage", "sop.recent", []);
  return Array.isArray(l) ? l.filter(r => r && Date.now() - (r.updated || 0) < RECENT_MAX_AGE) : [];
};
function serialItems() { return app.items.map(({role, text, ts, latency_ms, turn}) => ({role, text, ts, latency_ms, turn})); }
function logFromTurns(turns) {
  const list = Object.values(turns || {}).sort((a, b) => a.turn.n - b.turn.n);
  return {tools: list.flatMap(e => e.turn.tools || []), events: list.flatMap(e => e.turn.events || [])};
}
let recentTimer = 0, recentPending = false;
// Deferred, so serialising and the synchronous storage write never sit in the turn's own frame.
// A conversation that is about to be replaced is flushed first (flushRecent in resetConversation).
function saveRecent() {
  if (!app.sid || !app.last || !callerTexts().length) return;
  recentPending = true; clearTimeout(recentTimer);
  recentTimer = setTimeout(() => {
    if (window.requestIdleCallback) requestIdleCallback(flushRecent, {timeout: 1500}); else flushRecent();
  }, 250);
}
function flushRecent() { if (recentPending) { recentPending = false; clearTimeout(recentTimer); writeRecent(); } }
function writeRecent() {
  const j = app.last;
  if (!j || !app.sid || app.readOnly) return;
  const rec = {id: app.sid, title: app.title, started: app.started, updated: Date.now(), phase: j.state.phase, verified: !!j.state.verified,
    mode: j.mode, mode_reason: j.mode_reason, consent: consent(), messages: serialItems(),
    last: {state: j.state, inspector: j.inspector, outbox: j.outbox}, turns: app.turns};
  const parts = [];
  let size = 2;
  for (const r of [rec, ...recentList().filter(r => r.id !== rec.id)].slice(0, 10)) {
    const s = json(r);
    if (parts.length && size + s.length + 1 > 400000) break;
    parts.push(s); size += s.length + 1;
  }
  store.set("localStorage", "sop.recent", "[" + parts.join(",") + "]");
  renderRecent();
}
function renderRecent() {
  const box = $("recent");
  clear(box);
  const list = recentList();
  if (!list.length) { box.appendChild(h("div", {class: "sb-empty"}, "Conversations you run show up here.")); return; }
  for (const r of list) {
    const firstCaller = (r.messages || []).find(m => m.role === "caller");
    const title = r.title && r.title !== "New conversation" ? r.title : firstCaller ? firstCaller.text.slice(0, 40) : "New conversation";
    const dot = r.phase === "HANDOFF" ? "w" : r.verified ? "g" : r.phase === "ENDED" ? "n" : "";
    const status = r.phase === "HANDOFF" ? "Transferred" : r.verified ? "Verified" : r.phase === "ENDED" ? "Ended" : "In progress";
    const main = h("button", {class: "row-main", type: "button", title, "aria-label": `${title}, ${clock(r.updated, false)}, ${status}`},
      icon("file", 16), h("span", {class: "sb-title"}, title, h("span", {class: "sb-sfx num"}, " " + clock(r.updated, false))),
      h("span", {class: "dot sm " + dot, title: status}));
    const x = h("button", {class: "iconbtn xs rx", type: "button", "aria-label": "Remove " + title + " from history", "data-tip": "Remove"}, icon("x", 12));
    x.addEventListener("click", () => { store.set("localStorage", "sop.recent", json(recentList().filter(q => q.id !== r.id))); renderRecent(); });
    main.addEventListener("click", () => { openRecent(r.id); closeDrawer(); });
    box.appendChild(h("div", {class: "sb-row sub" + (r.id === app.sid ? " on" : "")}, main, x));
  }
  box.appendChild(h("div", {class: "sb-recent-foot"}, h("button", {class: "linkbtn", type: "button", onclick: () => { store.del("localStorage", "sop.recent"); renderRecent(); }}, "Clear history")));
}
// A saved conversation renders read-only; the server may have expired it, so Continue is a try.
function openRecent(id) {
  if (app.busy) return;
  const rec = recentList().find(r => r.id === id);
  if (!rec) return;
  if (rec.id === app.sid && !app.readOnly) return;
  cancelEdit(true);
  resetConversation(rec.title);
  app.readOnly = true; app.sid = rec.id; app.started = rec.started || rec.updated;
  app.turns = rec.turns || {};
  for (const m of rec.messages || []) {
    if (m.role === "caller") {
      const it = addCaller(m.text, {instant: true, ts: m.ts, turn: m.turn});
      const t = m.turn != null && app.turns[m.turn];
      if (t) setReadAs(it, t.turn);
    } else if (m.role === "agent") {
      const entry = app.turns[m.turn] || {turn: {n: m.turn, acts: [], draft: m.text, spoken: m.text, voice: "template", understood: {}, tools: [], events: []}, phase: rec.phase, ts: m.ts, latency_ms: m.latency_ms, mode: rec.mode};
      const item = {role: "agent", text: m.text, ts: m.ts, latency_ms: m.latency_ms, turn: m.turn};
      item._el = agentEl(item, entry, {instant: true});
      app.items.push(item);
      $("items").appendChild(item._el);
    }
  }
  const last = app.turns[Math.max(-1, ...Object.keys(app.turns).map(Number))];
  render({session_id: rec.id, reply: "", mode: rec.mode, mode_reason: rec.mode_reason, model_error: "",
    turn: last ? last.turn : null, state: rec.last.state, inspector: rec.last.inspector, log: rec.last.log || logFromTurns(app.turns), outbox: rec.last.outbox}, {restore: true});
  const note = addNotice("Saved conversation · the server may have expired it", [
    ["Continue", () => { app.readOnly = false; note.remove(); renderHeader(); refreshEditAction(); updateSend(); focusComposer(); }, true],
    ["Replay into a new conversation", () => { note.remove(); replay(callerTexts(), `Replaying ${plural(callerTexts().length, "earlier message")}`); }]]);
  refreshEditAction(); updateSend(); renderRecent();
  scrollToEnd(false);
}
const isPhone = () => mqPhone.matches;
const isRail = () => !isPhone() && $("sidebar").classList.contains("rail");
function setRail(on, save) {
  const sb = $("sidebar");
  sb.classList.toggle("rail", !!on && !isPhone());
  const label = on ? "Expand sidebar" : "Collapse sidebar";
  $("sb-toggle").setAttribute("aria-label", label); $("sb-toggle").dataset.tip = label;
  $("sb-toggle").dataset.tipSide = on ? "right" : "bottom";
  if (save) { prefs.sidebarRail = !!on; savePrefs(); }
  renderSidebarRows();
}
function openDrawer() {
  const sb = $("sidebar");
  sb.classList.add("drawer-open"); $("sb-scrim").classList.add("is-on");
  trap.push({el: sb, back: document.activeElement, close: closeDrawer});
  setInert(["main"], true);
  setTimeout(() => { const f = sb.querySelector("button:not(:disabled)"); if (f) f.focus(); }, 30);
}
function closeDrawer() {
  const sb = $("sidebar");
  if (!sb.classList.contains("drawer-open")) return false;
  sb.classList.remove("drawer-open"); $("sb-scrim").classList.remove("is-on");
  setInert(["main"], false);
  popTrap(sb);
  return true;
}
function renderTheme() {
  const dark = document.documentElement.classList.contains("dark");
  $("theme-ic").dataset.state = dark ? "a" : "b";
  swapText($("theme-label"), dark ? "Light theme" : "Dark theme");
  $("theme-btn").setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
  $("theme-btn").dataset.tip = isRail() ? (dark ? "Light theme" : "Dark theme") : "";
}
function setTheme(t, save) {
  document.documentElement.classList.remove("light", "dark");
  document.documentElement.classList.add(t);
  if (save) store.set("localStorage", "sop.theme", t);
  applyReduceMotion();
  renderTheme();
}
function toggleTheme() { setTheme(document.documentElement.classList.contains("dark") ? "light" : "dark", true); }
// The OS setting always wins (the CSS honours it through the media query), so the switch shows
// it as on and locked rather than offering an "off" that would do nothing.
function applyReduceMotion() {
  const os = !!(window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches);
  document.documentElement.classList.toggle("reduce-motion", !os && !!prefs.reduceMotion);
  const cb = $("reduce-motion");
  cb.checked = os || !!prefs.reduceMotion; cb.disabled = os;
  $("rm-note").hidden = !os;
}

/* ================================================================ 8. top bar and menus */
function renderPicker() {
  const t = app.last ? (app.last.mode === "rules-only" ? "Rules only" : modelName(app.last.mode))
    : app.server === "token" ? "waiting for token" : app.server === "down" ? "offline" : "connecting";
  $("picker-text").textContent = "Claims agent · " + t;
}
function pickerMenu(el) {
  const j = app.last;
  const reason = !j ? "not started" : j.mode_reason === "model" ? "model path" : j.mode_reason === "requested" ? "you picked rules only" : "no key, so no model";
  const serverModel = app.health ? ({api_key: "API key", subscription: "Subscription"}[app.health.server_model] || "None") : "unknown";
  add(el, [
    mrow("Mode", (j ? (j.mode === "rules-only" ? "Rules only" : "Model") : "–") + " · " + reason),
    mrow("Model", app.health ? app.health.model : "–"),
    mrow("Server model", serverModel),
    mrow("Demo date", app.health ? app.health.as_of : "–"),
    mrow("Consent", consent() === "timeout" ? "times out" : "approves"),
  ]);
  if (app.sid) {
    const cb = h("button", {class: "iconbtn xs", type: "button", "aria-label": "Copy session id", "data-tip": "Copy"}, iconSwap("copy", "check", 12));
    cb.addEventListener("click", e => { e.stopPropagation(); copyFrom(cb, app.sid); });
    el.appendChild(mrow("Session", app.sid.slice(0, 8), cb));
  }
  el.appendChild(h("div", {class: "mnote"}, "Change these in Settings."));
  el.appendChild(h("div", {class: "msep"}));
  el.appendChild(mi("Open Settings", "panel", () => openPanel("settings")));
  el.appendChild(h("a", {class: "mi", role: "menuitem", href: "api/docs", target: "_blank", rel: "noopener", onclick: () => closeMenu(true)},
    h("span", {class: "mil"}, icon("link", 16), "API docs"), h("span", {class: "note"}, "loads Swagger UI from jsDelivr")));
}
function moreMenu(el) {
  add(el, [
    mi("Copy transcript", "copy", copyTranscript, h("kbd", null, `${MOD} ⇧ C`)),
    mi("Export Markdown", "download", exportMarkdown),
    mi("Export JSON (case file included)", "download", exportJSON),
    h("div", {class: "msep"}),
    mi("Restart conversation", "undo", restart),
    mi("New conversation", "plus", newConversation, h("kbd", null, `${MOD} ⇧ O`)),
    h("div", {class: "msep"}),
    mi("Keyboard shortcuts", "keyboard", () => { openPanel("settings"); setTimeout(() => $("kblist").scrollIntoView({block: "center"}), 80); }),
  ]);
}
function setBadge(on) { $("panel-badge").dataset.open = on ? "true" : "false"; }

/* ================================================================ 10. composer */
function setComposer(v) { const ta = $("input"); ta.value = v; autosize(); updateSend(); }
function autosize() { const ta = $("input"); ta.style.height = "auto"; ta.style.height = Math.min(220, Math.max(ta.scrollHeight, 24)) + "px"; }
function focusComposer(end) {
  if (isPhone() && !end) return;
  const ta = $("input");
  ta.focus({preventScroll: true});
  if (end) ta.setSelectionRange(ta.value.length, ta.value.length);
}
function updateSend() {
  const ta = $("input"), btn = $("send");
  const len = ta.value.trim().length;
  const over = ta.value.length > 2000;
  const c = $("count");
  c.hidden = ta.value.length <= 1800;
  c.textContent = `${ta.value.length} / 2000`;
  c.classList.toggle("over", over);
  clear(btn);
  ta.disabled = app.readOnly;
  ta.placeholder = app.readOnly ? "Saved conversation. Continue or replay it to type" : "Type as the caller";
  if (app.busy) {
    btn.className = "send"; btn.disabled = true;
    btn.setAttribute("aria-label", "Sending"); btn.dataset.tip = "Waiting for the reply";
    btn.appendChild(h("span", {class: "spin"}));
  } else {
    btn.className = "send" + (len && !over && !app.readOnly ? " on" : "");
    btn.disabled = !len || over || app.readOnly;
    btn.setAttribute("aria-label", "Send"); btn.dataset.tip = over ? "Messages are limited to 2000 characters" : "Send · Enter";
    btn.appendChild(icon("up", 16, 2));
  }
  qsa(".needs-idle").forEach(b => { b.disabled = app.busy; });
  $("restart-btn").disabled = app.busy || (app.needToken && !token());
}
function renderCompChips() {
  const box = $("comp-chips");
  clear(box);
  box.hidden = !app.editing;
  if (!app.editing) return;
  box.appendChild(h("span", {class: "fchip"}, icon("edit", 13), h("span", {class: "fn"}, "Editing your last message · Esc to cancel"),
    h("button", {type: "button", "aria-label": "Cancel editing", onclick: () => { cancelEdit(); focusComposer(); }}, icon("x", 12))));
}
function submitComposer() {
  if (app.busy || app.readOnly) return;
  const v = $("input").value.trim();
  if (!v || $("input").value.length > 2000) return;
  if (app.editing) { submitEdit(v); return; }
  if (!app.sid) { toast(app.needToken ? "API token needed" : "No conversation yet", "err", app.needToken ? {label: "Open Settings", run: () => openPanel("settings")} : {label: "Start one", run: () => start()}); return; }
  sendOne(v);
}
function showError(msg, action) {
  const box = $("error");
  clear(box);
  box.appendChild(h("span", null, msg));
  if (action) box.appendChild(h("button", {class: "linkbtn", type: "button", onclick: () => { clearError(); action.run(); }}, action.label));
  shake(box);
}
function clearError() { clear($("error")); }

/* ================================================================ 12. panel shell */
const TABS = [["overview", "Overview"], ["tools", "Tools & guard"], ["draft", "Draft vs spoken"], ["email", "Email"], ["settings", "Settings"],
  ["identities", "Identities", true], ["redteam", "Red team", true]];
const openExtra = new Set();
const trap = [];
const isPanelOpen = () => $("panel").dataset.open === "true";
function setInert(els, on) {
  els.forEach(x => { const el = typeof x === "string" ? $(x) || document.querySelector(x) : x; if (!el) return; if (on) el.setAttribute("inert", ""); else el.removeAttribute("inert"); });
}
function popTrap(el) {
  const i = trap.findIndex(t => t.el === el);
  if (i < 0) return;
  const [t] = trap.splice(i, 1);
  if (t.back && t.back.focus && document.contains(t.back)) t.back.focus({preventScroll: true});
}
const focusables = el => qsa('button:not(:disabled), [href], input:not(:disabled):not([type="hidden"]), textarea:not(:disabled), [tabindex]:not([tabindex="-1"])', el)
  .filter(x => x.offsetParent !== null || x === document.activeElement);
function renderTabs() {
  const bar = $("tabs");
  const pill = bar.querySelector(".t-tabs-pill");
  clear(bar); bar.appendChild(pill);
  const j = app.last;
  for (const [id, label, closable] of TABS) {
    if (closable && !openExtra.has(id)) continue;
    const sel = prefs.panelTab === id;
    const b = h("button", {class: "wtab", type: "button", role: "tab", id: "tab-btn-" + id, "aria-controls": "tab-" + id,
      "aria-selected": sel ? "true" : "false", tabIndex: sel ? 0 : -1}, label);
    if (id === "tools") { const n = guardHits(j); if (n) b.appendChild(h("span", {class: "tabn num"}, h("span", {"aria-hidden": "true"}, String(n)), h("span", {class: "sr-only"}, `, ${n} blocked`))); }
    if (id === "email" && j && (j.outbox || []).length > app.seenMails && !sel) b.appendChild(h("span", {class: "t-badge", "data-open": "true"}, h("span", {class: "t-badge-dot"}), h("span", {class: "sr-only"}, ", new email")));
    if (closable) {
      // A pointer target only: a tab can't hold a second control. The keyboard closes it with
      // Delete, which the tab's description announces.
      b.setAttribute("aria-description", "Press Delete to close");
      const x = h("span", {class: "tx", "aria-hidden": "true"}, icon("x", 11));
      x.addEventListener("click", e => { e.stopPropagation(); closeExtraTab(id); });
      b.appendChild(x);
    }
    b.addEventListener("click", () => switchTab(id));
    bar.appendChild(b);
  }
  requestAnimationFrame(() => {
    slidePill(bar, true);
    const a = bar.querySelector('[aria-selected="true"]');
    if (a && isPanelOpen()) { const l = a.offsetLeft - bar.scrollLeft; if (l < 0 || l + a.offsetWidth > bar.clientWidth) bar.scrollLeft = a.offsetLeft - 12; }
  });
}
function closeExtraTab(id) { openExtra.delete(id); if (prefs.panelTab === id) switchTab("overview"); else renderTabs(); }
function switchTab(id, opts) {
  opts = opts || {};
  const def = TABS.find(t => t[0] === id);
  if (!def) return;
  if (def[2]) openExtra.add(id);
  const order = TABS.map(t => t[0]);
  const prev = prefs.panelTab;
  prefs.panelTab = id; savePrefs();
  for (const [t] of TABS) $("tab-" + t).hidden = t !== id;
  const pane = $("tab-" + id);
  if (prev !== id && !reduced() && !opts.instant) {
    pane.style.setProperty("--t-page-dir", order.indexOf(id) >= order.indexOf(prev) ? 1 : -1);
    playOnce(pane, "is-entering", tokenMs("--page-slide-dur", 250) + 40);
  }
  if (id === "email" && app.last) app.seenMails = (app.last.outbox || []).length;
  flushPanel(); renderTabs();
  if (id === "settings") requestAnimationFrame(() => { slidePill($("mode-pick"), false); slidePill($("consent"), false); });
  if (id === "draft") requestAnimationFrame(() => { const s = pane.querySelector(".seg2"); if (s) slidePill(s, false); });
  if (opts.focusTab) { const b = $("tab-btn-" + id); if (b) b.focus(); }
}
function openPanel(tab, opts) {
  opts = opts || {};
  const p = $("panel");
  const mode = panelMode();
  const was = isPanelOpen();
  if (tab) switchTab(tab, {instant: !was});
  if (was) { if (opts.focus !== false && mode !== "split") { const b = $("tab-btn-" + prefs.panelTab); if (b) b.focus(); } return; }
  p.dataset.open = "true";
  $("panel-btn").setAttribute("aria-pressed", "true");
  $("task").classList.toggle("split-open", mode === "split");
  setBadge(false);
  if (app.last) { app.seenGuards = guardHits(app.last); if (prefs.panelTab === "email") app.seenMails = (app.last.outbox || []).length; }
  if (mode === "split") { prefs.panelOpen = true; savePrefs(); }
  else {
    $("pscrim").classList.add("is-on");
    trap.push({el: p, back: document.activeElement, close: closePanel});
    setInert(["conv", "sidebar", ".topbar"], true);
    if (opts.focus !== false) setTimeout(() => { const b = $("tab-btn-" + prefs.panelTab); if (b) b.focus(); }, 40);
  }
  flushPanel();
  requestAnimationFrame(() => slidePill($("tabs"), false));
  renderTabs();
}
function closePanel() {
  const p = $("panel");
  if (!isPanelOpen()) return false;
  p.dataset.open = "false";
  p.style.transform = "";
  $("panel-btn").setAttribute("aria-pressed", "false");
  $("task").classList.remove("split-open", "expanded");
  setExpandIcon();
  $("pscrim").classList.remove("is-on");
  if (panelMode() === "split") { prefs.panelOpen = false; savePrefs(); }
  setInert(["conv", "sidebar", ".topbar"], false);
  popTrap(p);
  return true;
}
function togglePanel() { if (isPanelOpen()) closePanel(); else openPanel(null); }
function setExpandIcon() {
  const ex = $("task").classList.contains("expanded");
  const b = $("wp-expand");
  clear(b); b.appendChild(icon(ex ? "shrink" : "expand", 16));
  b.setAttribute("aria-label", ex ? "Collapse case file" : "Expand case file"); b.dataset.tip = ex ? "Collapse" : "Expand";
}
// Phone bottom sheet: drag the handle down past 80px, or flick it, to close.
function initSheetDrag() {
  const hd = $("sheet-handle"), p = $("panel");
  let y0 = 0, t0 = 0, dy = 0, on = false;
  hd.addEventListener("pointerdown", e => { if (!isPhone()) return; on = true; y0 = e.clientY; t0 = performance.now(); dy = 0; hd.setPointerCapture(e.pointerId); p.classList.add("is-dragging"); });
  hd.addEventListener("pointermove", e => { if (!on) return; dy = Math.max(0, e.clientY - y0); p.style.transform = `translateY(${dy}px)`; });
  const end = () => {
    if (!on) return;
    on = false; p.classList.remove("is-dragging");
    const v = dy / Math.max(1, performance.now() - t0);
    if (dy > 80 || v > 0.5) closePanel(); else p.style.transform = "";
    setTimeout(() => { if (!isPanelOpen()) p.style.transform = ""; }, 300);
  };
  hd.addEventListener("pointerup", end); hd.addEventListener("pointercancel", end);
  hd.addEventListener("click", () => { if (isPhone() && dy < 4) closePanel(); });
}
function relayout() {
  const mode = panelMode();
  if (isPhone()) { $("sidebar").classList.remove("rail"); }
  else { closeDrawer(); setRail(prefs.sidebarRail != null ? prefs.sidebarRail : mqSplit.matches); }
  if (isPanelOpen()) {
    if (mode !== "split") { closePanel(); }
    else { $("task").classList.add("split-open"); $("pscrim").classList.remove("is-on"); setInert(["conv", "sidebar", ".topbar"], false); popTrap($("panel")); }
  } else if (mode === "split" && prefs.panelOpen !== false) openPanel(null, {focus: false});
  renderTheme();
}

/* ================================================================ selection */
function select(n, opts) {
  opts = opts || {};
  app.sel = n;
  if (n == null) app.turnOnly = false;
  renderPanel("tools");
  if (n != null && opts.from === "panel") {
    const m = document.querySelector(`.msg.agent[data-turn="${n}"]`);
    if (m) m.scrollIntoView({block: "nearest", behavior: reduced() ? "auto" : "smooth"});
  }
  if (n != null && opts.from === "msg") {
    const r = document.querySelector(`#tab-${prefs.panelTab} [data-turn="${n}"]`);
    if (r && isPanelOpen()) r.scrollIntoView({block: "nearest", behavior: reduced() ? "auto" : "smooth"});
  }
}
function applySelection() {
  qsa(".msg.agent").forEach(m => m.classList.toggle("sel", app.sel != null && m.dataset.turn === String(app.sel)));
  qsa("#panel .al[data-turn], #panel .dcard[data-turn]").forEach(r => r.classList.toggle("hl", app.sel != null && r.dataset.turn === String(app.sel)));
}
function peek(n, on) { const m = document.querySelector(`.msg.agent[data-turn="${n}"]`); if (m) m.classList.toggle("peek", on); }
function showTurnIn(tab, n) {
  app.sel = n;
  app.turnOnly = tab === "tools";
  openPanel(tab);
  renderPanel("tools");
  setTimeout(() => {
    const r = document.querySelector(`#tab-${tab} [data-turn="${n}"]`);
    if (r) r.scrollIntoView({block: tab === "draft" ? "start" : "nearest", behavior: reduced() ? "auto" : "smooth"});
  }, 60);
}

/* ================================================================ settings */
function setRadio(group, v) {
  qsa('[role="radio"]', group).forEach(b => b.setAttribute("aria-checked", b.dataset.value === v ? "true" : "false"));
  qsa('[role="radio"]', group).forEach(b => { b.tabIndex = b.dataset.value === v ? 0 : -1; });
  slidePill(group, true);
}
function setMode(v, quiet) {
  if (prefs.mode === v && quiet) return;
  const changed = prefs.mode !== v;
  prefs.mode = v; savePrefs();
  setRadio($("mode-pick"), v);
  $("key-wrap").hidden = v === "rules";
  renderSidebarRows();
  if (!quiet && changed) settingsRestart();
}
function setConsent(v) {
  if (prefs.consent === v) return;
  prefs.consent = v; savePrefs();
  setRadio($("consent"), v);
  renderSidebarRows();
  settingsRestart();
}
function wireRadios(group, fn) {
  group.addEventListener("click", e => { const b = e.target.closest('[role="radio"]'); if (b) fn(b.dataset.value); });
  group.addEventListener("keydown", e => {
    if (!["ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
    e.preventDefault();
    const items = qsa('[role="radio"]', group);
    const i = items.findIndex(b => b.getAttribute("aria-checked") === "true");
    const n = items[(i + (e.key === "ArrowLeft" || e.key === "ArrowUp" ? items.length - 1 : 1)) % items.length];
    n.focus(); fn(n.dataset.value);
  });
}
const SHORTCUTS = [["Send", ["Enter"]], ["New line", ["Shift", "Enter"]], ["Search actions", [MOD, "K"]], ["Toggle the case file", [MOD, "/"]],
  ["New conversation", [MOD, "Shift", "O"]], ["Copy the transcript", [MOD, "Shift", "C"]], ["Edit your last message", ["↑"]],
  ["Focus the message box", ["/"]], ["Close or cancel", ["Esc"]],
  ["Close the focused Identities or Red team tab", ["Delete"]]];
function renderKb() { const box = $("kblist"); clear(box); SHORTCUTS.forEach(([k, keys]) => box.appendChild(mrow(k, keys.map(x => h("kbd", null, x))))); }
function renderAbout() {
  const box = $("about");
  clear(box);
  const hh = app.health;
  add(box, [mrow("Demo date", hh ? hh.as_of : "–"), mrow("Model", hh ? hh.model : "–"),
    mrow("Server model", hh ? ({api_key: "API key", subscription: "Subscription"}[hh.server_model] || "None") : "–")]);
}

/* ================================================================ 14. palette */
let palSel = 0, palRows = [];
function palActions() {
  const traceOpen = prefs.openTraces;
  return [
    ["New conversation", "plus", newConversation], ["Restart with the same settings", "undo", restart],
    [rulesPicked() ? "Use the model" : "Switch to rules only", "server", () => setMode(rulesPicked() ? "model" : "rules")],
    [consent() === "timeout" ? "Consent: approves" : "Consent: times out", "user", () => setConsent(consent() === "timeout" ? "default" : "timeout")],
    ["Toggle case file", "panel", togglePanel], ["Open Settings", "panel", () => openPanel("settings")],
    ["Show test identities", "user", () => openPanel("identities")],
    ...(app.redteam && app.redteam.available ? [["Show red-team results", "shield", () => openPanel("redteam")]] : []),
    ["Copy transcript", "copy", copyTranscript], ["Export Markdown", "download", exportMarkdown], ["Export JSON", "download", exportJSON],
    ["Toggle theme", "moon", toggleTheme],
    [traceOpen ? "Collapse all traces" : "Expand all traces", "list", () => { $("open-traces").checked = !traceOpen; $("open-traces").dispatchEvent(new Event("change")); }],
  ].map(([label, ic, run]) => ({label, ic, run}));
}
function subseq(q, s) { let i = 0; for (const c of s) if (c === q[i]) i++; return i === q.length; }
function palResults(raw) {
  const q = raw.trim().toLowerCase();
  const acts = palActions();
  if (!q) return acts;
  const score = x => { const l = x.label.toLowerCase(); return l.startsWith(q) ? 0 : l.includes(q) ? 1 : subseq(q, l) ? 2 : -1; };
  return acts.map(x => [score(x), x]).filter(([n]) => n >= 0).sort((a, b) => a[0] - b[0]).map(([, x]) => x);
}
function renderPalette() {
  const list = $("pal-list");
  clear(list);
  palRows = palResults($("pal-input").value).map((x, i) => {
    const row = h("div", {class: "pal-item", role: "option", id: "pal-opt-" + i, "aria-selected": "false"}, icon(x.ic, 16), h("span", {class: "pit"}, x.label));
    row.addEventListener("click", () => activatePal(i));
    row.addEventListener("mousemove", () => { if (palSel !== i) { palSel = i; markPal(false); } });
    list.appendChild(row);
    return {x, row};
  });
  if (!palRows.length) list.appendChild(h("div", {class: "pal-empty"}, "No actions match"));
  palSel = Math.min(palSel, Math.max(0, palRows.length - 1));
  markPal(true);
}
function markPal(scroll) {
  palRows.forEach((r, i) => r.row.setAttribute("aria-selected", i === palSel ? "true" : "false"));
  const cur = palRows[palSel];
  $("pal-input").setAttribute("aria-activedescendant", cur ? cur.row.id : "");
  if (cur && scroll) cur.row.scrollIntoView({block: "nearest"});
}
function activatePal(i) {
  const r = palRows[i];
  if (!r) return;
  closePalette(true);
  r.x.run();
}
function openPalette(q) {
  const p = $("palette");
  if (p.classList.contains("is-open")) { $("pal-input").focus(); return; }
  closeMenu(true);
  p.hidden = false;
  $("pal-input").value = q || "";
  palSel = 0;
  renderPalette();
  trap.push({el: p, back: document.activeElement, close: closePalette});
  setInert(["shell"], true);
  reflow(p); p.classList.add("is-open");
  setTimeout(() => $("pal-input").focus(), 10);
}
function closePalette(skipFocus) {
  const p = $("palette");
  if (!p.classList.contains("is-open")) return false;
  p.classList.remove("is-open");
  setInert(["shell"], false);
  const t = trap.findIndex(x => x.el === p);
  if (t >= 0) { const [e] = trap.splice(t, 1); if (!skipFocus && e.back && document.contains(e.back)) e.back.focus({preventScroll: true}); }
  setTimeout(() => { if (!p.classList.contains("is-open")) p.hidden = true; }, reduced() ? 0 : tokenMs("--modal-close-dur", 150) + 20);
  return true;
}
function closeTransient() { closePalette(true); closeMenu(true); closeDrawer(); if (panelMode() !== "split") closePanel(); }

/* ================================================================ 15. export and copy */
function transcriptMarkdown() {
  const j = app.last;
  const L = [`# ${app.title !== "New conversation" ? app.title : "Conversation"}`, ""];
  L.push(`- Exported: ${new Date().toLocaleString()}`);
  if (j) L.push(`- Mode: ${j.mode === "rules-only" ? "rules only" : "model"} (${j.mode_reason})`, `- Model: ${j.mode === "rules-only" ? "none" : modelName(j.mode)}`);
  L.push(`- Representative consent: ${consent() === "timeout" ? "times out" : "approves"}`);
  if (app.sid) L.push(`- Session: ${app.sid}`);
  if (app.health) L.push(`- Demo date: ${app.health.as_of}`);
  L.push("");
  for (const it of app.items) {
    if (it.role === "caller") {
      L.push(`**Caller** · ${clock(it.ts)}`, "", it.text, "");
      const t = it.turn != null && app.turns[it.turn];
      if (t) {
        const u = t.turn.understood || {};
        const bits = ["read by " + (u.source || "rules"), u.emotion && u.emotion !== "none" ? u.emotion : "", (u.intents || []).length ? "intent: " + u.intents.map(words).join(", ") : "",
          (u.new_identity_fields || []).length ? "new: " + u.new_identity_fields.map(words).join(", ") : ""].filter(Boolean);
        L.push(`_read as: ${bits.join(" · ")}_`, "");
      }
    } else if (it.role === "agent") {
      const e = app.turns[it.turn];
      L.push(`**Claims agent** · ${e ? PHASE_LABEL[e.phase] || e.phase : ""}${e && e.latency_ms != null ? " · " + latency(e.latency_ms) : ""}`, "", it.text, "");
      if (e) {
        const t = e.turn;
        if (t.draft !== t.spoken) L.push("<details><summary>Code draft</summary>", "", t.draft, "", "</details>", "");
        const v = effVoice(t);
        L.push(`- Voice: ${(VOICE[v] || [words(v)])[0]}`);
        L.push(`- Acts: ${t.acts.length ? t.acts.map(a => a === "_raw" ? "grounded text" : a).join(", ") : "template only"}`);
        t.tools.forEach(x => L.push(`- Tool: ${x.allowed ? "allowed" : "refused"} ${x.tool}${x.args && Object.keys(x.args).length ? " " + json(x.args) : ""}`));
        t.events.forEach(ev => L.push(`- Event: ${EVENT_LABELS[ev.kind] || words(ev.kind)}`));
        L.push("");
      }
    }
  }
  if (j) {
    const s = j.state, em = (j.inspector || {}).email || {};
    L.push("## Case file", "", `- Phase: ${s.phase}`, `- Verified as: ${s.verified ? s.verified_as || "policyholder" : "not verified"}`,
      `- Identity fields: ${(s.identity_fields_collected || []).map(words).join(", ") || "none"}`, `- Intents: ${(s.intents || []).map(words).join(", ") || "none"}`,
      `- Case hints: ${Object.entries(s.case_hints || {}).map(([k, v]) => k.replace("case_", "") + ": " + v).join(", ") || "none"}`,
      `- Held for later: ${(s.pending_questions || []).map(words).join(", ") || "none"}`, `- Active claim: ${s.active_case_id || "none"}`,
      `- Email: ${s.email_status || "not offered"}${em.choice ? ", caller said " + em.choice : ""}`, "");
    (j.outbox || []).forEach(m => L.push("### Email sent", "", `To: ${m.to}`, `Subject: ${m.subject}`, "", m.body, ""));
  }
  return L.join("\n");
}
async function copyTranscript() {
  if (!app.items.length) { toast("Nothing to copy yet", ""); return; }
  if (await copy(transcriptMarkdown())) toast("Transcript copied as Markdown", "ok"); else toast("Couldn't copy. Select the text instead", "err");
}
function exportMarkdown() { const name = `claims-desk-${stamp()}.md`; download(name, transcriptMarkdown(), "text/markdown"); toast("Saved " + name, "ok"); }
// The export carries settings and the case file; the secrets stay in the page.
function exportJSON() {
  const j = app.last || {};
  const out = {app: "claims-desk", version: 1, exported_at: new Date().toISOString(), settings: {mode: prefs.mode, consent: consent()},
    mode: j.mode || "", mode_reason: j.mode_reason || "", session_id: app.sid, title: app.title,
    messages: serialItems(), turns: app.turns, case_file: caseFile()};
  const name = `claims-desk-${stamp()}.json`;
  download(name, JSON.stringify(out, null, 2), "application/json");
  toast("Saved " + name, "ok");
}
// end export

/* ================================================================ 16. keyboard */
const typing = el => el && (el.tagName === "INPUT" || el.tagName === "TEXTAREA" || el.isContentEditable);
function onKey(e) {
  const mod = IS_MAC ? e.metaKey : e.ctrlKey;
  const k = e.key;
  if (mod && !e.altKey && (k === "k" || k === "K") && !e.shiftKey) { e.preventDefault(); if ($("palette").classList.contains("is-open")) closePalette(); else openPalette(""); return; }
  if (mod && k === "/") { e.preventDefault(); togglePanel(); return; }
  if (mod && e.shiftKey && (k === "o" || k === "O")) { e.preventDefault(); newConversation(); return; }
  if (mod && e.shiftKey && (k === "c" || k === "C") && !String(window.getSelection ? window.getSelection() : "")) { e.preventDefault(); copyTranscript(); return; }
  if (k === "Escape") {
    // one layer per press, innermost first
    if (closePalette()) { e.preventDefault(); return; }
    if (closeMenu()) { e.preventDefault(); return; }
    if (panelMode() !== "split" && closePanel()) { e.preventDefault(); return; }
    if (closeDrawer()) { e.preventDefault(); return; }
    if (cancelEdit()) { e.preventDefault(); focusComposer(); return; }
    if (app.sel != null) { select(null); return; }
    return;
  }
  if (k === "Tab" && trap.length) {
    const top = trap[trap.length - 1].el;
    const f = focusables(top);
    if (!f.length) return;
    const i = f.indexOf(document.activeElement);
    if (e.shiftKey && (i <= 0)) { e.preventDefault(); f[f.length - 1].focus(); }
    else if (!e.shiftKey && (i === f.length - 1 || i < 0)) { e.preventDefault(); f[0].focus(); }
    return;
  }
  if (k === "/" && !mod && !typing(document.activeElement) && !$("palette").classList.contains("is-open")) { e.preventDefault(); focusComposer(true); }
}
function onComposerKey(e) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); submitComposer(); return; }
  const ta = e.target;
  if (e.key === "ArrowUp" && !ta.value && ta.selectionStart === 0) { e.preventDefault(); editLast(); }
}
function onTabsKey(e) {
  const tabs = qsa('[role="tab"]', $("tabs"));
  const i = tabs.indexOf(document.activeElement);
  if (i < 0) return;
  let n = null;
  if (e.key === "ArrowRight") n = (i + 1) % tabs.length;
  else if (e.key === "ArrowLeft") n = (i - 1 + tabs.length) % tabs.length;
  else if (e.key === "Home") n = 0;
  else if (e.key === "End") n = tabs.length - 1;
  else if ((e.key === "Delete" || e.key === "Backspace") && TABS.find(t => t[0] === tabs[i].id.replace("tab-btn-", ""))[2]) { closeExtraTab(tabs[i].id.replace("tab-btn-", "")); return; }
  if (n == null) return;
  e.preventDefault();
  switchTab(tabs[n].id.replace("tab-btn-", ""), {focusTab: true});
}

/* ================================================================ init */
function wire() {
  hydrateIcons(document);
  initTooltips(); initToastSpread(); initSheetDrag();
  $("panel-btn").dataset.tip = `Case file · ${MOD} /`;
  $("restart-btn").classList.add("needs-idle");

  // sidebar
  $("sb-toggle").addEventListener("click", () => { if (isPhone()) { closeDrawer(); return; } setRail(!$("sidebar").classList.contains("rail"), true); });
  $("sb-new").addEventListener("click", () => { closeDrawer(); newConversation(); });
  $("sb-ids").addEventListener("click", () => { closeDrawer(); openPanel("identities"); });
  $("sb-set").addEventListener("click", () => { closeDrawer(); openPanel("settings"); });
  $("sb-rt").addEventListener("click", () => { closeDrawer(); openPanel("redteam"); });
  $("theme-btn").addEventListener("click", toggleTheme);
  $("sb-status").addEventListener("click", () => { closeDrawer(); openPanel("settings"); });
  $("menu-btn").addEventListener("click", openDrawer);
  $("sb-scrim").addEventListener("click", closeDrawer);

  // top bar
  $("picker").addEventListener("click", () => showMenu($("picker"), pickerMenu, "top-left"));
  $("more-btn").addEventListener("click", () => showMenu($("more-btn"), moreMenu, "top-right"));
  $("restart-btn").addEventListener("click", restart);
  $("panel-btn").addEventListener("click", togglePanel);
  $("wp-close").addEventListener("click", () => { closePanel(); if (panelMode() !== "split") $("panel-btn").focus(); });
  $("wp-expand").addEventListener("click", () => { $("task").classList.toggle("expanded"); setExpandIcon(); requestAnimationFrame(() => slidePill($("tabs"), false)); });
  $("pscrim").addEventListener("click", closePanel);
  $("tabs").addEventListener("keydown", onTabsKey);

  // composer
  $("compose").addEventListener("submit", e => { e.preventDefault(); submitComposer(); });
  $("input").addEventListener("input", () => { autosize(); updateSend(); });
  $("input").addEventListener("keydown", onComposerKey);
  $("log").addEventListener("scroll", () => { stick = atBottom(); if (stick) hideJump(); }, {passive: true});
  if (window.ResizeObserver) new ResizeObserver(() => { if (stick) scrollToEnd(false); }).observe($("log"));
  $("jump").addEventListener("click", () => { scrollToEnd(true); hideJump(); });
  if (window.ResizeObserver) new ResizeObserver(() => $("conv").style.setProperty("--dock-h", $("dock").offsetHeight + "px")).observe($("dock"));

  // settings
  const tok = $("token");
  tok.value = token();
  // Saved on Enter (even unchanged, so a retry after a server fix works) or on change at blur,
  // never per keystroke; a change right after an Enter with the same value is not sent twice.
  let tokSent = null;
  const saveToken = force => {
    const v = tok.value.trim();
    if (!force && v === tokSent) return;
    tokSent = v;
    if (v) store.set("sessionStorage", "sop.token", v); else store.del("sessionStorage", "sop.token");
    tok.removeAttribute("aria-invalid"); $("token-err").textContent = "";
    clearError();
    if (!v) return;
    app.needToken = false; app.server = "connecting"; setServer();
    loadAll(true);
  };
  tok.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); saveToken(true); } });
  tok.addEventListener("change", () => saveToken(false));
  const key = $("key");
  key.addEventListener("keydown", e => { if (e.key === "Enter") { e.preventDefault(); key.blur(); } });
  key.addEventListener("change", () => { app.key = key.value.trim(); if (!rulesPicked()) settingsRestart(); });
  qsa(".reveal").forEach(b => b.addEventListener("click", () => {
    const inp = $(b.dataset.for), show = inp.type === "password";
    inp.type = show ? "text" : "password";
    b.setAttribute("aria-pressed", show ? "true" : "false");
    b.setAttribute("aria-label", (show ? "Hide " : "Show ") + (b.dataset.for === "token" ? "token" : "key"));
  }));
  wireRadios($("mode-pick"), v => setMode(v));
  wireRadios($("consent"), v => setConsent(v));
  setRadio($("mode-pick"), prefs.mode); setRadio($("consent"), consent());
  $("key-wrap").hidden = rulesPicked();
  const ot = $("open-traces");
  ot.checked = !!prefs.openTraces;
  ot.addEventListener("change", () => { prefs.openTraces = ot.checked; savePrefs(); qsa(".msg.agent .trace").forEach(acc => setTraceOpen(acc, ot.checked)); });
  const stt = $("show-times");
  stt.checked = !!prefs.showTimes;
  stt.addEventListener("change", () => {
    prefs.showTimes = stt.checked; savePrefs();
    qsa(".msg.agent").forEach(m => {
      const e = app.turns[m.dataset.turn];
      const meta = m.querySelector(".ameta");
      if (meta) meta.textContent = e && prefs.showTimes ? [clock(e.ts), e.latency_ms != null ? latency(e.latency_ms) : ""].filter(Boolean).join(" · ") : "";
    });
    renderPanel();
  });
  const sm = $("stream");
  sm.checked = !!prefs.stream;
  sm.addEventListener("change", () => { prefs.stream = sm.checked; savePrefs(); });
  $("reduce-motion").addEventListener("change", e => { prefs.reduceMotion = e.target.checked; savePrefs(); applyReduceMotion(); });

  document.addEventListener("keydown", onKey);
  $("pal-input").addEventListener("input", () => { palSel = 0; renderPalette(); });
  $("pal-input").addEventListener("keydown", e => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!palRows.length) return;
      palSel = (palSel + (e.key === "ArrowDown" ? 1 : palRows.length - 1)) % palRows.length;
      markPal(true);
    } else if (e.key === "Enter") { e.preventDefault(); activatePal(palSel); }
  });
  $("palette").addEventListener("mousedown", e => { if (e.target === $("palette")) closePalette(); });

  // layout follows the window; the theme follows the OS until the viewer picks one
  const onMq = () => relayout();
  (mqSplit.addEventListener ? mqSplit.addEventListener("change", onMq) : mqSplit.addListener(onMq));
  (mqPhone.addEventListener ? mqPhone.addEventListener("change", onMq) : mqPhone.addListener(onMq));
  const dark = window.matchMedia("(prefers-color-scheme: dark)");
  const onScheme = () => { const t = store.get("localStorage", "sop.theme", ""); if (t !== "light" && t !== "dark") setTheme(dark.matches ? "dark" : "light", false); };
  (dark.addEventListener ? dark.addEventListener("change", onScheme) : dark.addListener(onScheme));
  const rm = window.matchMedia("(prefers-reduced-motion: reduce)");
  (rm.addEventListener ? rm.addEventListener("change", applyReduceMotion) : rm.addListener(applyReduceMotion));
  window.addEventListener("resize", () => { slidePill($("tabs"), false); });
}
// The optional serif loads as a print sheet, so it never blocks the first paint (an offline
// Docker host that drops packets would otherwise hold the page blank), and turns on once loaded.
function enableFont() {
  const f = $("font-css");
  if (!f) return;
  if (f.sheet) f.media = "all"; else f.addEventListener("load", () => { f.media = "all"; }, {once: true});
}
function init() {
  enableFont(); wire();
  window.addEventListener("pagehide", flushRecent);
  applyReduceMotion();
  // the sidebar starts as a rail between the phone and split breakpoints
  if (!isPhone()) setRail(prefs.sidebarRail != null ? prefs.sidebarRail : mqSplit.matches);
  const tab = TABS.some(t => t[0] === prefs.panelTab) ? prefs.panelTab : "overview";
  if (TABS.find(t => t[0] === tab)[2]) openExtra.add(tab);
  prefs.panelTab = tab;
  for (const [t] of TABS) $("tab-" + t).hidden = t !== tab;
  renderTabs();
  if (panelMode() === "split" && prefs.panelOpen !== false) openPanel(null, {focus: false});
  setExpandIcon();
  renderRecent(); renderSidebarRows(); renderKb(); renderAbout();
  renderIdentities(); renderRedTeam(); renderTheme(); renderHeader(); updateSend();
  focusComposer();
  boot();
}
if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", init); else init();
})();

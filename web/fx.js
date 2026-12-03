"use strict";
/* Animated backdrop for the themes. Draws on a canvas behind the page.
   The AI controls it through the set_animation tool (see agent/toolkit.py);
   it only ever receives a validated effect name, speed and intensity. */
const FX_EFFECTS = ["none", "embers", "stars", "rain", "snow", "aurora", "waves", "bubbles"];
const FX_SPEEDS = { slow: 0.5, normal: 1, fast: 2 };
const FX_AMOUNTS = { low: 0.5, medium: 1, high: 2 };
const FX_THEME_DEFAULT = { light: "bubbles", dark: "stars", ocean: "waves", sunset: "embers" };

function createFx(canvas) {
  const ctx = canvas.getContext("2d");
  const reduced = window.matchMedia && matchMedia("(prefers-reduced-motion: reduce)").matches;
  let state = { effect: "none", speed: "normal", intensity: "medium", paused: false };
  let explicit = null;            // set when the person or the AI chose an effect
  let parts = [], w = 0, h = 0, t = 0, last = 0, raf = 0, colorAt = 0;
  let accent = "#3fb68b", fg = "#e6edf3", dark = false;

  try { explicit = JSON.parse(localStorage.getItem("stokvel-fx") || "null"); } catch (_) {}
  if (explicit && FX_EFFECTS.includes(explicit.effect)) state = { ...state, ...clean(explicit) };
  else explicit = null;

  function clean(o) {
    const out = {};
    if (FX_EFFECTS.includes(o.effect)) out.effect = o.effect;
    if (o.speed in FX_SPEEDS) out.speed = o.speed;
    if (o.intensity in FX_AMOUNTS) out.intensity = o.intensity;
    if (typeof o.paused === "boolean") out.paused = o.paused;
    return out;
  }
  function hex(v, fallback) { return /^#[0-9a-f]{6}$/i.test(v) ? v : fallback; }
  function rgba(c, a) {
    const n = parseInt(c.slice(1), 16);
    return "rgba(" + (n >> 16) + "," + ((n >> 8) & 255) + "," + (n & 255) + "," + a + ")";
  }
  function readColors() {
    const cs = getComputedStyle(document.documentElement);
    accent = hex(cs.getPropertyValue("--accent").trim(), accent);
    fg = hex(cs.getPropertyValue("--fg").trim(), fg);
    const bg = hex(cs.getPropertyValue("--bg").trim(), "#ffffff");
    const n = parseInt(bg.slice(1), 16);
    dark = ((n >> 16) * 0.3 + ((n >> 8) & 255) * 0.59 + (n & 255) * 0.11) < 110;
  }
  function resize() {
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    w = innerWidth; h = innerHeight;
    canvas.width = w * dpr; canvas.height = h * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    seed();
  }
  function count() {
    const base = { embers: 40, stars: 110, rain: 90, snow: 70, bubbles: 28, aurora: 0, waves: 0, none: 0 }[state.effect] || 0;
    return Math.round(base * FX_AMOUNTS[state.intensity] * Math.min(1.5, (w * h) / 600000 + 0.4));
  }
  function spawn(first) {
    const e = state.effect, r = Math.random;
    const p = { x: r() * w, y: first ? r() * h : (e === "rain" || e === "snow" ? -10 : h + 10), s: r(), ph: r() * 6.28 };
    return p;
  }
  function seed() { parts = []; for (let i = 0; i < count(); i++) parts.push(spawn(true)); }

  function step(now) {
    raf = requestAnimationFrame(step);
    if (document.hidden || state.paused || state.effect === "none") return;
    const dt = Math.min(0.05, (now - last) / 1000 || 0.016); last = now;
    const k = FX_SPEEDS[state.speed];
    t += dt * k;
    if (now - colorAt > 600) { readColors(); colorAt = now; }
    ctx.clearRect(0, 0, w, h);
    const e = state.effect;
    if (e === "aurora") return aurora();
    if (e === "waves") return waves();
    for (const p of parts) {
      if (e === "embers") {
        p.y -= (30 + p.s * 60) * dt * k; p.x += Math.sin(t * 2 + p.ph) * 18 * dt * k;
        const a = Math.min(1, p.y / h + 0.2) * (0.35 + 0.5 * p.s);
        ctx.fillStyle = rgba("#ff8a3d", a); glow(p.x, p.y, 1.5 + p.s * 2.5, "#ff8a3d", a);
      } else if (e === "stars") {
        const a = 0.25 + 0.6 * Math.abs(Math.sin(t * (0.6 + p.s) + p.ph));
        ctx.fillStyle = rgba(dark ? "#ffffff" : accent, Math.min(1, a * (dark ? 1 : 1.2)));
        ctx.beginPath(); ctx.arc(p.x, p.y, 1.2 + p.s * 2.2, 0, 6.283); ctx.fill();
      } else if (e === "rain") {
        p.y += (500 + p.s * 400) * dt * k; p.x -= 40 * dt * k;
        ctx.strokeStyle = rgba(accent, 0.35); ctx.lineWidth = 1;
        ctx.beginPath(); ctx.moveTo(p.x, p.y); ctx.lineTo(p.x + 3, p.y + 12 + p.s * 8); ctx.stroke();
      } else if (e === "snow") {
        p.y += (25 + p.s * 40) * dt * k; p.x += Math.sin(t + p.ph) * 20 * dt * k;
        ctx.fillStyle = rgba(dark ? "#ffffff" : accent, dark ? 0.8 : 0.45);
        ctx.beginPath(); ctx.arc(p.x, p.y, 1.2 + p.s * 2.4, 0, 6.283); ctx.fill();
      } else if (e === "bubbles") {
        p.y -= (15 + p.s * 35) * dt * k; p.x += Math.sin(t + p.ph) * 12 * dt * k;
        ctx.strokeStyle = rgba(accent, 0.4); ctx.lineWidth = 1.2;
        ctx.beginPath(); ctx.arc(p.x, p.y, 4 + p.s * 14, 0, 6.283); ctx.stroke();
      }
      if (p.y < -20 || p.y > h + 20 || p.x < -20 || p.x > w + 20) Object.assign(p, spawn(false));
    }
  }
  function glow(x, y, r, c, a) {
    const g = ctx.createRadialGradient(x, y, 0, x, y, r * 4);
    g.addColorStop(0, rgba(c, a)); g.addColorStop(1, rgba(c, 0));
    ctx.fillStyle = g; ctx.beginPath(); ctx.arc(x, y, r * 4, 0, 6.283); ctx.fill();
  }
  function waves() {
    const amt = FX_AMOUNTS[state.intensity];
    for (let i = 0; i < 3; i++) {
      ctx.beginPath(); ctx.moveTo(0, h);
      const base = h - 40 - i * 26 * amt, amp = (10 + i * 5) * amt;
      for (let x = 0; x <= w; x += 12) ctx.lineTo(x, base + Math.sin(x / (120 + i * 60) + t * (1 + i * 0.4)) * amp);
      ctx.lineTo(w, h); ctx.closePath();
      ctx.fillStyle = rgba(accent, 0.16 + 0.08 * i); ctx.fill();
    }
  }
  function aurora() {
    const amt = FX_AMOUNTS[state.intensity];
    for (let i = 0; i < 3; i++) {
      const g = ctx.createLinearGradient(0, 0, 0, h * 0.6);
      g.addColorStop(0, rgba(i % 2 ? "#6c5ce7" : accent, 0)); g.addColorStop(0.5, rgba(i % 2 ? "#6c5ce7" : accent, 0.18 * amt));
      g.addColorStop(1, rgba(accent, 0));
      ctx.fillStyle = g; ctx.beginPath(); ctx.moveTo(0, 0);
      for (let x = 0; x <= w; x += 16) ctx.lineTo(x, h * (0.18 + i * 0.1) + Math.sin(x / 180 + t * 0.7 + i * 2) * 50);
      ctx.lineTo(w, 0); ctx.closePath(); ctx.fill();
    }
  }

  function apply(patch, remember) {
    const next = { ...state, ...clean(patch || {}) };
    const effectChanged = next.effect !== state.effect || next.intensity !== state.intensity;
    state = next;
    if (remember) {
      explicit = { effect: state.effect, speed: state.speed, intensity: state.intensity };
      try { localStorage.setItem("stokvel-fx", JSON.stringify(explicit)); } catch (_) {}
    }
    canvas.hidden = state.effect === "none";
    if (effectChanged) seed();
    return { ...state };
  }
  /* The theme picks its own backdrop unless someone has chosen one. */
  function followTheme(theme) {
    if (explicit || reduced) return;
    let name = FX_THEME_DEFAULT[theme];
    if (!name) name = matchMedia("(prefers-color-scheme: dark)").matches ? "stars" : "bubbles";
    apply({ effect: name }, false);
  }

  addEventListener("resize", resize);
  resize();
  canvas.hidden = state.effect === "none";
  raf = requestAnimationFrame(step);
  if (reduced && !explicit) apply({ effect: "none" }, false);
  return { apply, followTheme, get: () => ({ ...state }), reduced };
}

// ── artyping.js ───────────────────────────────────────────────────────────────
// Standalone port of the portfolio's ARTypingPage.js (React) to plain JS, with a
// Teletype mode that sends the art to the station. The image is processed only
// in this page; just the resulting characters are sent.
//
// Differences from the React version:
//   - state lives in one object `st`; the controls are bound by id
//   - the uploaded image is not saved in localStorage (shared/kiosk devices),
//     so hand edits are not restored after a reload either
//   - no default logo: the paper is empty until an image is chosen
//   - Teletype mode: fixed 10 CPI / 6 LPI and 72 columns, Teletype characters
//     only, three sizes with print-time estimates, and Send / Stop

import {
  posterize, applyBrightnessContrast,
  rowHasContent, buildDisplayRow, firstChar,
  sanitizeNum, sanitizeSession, validateImageFile, validatePaper,
  MAX_CANVAS_PX, BASE_MAPPING,
} from './utils.js';
import * as TT from './teletype.js';

// ── Constants ─────────────────────────────────────────────────────────────────
const STORAGE_KEY = 'ttystation_artyping_v1';
const SCREEN_DPI  = 96;
const PIXEL_RATIO = window.devicePixelRatio || 1;
const RENDER_SCALE = Math.max(2, Math.min(3, Math.ceil(PIXEL_RATIO)));
const TT_MARGIN_IN = 0.5;   // paper shown either side of the Teletype's 72 columns
const TT_SKIP_LINES = 2;

const D = {
  mapping: BASE_MAPPING.slice(),
  invert: false, rotation: 0, brightness: 0, contrast: 0,
  imgScale: 1.0,
  cpi: 10, lpi: 6,
  paperWidth: 8.5, paperHeight: 11,
  leftMargin: 0.75, rightMargin: 0.75,
  topSkipLines: 5,
  alignment: 'left',
  alphaThresh: true,
  fillSpaces: false, fillChar: '·',
  runEncode: false,
  runSep: '-',
  spaceFirstOnly: false,
  spaceOutside: false,
  spaceInside: false,
  spaceStart: '|',
  spaceEnd:   '|',
  spaceInner: '-',
  spaceColor: '#cc2200',
  zoom: 1,
  // Teletype mode
  mode: 'teletype',
  size: 'medium',
  ramp: 'classic',
};

function saveSession() {
  // The image and the grid are deliberately left out
  const data = {};
  for (const k of Object.keys(D)) data[k] = st[k];
  try { localStorage.setItem(STORAGE_KEY, JSON.stringify(data)); } catch (_) {}
}
function loadSession() {
  try { const s = localStorage.getItem(STORAGE_KEY); return s ? JSON.parse(s) : null; }
  catch (_) { return null; }
}

// ── State ─────────────────────────────────────────────────────────────────────
const saved = sanitizeSession(loadSession(), D);
const st = {};
for (const k of Object.keys(D)) {
  const v = saved?.[k] ?? D[k];
  st[k] = Array.isArray(v) ? v.slice() : v;
}
if (!['teletype', 'typewriter'].includes(st.mode)) st.mode = D.mode;
if (!TT.SIZES.some(s => s.key === st.size)) st.size = D.size;
if (!['left', 'center', 'right'].includes(st.alignment)) st.alignment = D.alignment;

let info = { ...TT.DEFAULTS, online: false };
const img = new Image();
let hasImage = false;
const workCanvas = document.createElement('canvas');
let grid = [];            // gridChars
let gridW = 0, gridH = 0;
let hasCustomEdits = false;
let firstRow = -1;
let selectedCell = null;
let pendingAction = null;
let lastEstimates = {};   // size key -> { lines, seconds, rows }

const $ = id => document.getElementById(id);
const preview = $('preview');
const gradient = $('gradient');

const isTT = () => st.mode === 'teletype';
const charset = () => info.charset;

// ── Effective layout (Teletype mode fixes the paper and spacing) ─────────────
function layout() {
  if (!isTT()) {
    return {
      cpi: st.cpi, lpi: st.lpi, pw: st.paperWidth, ph: st.paperHeight,
      lm: st.leftMargin, rm: st.rightMargin, skip: st.topSkipLines,
      scale: st.imgScale, fill: st.fillSpaces ? st.fillChar : '',
      runEnc: st.runEncode, spFirst: st.spaceFirstOnly,
      spOut: st.spaceOutside, spIn: st.spaceInside,
    };
  }
  const size = TT.SIZES.find(s => s.key === st.size) || TT.SIZES[1];
  const cols = Math.min(size.cols, info.max_cols);
  return {
    cpi: 10, lpi: 6, pw: info.max_cols / 10 + 2 * TT_MARGIN_IN, ph: null,
    lm: TT_MARGIN_IN, rm: TT_MARGIN_IN, skip: TT_SKIP_LINES,
    scale: cols / info.max_cols, fill: '',
    runEnc: false, spFirst: false, spOut: false, spIn: false,
  };
}

// Floating point: (8.2 - 0.5 - 0.5) * 10 must be 72, not 71.99999
const printableCols = L => Math.floor((L.pw - L.lm - L.rm) * L.cpi + 1e-6);

function rowOptions(L, leftGap) {
  return {
    fullCols: printableCols(L), leftGap,
    runEnc: L.runEnc, runSep: st.runSep, fillChar: L.fill,
    spOut: L.spOut, spIn: L.spIn,
    spSt: st.spaceStart, spEn: st.spaceEnd, spInn: st.spaceInner,
  };
}

// ── Row painting (shared by full render and cell edits) ─────────────────────
function setCellFont(ctx, cpxH) {
  const fontSize = Math.max(4, cpxH * 0.88);
  ctx.font = `${fontSize}px "Remington Noiseless", "Courier New", Courier, monospace`;
  ctx.textBaseline = 'middle';
  ctx.textAlign    = 'center';
}

function paintRow(ctx, disp, lmPx, y, cpxW, cpxH, spCol, selCol) {
  for (let c = 0; c < disp.length; c++) {
    const x = lmPx + c * cpxW;
    ctx.fillStyle = '#ffffff';
    ctx.fillRect(x, y, cpxW, cpxH);
    if (c === selCol) {
      ctx.fillStyle = 'rgba(201,168,76,0.4)';
      ctx.fillRect(x, y, cpxW, cpxH);
      ctx.strokeStyle = '#C9A84C';
      ctx.lineWidth = 1;
      ctx.strokeRect(x + 0.5, y + 0.5, cpxW - 1, cpxH - 1);
    }
    const { char, isSpace } = disp[c];
    if (char !== ' ') {
      ctx.fillStyle = isSpace ? spCol : '#000000';
      ctx.fillText(char, x + cpxW / 2, y + cpxH / 2 + 0.5);
    }
  }
}

// ── Gradient preview ─────────────────────────────────────────────────────────
function drawGradient() {
  const ctx = gradient.getContext('2d');
  const w = gradient.width, h = gradient.height, mp = st.mapping;
  ctx.clearRect(0, 0, w, h);
  const lvl = mp.length, cw = w / lvl;
  ctx.font = `${Math.max(8, Math.floor(h * 0.7))}px Courier, monospace`;
  ctx.textBaseline = 'middle'; ctx.textAlign = 'center';
  for (let i = 0; i < lvl; i++) {
    const gv = Math.round(255 * (1 - i / (lvl - 1)));
    const dv = st.invert ? (255 - gv) : gv;
    ctx.fillStyle = `rgb(${dv},${dv},${dv})`;
    ctx.fillRect(i * cw, 0, cw, h);
    ctx.fillStyle = dv > 128 ? '#000' : '#fff';
    ctx.fillText(mp[i] || ' ', i * cw + cw / 2, h / 2);
  }
}

// ── Image offset (margin + alignment), snapped to whole columns ──────────────
function imageOffset(gw, cpxW, L) {
  const leftPadPx  = L.lm * SCREEN_DPI * RENDER_SCALE;
  const rightPadPx = L.rm * SCREEN_DPI * RENDER_SCALE;
  const printPxW   = L.pw * SCREEN_DPI * RENDER_SCALE - leftPadPx - rightPadPx;
  const imgPxW     = gw * cpxW;
  let alignOffsetPx = 0;
  if (st.alignment === 'center') alignOffsetPx = Math.max(0, (printPxW - imgPxW) / 2);
  if (st.alignment === 'right')  alignOffsetPx = Math.max(0, printPxW - imgPxW);
  return leftPadPx + Math.floor(alignOffsetPx / cpxW + 1e-6) * cpxW;
}

const leftGapCols = (L, cpxW) =>
  Math.round((imageOffset(gridW, cpxW, L) - L.lm * SCREEN_DPI * RENDER_SCALE) / cpxW);

// ── Sampling the image into a character grid ─────────────────────────────────
function sampleGrid(imgData, rotWi, rotHi, gw, gh, keepEdits) {
  const mp = st.mapping, d = imgData.data;
  const out = [];
  // Every cell samples at least one pixel: when the image has fewer pixels
  // than the grid has cells, a cell's span can round to nothing and would
  // come out blank, striping small images. Its nearest pixel is used instead.
  for (let gy = 0; gy < gh; gy++) {
    const y0 = Math.floor(gy * rotHi / gh);
    const y1 = Math.max(y0 + 1, Math.floor((gy + 1) * rotHi / gh));
    const row = [];
    for (let gx = 0; gx < gw; gx++) {
      if (keepEdits && grid[gy] && grid[gy][gx] !== undefined) {
        row.push(grid[gy][gx]);
        continue;
      }
      const x0 = Math.floor(gx * rotWi / gw);
      const x1 = Math.max(x0 + 1, Math.floor((gx + 1) * rotWi / gw));
      let total = 0, cnt = 0;
      for (let py = y0; py < y1; py++) {
        for (let px = x0; px < x1; px++) {
          const off = (py * rotWi + px) * 4;
          const luma = d[off] * 0.299 + d[off + 1] * 0.587 + d[off + 2] * 0.114;
          const a = d[off + 3];
          // Transparent counts as white: cut at 50% opacity with
          // "Threshold alpha", otherwise blended with white by opacity
          const gray = st.alphaThresh
            ? (a < 128 ? 255 : luma)
            : 255 - (255 - luma) * (a / 255);
          total += gray; cnt++;
        }
      }
      const avg = cnt ? total / cnt : 255;
      row.push(mp[posterize(avg, mp.length, st.invert)] || ' ');
    }
    out.push(row);
  }
  return out;
}

// ── Full compute + render ─────────────────────────────────────────────────────
function computeAndRender() {
  const L = layout();
  $('max-cols').textContent = printableCols(L);
  $('max-rows').textContent = Math.floor(st.paperHeight * st.lpi);
  drawGradient();
  if (!hasImage || !img.naturalWidth) { drawEmptyPaper(L); return; }

  const paperErr = validatePaper(L.pw, L.ph ?? 11, L.lm, L.rm, L.cpi, L.lpi);
  if (paperErr) { setStatus('⚠ ' + paperErr); return; }

  const cpxW = (SCREEN_DPI / L.cpi) * RENDER_SCALE;
  const cpxH = (SCREEN_DPI / L.lpi) * RENDER_SCALE;

  // The character grid is fixed to the paper and never rotates. gh keeps the
  // rotated image's visual aspect: rows = cols × (rotH / rotW) × (cpxW / cpxH).
  // On the Teletype cpxW / cpxH is 6/10, correcting for its tall characters.
  const W = img.naturalWidth, H = img.naturalHeight;
  const rad = (st.rotation * Math.PI) / 180;
  const rotW = Math.abs(W * Math.cos(rad)) + Math.abs(H * Math.sin(rad));
  const rotH = Math.abs(W * Math.sin(rad)) + Math.abs(H * Math.cos(rad));
  const maxCols = printableCols(L);
  const rowsFor = cols => Math.max(1, Math.round(cols * (rotH / rotW) * (cpxW / cpxH)));
  const gw = Math.max(1, Math.round(maxCols * L.scale));
  const gh = rowsFor(gw);

  // Rotated image into the working canvas. No white fill: alpha must survive
  // to the sampling, which turns transparent areas white itself.
  const rotWi = Math.ceil(rotW), rotHi = Math.ceil(rotH);
  workCanvas.width = rotWi;
  workCanvas.height = rotHi;
  const wctx = workCanvas.getContext('2d', { willReadFrequently: true });
  wctx.save();
  wctx.translate(rotWi / 2, rotHi / 2);
  wctx.rotate(rad);
  wctx.drawImage(img, -W / 2, -H / 2);
  wctx.restore();
  const imgData = wctx.getImageData(0, 0, rotWi, rotHi);
  applyBrightnessContrast(imgData.data, st.brightness, st.contrast);

  // Hand edits survive only while the grid keeps its size
  const keep = hasCustomEdits && gw === gridW && gh === gridH;
  grid = sampleGrid(imgData, rotWi, rotHi, gw, gh, keep);
  gridW = gw; gridH = gh;

  // Teletype paper is a roll: as tall as the picture plus a little
  const ph = isTT() ? Math.max(2, (L.skip + gh + 3) / L.lpi) : L.ph;
  const cssW = Math.round(L.pw * SCREEN_DPI), cssH = Math.round(ph * SCREEN_DPI);
  const cW = cssW * RENDER_SCALE, cH = cssH * RENDER_SCALE;
  if (cW > MAX_CANVAS_PX || cH > MAX_CANVAS_PX) {
    setStatus('⚠ Paper too large to render at this resolution. Reduce size.');
    return;
  }

  const ctx = preview.getContext('2d');
  preview.width = cW;
  preview.height = cH;
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, cW, cH);

  // Margin guides
  const lmPx = L.lm * SCREEN_DPI * RENDER_SCALE;
  const rmPx = (L.pw - L.rm) * SCREEN_DPI * RENDER_SCALE;
  const topPx = L.skip * cpxH;
  ctx.strokeStyle = 'rgba(201,168,76,0.25)';
  ctx.lineWidth = 1;
  ctx.setLineDash([4, 4]);
  ctx.beginPath(); ctx.moveTo(lmPx, 0); ctx.lineTo(lmPx, cH); ctx.stroke();
  ctx.beginPath(); ctx.moveTo(rmPx, 0); ctx.lineTo(rmPx, cH); ctx.stroke();
  if (L.skip > 0) { ctx.beginPath(); ctx.moveTo(0, topPx); ctx.lineTo(cW, topPx); ctx.stroke(); }
  ctx.setLineDash([]);
  ctx.strokeStyle = 'rgba(26,39,68,0.2)';
  ctx.strokeRect(0.5, 0.5, cW - 1, cH - 1);

  setCellFont(ctx, cpxH);
  const fullCols = printableCols(L);
  const fullRows = Math.floor((ph - (L.skip / L.lpi)) * L.lpi);
  if (L.fill) {
    ctx.fillStyle = '#000000';
    for (let fy = 0; fy < fullRows; fy++) {
      for (let fx = 0; fx < fullCols; fx++) {
        ctx.fillText(L.fill, lmPx + fx * cpxW + cpxW / 2, topPx + fy * cpxH + cpxH / 2 + 0.5);
      }
    }
  }

  const leftGap = leftGapCols(L, cpxW);
  firstRow = grid.findIndex(row => rowHasContent(row));
  const opts = rowOptions(L, leftGap);
  for (let gy = 0; gy < gh; gy++) {
    const disp = buildDisplayRow(grid[gy], { ...opts, spLead: L.spFirst && gy === firstRow });
    const selCol = selectedCell && selectedCell.gy === gy ? leftGap + selectedCell.gx : -1;
    paintRow(ctx, disp, lmPx, topPx + gy * cpxH, cpxW, cpxH, st.spaceColor, selCol);
  }

  applyZoom();

  // Info
  let firstNonSpaceCol = 0;
  outer: for (let r = 0; r < gh; r++) {
    for (let c = 0; c < gw; c++) {
      if (grid[r][c] !== ' ') { firstNonSpaceCol = c; break outer; }
    }
  }
  const totalSkip = leftGap + firstNonSpaceCol;
  $('info-chars').textContent = `${gw} × ${gh} chars`;
  $('info-inches').textContent = `${(gw / L.cpi).toFixed(2)}" × ${(gh / L.lpi).toFixed(2)}"`;
  $('info-start').textContent = totalSkip === 0 ? 'At margin' : `Skip ${totalSkip}`;
  $('info-paper').textContent = isTT()
    ? `Roll, ${info.max_cols} columns`
    : `${st.paperWidth}" × ${st.paperHeight}"`;

  if (isTT()) updateEstimates(imgData, rotWi, rotHi, maxCols, rowsFor, cpxW, L);
  setStatus('Ready');
}

function drawEmptyPaper(L) {
  const ph = isTT() ? 4 : L.ph;
  const cssW = Math.round(L.pw * SCREEN_DPI), cssH = Math.round(ph * SCREEN_DPI);
  preview.width = cssW * RENDER_SCALE;
  preview.height = cssH * RENDER_SCALE;
  const ctx = preview.getContext('2d');
  ctx.fillStyle = '#ffffff';
  ctx.fillRect(0, 0, preview.width, preview.height);
  ctx.strokeStyle = 'rgba(26,39,68,0.2)';
  ctx.strokeRect(0.5, 0.5, preview.width - 1, preview.height - 1);
  ctx.fillStyle = '#6b665d';
  ctx.font = `${14 * RENDER_SCALE}px Georgia, serif`;
  ctx.textAlign = 'center';
  ctx.textBaseline = 'middle';
  ctx.fillText('Choose an image to begin', preview.width / 2, preview.height / 2);
  applyZoom();
  grid = []; gridW = 0; gridH = 0;
  ['info-chars', 'info-inches', 'info-start'].forEach(id => { $(id).textContent = '—'; });
  lastEstimates = {};
  renderSizes();
  setStatus('Waiting for an image');
}

function applyZoom() {
  preview.style.width  = `${(preview.width  / RENDER_SCALE) * st.zoom}px`;
  preview.style.height = `${(preview.height / RENDER_SCALE) * st.zoom}px`;
}

// ── Teletype: what would be sent, and how long it takes ──────────────────────
function currentLines() {
  const L = layout();
  const cpxW = (SCREEN_DPI / L.cpi) * RENDER_SCALE;
  return TT.artLines(grid, leftGapCols(L, cpxW));
}

function updateEstimates(imgData, rotWi, rotHi, maxCols, rowsFor, cpxW, L) {
  lastEstimates = {};
  for (const size of TT.SIZES) {
    const cols = Math.max(1, Math.round(maxCols * (Math.min(size.cols, info.max_cols) / info.max_cols)));
    let lines;
    if (size.key === st.size) {
      lines = currentLines();  // includes hand edits
    } else {
      const g = sampleGrid(imgData, rotWi, rotHi, cols, rowsFor(cols), false);
      const lm = L.lm * SCREEN_DPI * RENDER_SCALE;
      const printPxW = L.pw * SCREEN_DPI * RENDER_SCALE - 2 * lm;
      let gap = 0;
      if (st.alignment === 'center') gap = Math.floor(Math.max(0, (printPxW - cols * cpxW) / 2) / cpxW + 1e-6);
      if (st.alignment === 'right')  gap = Math.floor(Math.max(0, printPxW - cols * cpxW) / cpxW + 1e-6);
      lines = TT.artLines(g, gap);
    }
    lastEstimates[size.key] = { lines, rows: lines.length, seconds: TT.printSeconds(lines, info) };
  }
  renderSizes();
}

function renderSizes() {
  const box = $('sizes');
  box.textContent = '';
  for (const size of TT.SIZES) {
    const est = lastEstimates[size.key];
    const btn = document.createElement('button');
    btn.className = 'art-btn art-btn--small art-btn--size' +
      (st.size === size.key ? ' art-btn--size-active' : '');
    const over = est && (est.rows > info.max_lines || est.seconds > info.max_seconds);
    if (over) btn.classList.add('art-btn--size-over');
    btn.innerHTML = `<span>${size.label}</span><small>${size.cols} cols</small>` +
      `<small>${est ? (over ? 'too big' : '≈ ' + TT.formatDuration(est.seconds)) : '—'}</small>`;
    btn.addEventListener('click', () => gset('size', size.key));
    box.appendChild(btn);
  }
  const est = lastEstimates[st.size];
  let note = '';
  if (est) {
    note = `${est.rows} lines, ${TT.printCodes(est.lines, info.cr_fill)} characters including shifts and line ends.`;
    if (est.rows > info.max_lines) note = `Too tall: ${est.rows} lines, the most is ${info.max_lines}. Choose a smaller size.`;
    else if (est.seconds > info.max_seconds) note = `Too long to print (the most is ${TT.formatDuration(info.max_seconds)}). Choose a smaller size.`;
  }
  $('size-note').textContent = note;
  updateSendButtons();
}

// ── Row redraw after an edit or selection change ─────────────────────────────
function redrawRow(gy, selGx) {
  if (!grid[gy]) return;
  const L = layout();
  const ctx = preview.getContext('2d');
  const cpxW = (SCREEN_DPI / L.cpi) * RENDER_SCALE;
  const cpxH = (SCREEN_DPI / L.lpi) * RENDER_SCALE;
  const lmPx = L.lm * SCREEN_DPI * RENDER_SCALE;
  const leftGap = leftGapCols(L, cpxW);
  const disp = buildDisplayRow(grid[gy], {
    ...rowOptions(L, leftGap),
    spLead: L.spFirst && gy === grid.findIndex(r => rowHasContent(r)),
  });
  setCellFont(ctx, cpxH);
  paintRow(ctx, disp, lmPx, (L.skip + gy) * cpxH, cpxW, cpxH, st.spaceColor,
    selGx == null ? -1 : leftGap + selGx);
}

function redrawCell(gx, gy, isSelected) {
  redrawRow(gy, isSelected ? gx : null);
  if (layout().spFirst) {
    const prev = firstRow;
    const now = grid.findIndex(r => rowHasContent(r));
    if (now !== prev) {
      firstRow = now;
      [prev, now].forEach(r => { if (r >= 0 && r !== gy) redrawRow(r, null); });
    }
  }
}

// ── Rendering is coalesced to one per frame ──────────────────────────────────
let renderQueued = false;
function rerender() {
  if (renderQueued) return;
  renderQueued = true;
  setStatus('Generating...');
  requestAnimationFrame(() => { renderQueued = false; computeAndRender(); });
}

function setStatus(text) {
  $('status').textContent = text;
  $('status-dot').classList.toggle('art-status__dot--ready', text === 'Ready');
}

// ── Guard: warn before an action that discards hand edits ────────────────────
function guard(action) {
  if (hasCustomEdits) {
    pendingAction = action;
    $('warning').hidden = false;
  } else {
    action();
  }
}

/** Change a setting that regenerates the grid (asks first if there are hand edits). */
function gset(key, value) {
  guard(() => { st[key] = value; changed(); });
}
/** Change a setting that only affects display. */
function set(key, value) {
  st[key] = value; changed();
}
function changed() {
  saveSession();
  syncControls();
  rerender();
}

$('warning-proceed').addEventListener('click', () => {
  $('warning').hidden = true;
  hasCustomEdits = false;
  if (pendingAction) { const a = pendingAction; pendingAction = null; a(); }
});
$('warning-cancel').addEventListener('click', () => {
  $('warning').hidden = true;
  pendingAction = null;
  syncControls();  // put sliders back where the state is
});

// ── Controls ──────────────────────────────────────────────────────────────────
const NUMBER_FIELDS = {
  paperWidth: [1, 30], paperHeight: [1, 50], leftMargin: [0, 10], rightMargin: [0, 10],
  cpi: [1, 20], lpi: [1, 12],
};
for (const [key, [lo, hi]] of Object.entries(NUMBER_FIELDS)) {
  $(key).addEventListener('change', e => gset(key, sanitizeNum(e.target.value, lo, hi, D[key])));
}
for (const key of ['imgScale', 'brightness', 'contrast']) {
  $(key).addEventListener('input', e => gset(key, Number(e.target.value)));
}

// Rotation: a slider 360 degrees wide moves several degrees per pixel, so
// landing exactly on a quarter turn was hard. Near 0, ±90 and ±180 it snaps
// there; the buttons turn a quarter at a time.
const ROTATION_SNAP = 4;  // degrees
function snapRotation(deg) {
  const quarter = Math.round(deg / 90) * 90;
  return Math.abs(deg - quarter) <= ROTATION_SNAP ? quarter : deg;
}
/** Keep an angle within -180..180 (a full turn either way is the same picture). */
function wrapRotation(deg) {
  const wrapped = ((deg + 180) % 360 + 360) % 360 - 180;
  return wrapped === -180 && deg > 0 ? 180 : wrapped;
}
$('rotation').addEventListener('input', e => gset('rotation', snapRotation(Number(e.target.value))));
$('rotate-left').addEventListener('click', () => gset('rotation', wrapRotation(snapRotation(st.rotation) - 90)));
$('rotate-right').addEventListener('click', () => gset('rotation', wrapRotation(snapRotation(st.rotation) + 90)));
$('rotate-reset').addEventListener('click', () => gset('rotation', 0));
$('topSkipLines').addEventListener('input', e => set('topSkipLines', Number(e.target.value)));
$('zoom').addEventListener('input', e => { st.zoom = Number(e.target.value); saveSession(); syncControls(); applyZoom(); });
$('alphaThresh').addEventListener('change', e => gset('alphaThresh', e.target.checked));
$('invert').addEventListener('change', e => gset('invert', e.target.checked));
$('fillSpaces').addEventListener('change', e => set('fillSpaces', e.target.checked));
$('fillChar').addEventListener('input', e => set('fillChar', firstChar(e.target.value)));
$('runEncode').addEventListener('change', e => set('runEncode', e.target.checked));
$('runSep').addEventListener('input', e => set('runSep', firstChar(e.target.value)));
for (const key of ['spaceFirstOnly', 'spaceOutside', 'spaceInside']) {
  $(key).addEventListener('change', e => set(key, e.target.checked));
}
for (const key of ['spaceStart', 'spaceEnd', 'spaceInner']) {
  $(key).addEventListener('input', e => set(key, firstChar(e.target.value)));
}
$('spaceColor').addEventListener('input', e => set('spaceColor', e.target.value));
$('preset').addEventListener('change', e => {
  if (e.target.value === 'pica') gset('cpi', 10);
  if (e.target.value === 'elite') gset('cpi', 12);
});
$('flip').addEventListener('click', () => guard(() => {
  [st.paperWidth, st.paperHeight] = [st.paperHeight, st.paperWidth];
  changed();
}));
document.querySelectorAll('#align [data-align]').forEach(btn =>
  btn.addEventListener('click', () => gset('alignment', btn.dataset.align)));
document.querySelectorAll('[data-mode]').forEach(btn =>
  btn.addEventListener('click', () => setMode(btn.dataset.mode)));

$('level-add').addEventListener('click', () => gset('mapping', [...st.mapping, ' ']));
$('level-remove').addEventListener('click', () => {
  if (st.mapping.length > 2) gset('mapping', st.mapping.slice(0, -1));
});

const rampSelect = $('ramp');
for (const [key, ramp] of Object.entries(TT.RAMPS)) {
  const opt = document.createElement('option');
  opt.value = key; opt.textContent = ramp.label;
  rampSelect.appendChild(opt);
}
const customOpt = document.createElement('option');
customOpt.value = 'custom'; customOpt.textContent = 'Custom';
rampSelect.appendChild(customOpt);
rampSelect.addEventListener('change', e => {
  const ramp = TT.RAMPS[e.target.value];
  if (ramp) guard(() => { st.ramp = e.target.value; st.mapping = ramp.chars.slice(); changed(); });
});

function setMode(mode) {
  if (mode === st.mode) return;
  guard(() => {
    st.mode = mode;
    // A typewriter ramp may hold characters the Teletype lacks
    if (mode === 'teletype' && !TT.rampIsPrintable(st.mapping, charset())) {
      st.mapping = TT.RAMPS.classic.chars.slice();
      st.ramp = 'classic';
      showError('The character ramp had characters the Teletype cannot print, so it was reset.');
    }
    changed();
  });
}

function updateMapping(i, val) {
  let ch = firstChar(val);
  if (isTT()) {
    ch = TT.toTeletypeChar(ch, charset());
    if (!ch && val) { syncControls(); return; }  // not printable: ignore the keystroke
  }
  const m = st.mapping.slice();
  m[i] = ch || ' ';
  guard(() => { st.mapping = m; st.ramp = 'custom'; changed(); });
}

function renderMappingTable() {
  const table = $('mapping');
  table.textContent = '';
  st.mapping.forEach((ch, i) => {
    const row = document.createElement('div');
    row.className = 'art-mapping-row';
    const idx = document.createElement('span');
    idx.className = 'art-mapping-idx';
    idx.textContent = i;
    const input = document.createElement('input');
    input.className = 'art-mapping-input';
    input.maxLength = 2;
    input.value = ch;
    input.setAttribute('aria-label', `Level ${i}`);
    input.addEventListener('input', e => updateMapping(i, e.target.value));
    row.append(idx, input);
    table.appendChild(row);
  });
}

/** Put every control in step with `st`. */
function syncControls() {
  for (const key of [...Object.keys(NUMBER_FIELDS), 'imgScale', 'rotation', 'brightness',
                     'contrast', 'topSkipLines', 'zoom']) {
    if (document.activeElement !== $(key) || $(key).type === 'range') $(key).value = st[key];
  }
  $('imgScale-val').textContent = `${Math.round(st.imgScale * 100)}%`;
  $('rotation-val').textContent = `${st.rotation}°`;
  $('brightness-val').textContent = st.brightness;
  $('contrast-val').textContent = st.contrast;
  $('topSkipLines-val').textContent = st.topSkipLines;
  $('zoom-val').textContent = `${Math.round(st.zoom * 100)}%`;
  for (const key of ['alphaThresh', 'invert', 'fillSpaces', 'runEncode',
                     'spaceFirstOnly', 'spaceOutside', 'spaceInside']) {
    $(key).checked = st[key];
  }
  for (const key of ['fillChar', 'runSep', 'spaceStart', 'spaceEnd', 'spaceInner']) {
    if (document.activeElement !== $(key)) $(key).value = st[key];
  }
  $('spaceColor').value = st.spaceColor;
  $('spaceColor-val').textContent = st.spaceColor;
  $('space-options').hidden = !(st.spaceFirstOnly || st.spaceOutside || st.spaceInside);
  $('preset').value = st.cpi === 10 ? 'pica' : st.cpi === 12 ? 'elite' : 'custom';
  document.querySelectorAll('#align [data-align]').forEach(btn =>
    btn.classList.toggle('art-btn--align-active', btn.dataset.align === st.alignment));
  document.querySelectorAll('[data-mode]').forEach(btn =>
    btn.classList.toggle('art-btn--mode-active', btn.dataset.mode === st.mode));
  document.querySelectorAll('[data-only]').forEach(el => { el.hidden = el.dataset.only !== st.mode; });
  $('mode-note').textContent = isTT()
    ? `Prints on the Teletype: ${info.max_cols} columns, capital letters, figures and a few signs.` +
      (info.online ? '' : ' Export the .txt to print it at a Teletype Station.')
    : 'Template for typing by hand on a typewriter. Export as text or PNG.';
  rampSelect.value = TT.RAMPS[st.ramp] ? st.ramp : 'custom';
  $('levels').textContent = `${st.mapping.length} levels`;
  const focused = document.activeElement?.classList.contains('art-mapping-input');
  if (!focused || $('mapping').children.length !== st.mapping.length) renderMappingTable();
  renderSizes();
}

// ── Image loading ─────────────────────────────────────────────────────────────
function showError(msg) {
  $('validation-text').textContent = '⚠ ' + msg;
  $('validation').hidden = !msg;
}
$('validation-close').addEventListener('click', () => showError(''));

function handleFile(file) {
  const err = validateImageFile(file);
  if (err) { showError(err); return; }
  showError('');
  setStatus('Loading image...');
  const reader = new FileReader();
  reader.onerror = () => showError('Failed to read file. It may be corrupted.');
  reader.onload = e => {
    const src = e.target.result;
    const test = new Image();
    test.onerror = () => { showError('File could not be decoded as an image.'); setStatus('Ready'); };
    test.onload = () => {
      if (!test.naturalWidth || !test.naturalHeight) { showError('Image has zero dimensions.'); return; }
      shrink(test, src).then(small => guard(() => loadImage(small)));
    };
    test.src = src;
  };
  reader.readAsDataURL(file);
}

// Phone photos run to 12 megapixels and every adjustment resamples the whole
// image. Even the widest output is a few hundred characters across, so a copy
// at most MAX_SIDE pixels on its longest side gives the same art much faster.
const MAX_SIDE = 1600;
let shrunkUrl = null;
function shrink(image, src) {
  const scale = MAX_SIDE / Math.max(image.naturalWidth, image.naturalHeight);
  if (scale >= 1 || src.startsWith('data:image/svg')) return Promise.resolve(src);
  const c = document.createElement('canvas');
  c.width = Math.round(image.naturalWidth * scale);
  c.height = Math.round(image.naturalHeight * scale);
  const ctx = c.getContext('2d');
  ctx.imageSmoothingQuality = 'high';
  ctx.drawImage(image, 0, 0, c.width, c.height);
  return new Promise(resolve => c.toBlob(blob => {
    if (!blob) { resolve(src); return; }
    if (shrunkUrl) URL.revokeObjectURL(shrunkUrl);
    shrunkUrl = URL.createObjectURL(blob);
    resolve(shrunkUrl);
  }, 'image/png'));
}

function loadImage(src) {
  img.onload = () => {
    hasImage = true;
    selectedCell = null;
    hasCustomEdits = false;
    updateSelected();
    rerender();
  };
  img.src = src;
}

const drop = $('drop');
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.add('art-drop--active');
}));
drop.addEventListener('dragleave', () => drop.classList.remove('art-drop--active'));
drop.addEventListener('drop', e => {
  e.preventDefault(); drop.classList.remove('art-drop--active');
  handleFile(e.dataTransfer.files?.[0]);
});
drop.addEventListener('click', () => $('file-input').click());
drop.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') $('file-input').click(); });
$('file-input').addEventListener('change', e => { handleFile(e.target.files?.[0]); e.target.value = ''; });

window.addEventListener('beforeunload', e => {
  if (hasCustomEdits) { e.preventDefault(); e.returnValue = ''; }
});

// ── Cell selection and editing ───────────────────────────────────────────────
function updateSelected() {
  $('selected').hidden = !selectedCell;
  if (!selectedCell) return;
  const ch = grid[selectedCell.gy]?.[selectedCell.gx] ?? '';
  $('selected-char').textContent = ch === ' ' ? '␣' : (ch || '?');
  $('selected-pos').textContent = `(${selectedCell.gx},${selectedCell.gy})`;
}

function deselect() {
  if (selectedCell) { redrawCell(selectedCell.gx, selectedCell.gy, false); selectedCell = null; }
  updateSelected();
}
$('deselect').addEventListener('click', deselect);
$('canvas-wrap').addEventListener('click', e => { if (e.target === $('canvas-wrap')) deselect(); });

preview.addEventListener('click', e => {
  if (!grid.length) return;
  const rect = preview.getBoundingClientRect();
  const x = (e.clientX - rect.left) * (preview.width / rect.width);
  const y = (e.clientY - rect.top) * (preview.height / rect.height);
  const L = layout();
  const cpxW = (SCREEN_DPI / L.cpi) * RENDER_SCALE;
  const cpxH = (SCREEN_DPI / L.lpi) * RENDER_SCALE;
  const gx = Math.floor((x - imageOffset(gridW, cpxW, L)) / cpxW);
  const gy = Math.floor((y - L.skip * cpxH) / cpxH);
  if (gx < 0 || gx >= gridW || gy < 0 || gy >= gridH) { deselect(); return; }
  const same = selectedCell?.gx === gx && selectedCell?.gy === gy;
  if (selectedCell) redrawCell(selectedCell.gx, selectedCell.gy, false);
  selectedCell = same ? null : { gx, gy };
  if (selectedCell) redrawCell(gx, gy, true);
  updateSelected();
});

window.addEventListener('keydown', e => {
  if (!selectedCell) return;
  // Typing in a control belongs to that control; Cmd/Ctrl combos are browser
  // shortcuts (AltGr reports Ctrl+Alt, so it still types)
  if (e.target instanceof Element &&
      e.target.closest('input, textarea, select, [contenteditable="true"]')) return;
  if (e.metaKey || (e.ctrlKey && !e.altKey)) return;
  const { gx, gy } = selectedCell;
  if (!grid[gy]) return;
  const mp = st.mapping;

  const edit = ch => {
    e.preventDefault();
    grid[gy][gx] = ch;
    hasCustomEdits = true;
    redrawCell(gx, gy, true);
    updateSelected();
    if (isTT()) { lastEstimates[st.size] = estimateFor(currentLines()); renderSizes(); }
  };

  if (e.key === 'Escape') { deselect(); return; }
  if ((e.key === 'Delete' || e.key === 'Backspace') && !e.shiftKey) { edit(' '); return; }
  if (e.key === 'ArrowRight' && !e.shiftKey) {
    let idx = mp.indexOf(grid[gy][gx]); if (idx < 0) idx = 0;
    edit(mp[(idx + 1) % mp.length]); return;
  }
  if (e.key === 'ArrowLeft' && !e.shiftKey) {
    let idx = mp.indexOf(grid[gy][gx]); if (idx < 0) idx = mp.length - 1;
    edit(mp[(idx - 1 + mp.length) % mp.length]); return;
  }
  if (e.key.length === 1) {
    const ch = isTT() ? TT.toTeletypeChar(e.key, charset()) : e.key;
    if (ch) edit(ch);
  }
});

const estimateFor = lines => ({ lines, rows: lines.length, seconds: TT.printSeconds(lines, info) });

// ── Exports ───────────────────────────────────────────────────────────────────
function download(blob, name) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url; a.download = name;
  document.body.appendChild(a); a.click(); a.remove();
  URL.revokeObjectURL(url);
}

$('export-txt').addEventListener('click', () => {
  if (!grid.length) return;
  if (isTT()) {
    download(new Blob([currentLines().join('\n') + '\n'], { type: 'text/plain' }), 'teletype_art.txt');
    return;
  }
  // Same rows as the preview, from the left margin, so every line lines up
  const L = layout();
  const cpxW = (SCREEN_DPI / L.cpi) * RENDER_SCALE;
  const opts = rowOptions(L, leftGapCols(L, cpxW));
  const first = grid.findIndex(row => rowHasContent(row));
  const lines = grid.map((row, i) => {
    const line = buildDisplayRow(row, { ...opts, spLead: L.spFirst && i === first })
      .map(d => d.char).join('');
    return L.fill ? line : line.replace(/ +$/, '');
  });
  const blob = new Blob(['\n'.repeat(L.skip) + lines.join('\n')], { type: 'text/plain' });
  download(blob, 'artyping_template.txt');
});

$('export-png').addEventListener('click', () => {
  preview.toBlob(blob => blob && download(blob, isTT() ? 'teletype_art.png' : 'artyping_template.png'));
});

$('reset').addEventListener('click', () => {
  for (const [k, v] of Object.entries(D)) st[k] = Array.isArray(v) ? v.slice() : v;
  selectedCell = null;
  hasCustomEdits = false;
  hasImage = false;
  img.removeAttribute('src');
  try { localStorage.removeItem(STORAGE_KEY); } catch (_) {}
  updateSelected();
  syncControls();
  rerender();
});

// ── Send to Teletype ─────────────────────────────────────────────────────────
const codeInput = $('code');
let job = null;          // { code, poll } while a job is in flight
const FINISHED = new Set(['done', 'stopped', 'cancelled', 'expired']);

function cleanCode(value) {
  const alphabet = info.code_alphabet;
  return Array.from((value || '').toUpperCase()).filter(c => alphabet.includes(c))
    .join('').slice(0, info.code_length);
}
let baseInfo = null;     // the limits before a code was typed
let codeInfoFor = '';    // the code whose limits are in use

/** Once a whole code is typed, use the limits the station set for it. */
async function useCodeLimits() {
  const code = codeReady() ? codeInput.value : '';
  if (code === codeInfoFor) return;
  codeInfoFor = code;
  if (!baseInfo) baseInfo = info;
  const next = code ? await TT.loadCodeInfo(code) : null;
  if (codeInfoFor !== code) return;  // typed on meanwhile
  const chosen = next || baseInfo;
  if (chosen === info) return;
  const longer = next && next.max_seconds > baseInfo.max_seconds;
  info = chosen;
  if (isTT() && !TT.rampIsPrintable(st.mapping, charset())) {  // e.g. an ITA2 station
    st.mapping = TT.RAMPS.classic.chars.slice();
    st.ramp = 'classic';
    syncControls();
  }
  rerender();
  if (longer) sendStatus(`This code allows a long print: up to ${TT.formatDuration(info.max_seconds)}.`);
}

codeInput.addEventListener('input', () => {
  const clean = cleanCode(codeInput.value);
  if (clean !== codeInput.value) codeInput.value = clean;
  updateSendButtons();
  useCodeLimits();
});
codeInput.addEventListener('keydown', e => { if (e.key === 'Enter') sendJob(); });

function codeReady() { return codeInput.value.length === info.code_length; }

function updateSendButtons() {
  const est = lastEstimates[st.size];
  const fits = est && est.rows > 0 && est.rows <= info.max_lines && est.seconds <= info.max_seconds;
  const busy = job && !FINISHED.has(job.state);
  $('send').disabled = !(info.online && hasImage && fits && codeReady()) || busy;
  // Stop works whenever there is a code: it also cancels the Teletype's wait
  $('stop').disabled = !(info.online && (busy || codeReady()));
  $('stop').textContent = busy ? 'Stop printing' : 'Cancel';
}

function sendStatus(text, isError = false) {
  const el = $('send-status');
  el.textContent = text;
  el.classList.toggle('art-send__status--error', isError);
}

async function postJSON(url, body) {
  const res = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  let data = {};
  try { data = await res.json(); } catch (_) {}
  return { ok: res.ok, status: res.status, data };
}

async function sendJob() {
  if ($('send').disabled) return;
  const code = codeInput.value;
  const lines = currentLines();
  sendStatus('Sending...');
  try {
    const { ok, data } = await postJSON('/api/jobs', { code, text: lines.join('\n') });
    if (!ok) { sendStatus(data.error || 'The station refused the picture.', true); return; }
    sendStatus(`Sent. Printing takes about ${TT.formatDuration(data.seconds)}.`);
    startPolling(code);
  } catch (_) {
    sendStatus('Could not reach the station. Is it running?', true);
  }
}
$('send').addEventListener('click', sendJob);

$('stop').addEventListener('click', async () => {
  const code = job && !FINISHED.has(job.state) ? job.code : codeInput.value;
  if (!code) return;
  try {
    const { ok, data } = await postJSON('/api/stop', { code });
    if (!ok) { sendStatus(data.error || 'Could not stop.', true); return; }
    sendStatus(data.status === 'stopping' ? 'Stopping the Teletype...' :
               data.status === 'cancelled' ? 'Cancelled. The Teletype is back at its menu.' :
               `Nothing to stop (${data.status}).`);
    if (job) pollOnce();
  } catch (_) {
    sendStatus('Could not reach the station to stop it. Stop it at the computer (Ctrl+C).', true);
  }
});

const STATE_TEXT = {
  ready: 'Sent. Waiting for the Teletype to start...',
  printing: 'Printing on the Teletype...',
  done: 'Done. Tear off your picture!',
  stopped: 'Printing stopped.',
  cancelled: 'Cancelled.',
  expired: 'The code expired. Press P on the Teletype for a new one.',
};

function startPolling(code) {
  if (job?.poll) clearInterval(job.poll);
  job = { code, state: 'ready', poll: setInterval(pollOnce, 1500) };
  updateSendButtons();
}

async function pollOnce() {
  if (!job) return;
  try {
    const res = await fetch(`/api/jobs?code=${encodeURIComponent(job.code)}`);
    const data = await res.json();
    job.state = res.ok ? data.status : 'expired';
  } catch (_) { return; }
  if (job.state !== 'ready' || !$('send-status').textContent.startsWith('Sent')) {
    sendStatus(STATE_TEXT[job.state] || job.state);
  }
  if (FINISHED.has(job.state)) { clearInterval(job.poll); }
  updateSendButtons();
}

// ── Start ─────────────────────────────────────────────────────────────────────
(async function start() {
  info = await TT.loadInfo();
  // Hosted on a website rather than served by the station: design and export
  // only. The Send panel is hidden and the page explains how art gets printed.
  document.body.classList.toggle('no-station', !info.online);
  if (isTT() && !TT.rampIsPrintable(st.mapping, charset())) {
    st.mapping = TT.RAMPS.classic.chars.slice();
    st.ramp = 'classic';
  }
  syncControls();
  try { await document.fonts.load('12px "Remington Noiseless"'); } catch (_) {}
  rerender();
})();

// ── utils.js ──────────────────────────────────────────────────────────────────
// Pure helper functions extracted from ARTypingPage.js.
// Keeping these separate makes them independently testable and reusable.

// ── Constants ─────────────────────────────────────────────────────────────────
export const SCREEN_DPI     = 96;
export const RENDER_SCALE   = 2; // minimum; actual value set in ARTypingPage
export const MAX_CANVAS_PX  = 16384;
export const MAX_FILE_BYTES = 20 * 1024 * 1024; // 20 MB

export const ALLOWED_IMAGE_TYPES = new Set([
  'image/jpeg', 'image/jpg', 'image/png', 'image/gif',
  'image/webp', 'image/bmp', 'image/svg+xml', 'image/avif',
]);

export const BASE_MAPPING = [' ', '.', ':', 'I', 'V', 'Z', 'N', 'M'];

// ── Math helpers ──────────────────────────────────────────────────────────────
export const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export function posterize(gray, lvl, inv) {
  const t = inv ? gray : (255 - gray);
  return Math.min(lvl - 1, Math.floor(t / 256 * lvl));
}

export function applyBrightnessContrast(data, br, co) {
  const f = (259 * (co + 255)) / (255 * (259 - co));
  for (let i = 0; i < data.length; i += 4) {
    data[i]   = clamp(f * (data[i]   - 128) + 128 + br, 0, 255);
    data[i+1] = clamp(f * (data[i+1] - 128) + 128 + br, 0, 255);
    data[i+2] = clamp(f * (data[i+2] - 128) + 128 + br, 0, 255);
  }
}

// ── Run-length encoding ───────────────────────────────────────────────────────

/**
 * Encode a run of `count` identical non-space characters.
 * Width is always exactly `count` characters.
 * count 1-3: literal repetition
 * count 4+:  ch + sep + count + sep×(count-3-digits) + ch
 */
export function encodeRun(ch, count, sep) {
  if (count <= 3) return ch.repeat(count);
  // Exactly one character, or the label wouldn't fill `count` columns
  const s = firstChar(sep) || '-';
  const digits = String(count).length;
  const seps = count - 3 - digits;
  return ch + s + count + s.repeat(Math.max(0, seps)) + ch;
}

/**
 * Encode a run of `count` spaces with the number centered.
 * Width is always exactly `count` characters.
 * Degrades gracefully: tries both brackets, then right only, then number only.
 */
export function encodeSpaceRun(count, startSym, endSym, innerSym) {
  if (count === 0) return '';
  const s0   = startSym ?? '|';
  const s1   = endSym   ?? '|';
  const si   = innerSym ?? '-';
  const fill = si || ' ';
  const numStr = String(count);
  const digits = numStr.length;

  for (const [leftLen, rightLen] of [
    [s0 ? 1 : 0, s1 ? 1 : 0],
    [0,           s1 ? 1 : 0],
    [0,           0          ],
  ]) {
    const inner = count - leftLen - rightLen - digits;
    if (inner < 0) continue;
    const leftInner  = Math.floor(inner / 2);
    const rightInner = inner - leftInner;
    return (leftLen  ? s0 : '') +
      fill.repeat(leftInner) +
      numStr +
      fill.repeat(rightInner) +
      (rightLen ? s1 : '');
  }
  return numStr.slice(0, count).padEnd(count, fill);
}

/**
 * Apply run-length encoding to a line string (non-space chars only).
 * Spaces are never encoded.
 */
export function applyRunEncoding(line, sep) {
  if (!line) return line;
  // Walk code points, not UTF-16 units, so a character outside the BMP
  // (an emoji in the ramp) counts as one column
  const chars = Array.from(line);
  let result = '';
  let i = 0;
  while (i < chars.length) {
    const ch = chars[i];
    let j = i + 1;
    while (j < chars.length && chars[j] === ch) j++;
    const count = j - i;
    if (ch === ' ' || count < 4) {
      result += ch.repeat(count);
    } else {
      result += encodeRun(ch, count, sep);
    }
    i = j;
  }
  return result;
}

/**
 * First character (code point) of a value, or '' if there is none.
 * Every grid cell, mapping level and symbol occupies exactly one typed column,
 * so anything longer would push the rest of the row out of alignment.
 */
export function firstChar(v) {
  return typeof v === 'string' ? (Array.from(v)[0] ?? '') : '';
}

/**
 * Build one margin-to-margin display row: the single source of truth for the
 * preview, cell edits and the .txt export.
 *
 * Returns an array of { char, isSpace } with one entry per typed column,
 * starting at the left margin. isSpace marks empty-space count markers.
 *
 * Space runs are classified by the row's actual ink, not the image box:
 *   leading  = margin to the first typed character
 *   trailing = last typed character to the right margin
 *   inside   = between the first and last typed characters
 * Runs shorter than 2 are never counted.
 *
 * Counted when:
 *   leading  -- spOut, or spLead (the "first content line" start count)
 *   trailing -- spOut
 *   inside   -- spIn
 *
 * opts:
 *   fullCols  printable columns between the margins
 *   leftGap   whole columns from the left margin to the image's first column
 *   runEnc, runSep          letter run-length encoding
 *   fillChar                replacement for uncounted spaces ('' = none)
 *   spOut, spIn             count outside / inside runs on this row
 *   spLead                  count this row's leading run (first content line)
 *   spSt, spEn, spInn       start, end and inner marker symbols
 */
export function buildDisplayRow(gridRow, opts) {
  const {
    fullCols, leftGap, runEnc, runSep, fillChar,
    spOut, spIn, spLead, spSt, spEn, spInn,
  } = opts;
  const width = Math.max(fullCols, leftGap + gridRow.length);
  const raw = Array(width).fill(' ');
  gridRow.forEach((ch, i) => { raw[leftGap + i] = firstChar(ch) || ' '; });

  const chars = raw.slice();
  if (runEnc) {
    const enc = Array.from(applyRunEncoding(raw.join(''), runSep));
    for (let i = 0; i < width; i++) if (raw[i] !== ' ') chars[i] = enc[i] ?? raw[i];
  }

  const fill = firstChar(fillChar);
  const out = chars.map(ch => ({ char: ch === ' ' && fill ? fill : ch, isSpace: false }));
  if (!(spOut || spIn || spLead)) return out;

  const first = raw.findIndex(ch => ch !== ' ');
  if (first < 0) return out;
  let last = width - 1;
  while (raw[last] === ' ') last--;

  let i = 0;
  while (i < width) {
    if (raw[i] !== ' ') { i++; continue; }
    let j = i + 1;
    while (j < width && raw[j] === ' ') j++;
    const count = j - i;
    const counted = i < first ? (spOut || spLead)
                  : i > last  ? spOut
                  : spIn;
    if (count >= 2 && counted) {
      const marks = Array.from(encodeSpaceRun(
        count, firstChar(spSt), firstChar(spEn), firstChar(spInn)));
      for (let k = 0; k < count; k++) out[i + k] = { char: marks[k] ?? ' ', isSpace: true };
    }
    i = j;
  }
  return out;
}

/** Returns true if a grid row contains any non-space character. */
export function rowHasContent(row) {
  return row.some(ch => ch !== ' ');
}

// ── Input validation ──────────────────────────────────────────────────────────

/**
 * Sanitize a numeric value, clamping to [lo, hi].
 * Returns fallback if value is NaN, Infinity, or out of range.
 */
export function sanitizeNum(val, lo, hi, fallback) {
  const n = Number(val);
  if (!isFinite(n) || isNaN(n)) return fallback;
  return clamp(n, lo, hi);
}

/**
 * Validate paper configuration.
 * Returns an error string if invalid, null if valid.
 */
export function validatePaper(pw, ph, lm, rm, cpiV, lpiV) {
  const printable = pw - lm - rm;
  if (printable <= 0) return 'Left and right margins exceed paper width.';
  const maxDim = Math.floor(MAX_CANVAS_PX / (SCREEN_DPI * RENDER_SCALE));
  if (pw > maxDim) return `Paper width exceeds maximum (${maxDim}").`;
  if (ph > maxDim) return `Paper height exceeds maximum (${maxDim}").`;
  if (!cpiV || cpiV <= 0 || !isFinite(cpiV)) return 'CPI must be greater than 0.';
  if (!lpiV || lpiV <= 0 || !isFinite(lpiV)) return 'LPI must be greater than 0.';
  return null;
}

/**
 * Validate an uploaded file before reading it.
 * Returns an error string if invalid, null if valid.
 */
export function validateImageFile(file) {
  if (!file) return 'No file selected.';
  if (!ALLOWED_IMAGE_TYPES.has(file.type)) {
    return `Unsupported file type: ${file.type || 'unknown'}. Please upload a JPEG, PNG, WebP, or GIF.`;
  }
  if (file.size === 0) return 'The file is empty.';
  if (file.size > MAX_FILE_BYTES) {
    return `File is too large (${(file.size / 1024 / 1024).toFixed(1)} MB). Maximum is 20 MB.`;
  }
  return null;
}

/**
 * Sanitize and validate session data loaded from localStorage.
 * Returns cleaned session object or null if data is unrecoverable.
 */
export function sanitizeSession(saved, D) {
  if (!saved || typeof saved !== 'object') return null;
  try {
    const nums = {
      cpi:         [1,  20,  10],
      lpi:         [1,  12,  6],
      paperWidth:  [1,  30,  8.5],
      paperHeight: [1,  50,  11],
      leftMargin:  [0,  10,  0.75],
      rightMargin: [0,  10,  0.75],
      topSkipLines:[0,  30,  5],
      brightness:  [-100, 100, 0],
      contrast:    [-100, 100, 0],
      imgScale:    [0.05, 1,  1.0],
      rotation:    [-180, 180, 0],
      zoom:        [0.1, 3,   1],
    };
    const out = { ...saved };
    for (const [key, [lo, hi, fallback]] of Object.entries(nums)) {
      out[key] = sanitizeNum(saved[key], lo, hi, fallback);
    }
    for (const key of ['invert','alphaThresh','fillSpaces','runEncode',
                       'spaceFirstOnly','spaceOutside','spaceInside']) {
      out[key] = Boolean(saved[key]);
    }
    // eslint-disable-next-line no-control-regex
    const ctrlRe = /[\u0000-\u001f\u007f]/g;
    for (const key of ['fillChar','runSep','spaceStart','spaceEnd','spaceInner']) {
      out[key] = typeof saved[key] === 'string'
        ? firstChar(saved[key].replace(ctrlRe, ''))
        : (D?.[key] ?? '');
    }
    out.spaceColor = /^#[0-9a-fA-F]{6}$/.test(saved.spaceColor)
      ? saved.spaceColor : '#cc2200';
    out.mapping = Array.isArray(saved.mapping) && saved.mapping.length >= 2
      ? saved.mapping.map(ch => firstChar(ch) || ' ')
      : BASE_MAPPING.slice();
    out.gridChars = Array.isArray(saved.gridChars) &&
      saved.gridChars.every(r => Array.isArray(r))
      ? saved.gridChars : [];
    out.gridW = sanitizeNum(saved.gridW, 0, 9999, 0);
    out.gridH = sanitizeNum(saved.gridH, 0, 9999, 0);
    return out;
  } catch (_) {
    return null;
  }
}

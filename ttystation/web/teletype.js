// ── teletype.js ───────────────────────────────────────────────────────────────
// Teletype mode: the machine's character set, size presets, and the print-time
// estimate. The station sends its real limits from /api/info; DEFAULTS are used
// only if the page is opened without the station.

import { BASE_MAPPING } from './utils.js';

const LETTER_CHARS = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ';

// US TTY type box: letters, digits, figures-shift punctuation and space.
export const DEFAULTS = {
  charset: LETTER_CHARS + '0123456789' + `-?:$!&#'().,;/"` + ' ',
  max_cols: 72,
  max_lines: 80,
  max_seconds: 600,
  cr_fill: 1,
  chars_per_second: 45.45 / 7.42,  // 60 WPM: about 6 characters a second
  code_alphabet: 'ABCDEFGHJKMNPQRSTUVWXYZ23456789',
  code_length: 4,
};

export const SIZES = [
  { key: 'small',  label: 'Small',  cols: 24 },
  { key: 'medium', label: 'Medium', cols: 48 },
  { key: 'large',  label: 'Large',  cols: 72 },
];

// Light to dark. Letters and figures are separate shifts on the machine, and
// every switch between them costs one extra character of print time.
export const RAMPS = {
  classic: { label: 'ARTyping classic',      chars: BASE_MAPPING.slice() },
  figures: { label: 'Figures only (fastest)', chars: [' ', '.', ':', '-', '/', '?', '$', '#'] },
  letters: { label: 'Letters only (fastest)', chars: [' ', 'I', 'L', 'T', 'V', 'X', 'N', 'M'] },
};

/** Fetch the station's limits, falling back to DEFAULTS. */
export async function loadInfo() {
  try {
    const res = await fetch('/api/info');
    if (res.ok) return { ...DEFAULTS, ...(await res.json()), online: true };
  } catch (_) { /* opened without the station */ }
  return { ...DEFAULTS, online: false };
}

/**
 * The limits for one code: the station registers them with the code (its own
 * settings, or an operator's long print). Null if the code is not known.
 */
export async function loadCodeInfo(code) {
  try {
    const res = await fetch(`/api/info?code=${encodeURIComponent(code)}`);
    if (res.ok) return { ...DEFAULTS, ...(await res.json()), online: true };
  } catch (_) { /* offline: keep what we have */ }
  return null;
}

/** The character as the machine would print it, or '' if it has none. */
export function toTeletypeChar(ch, charset) {
  const up = (ch || '').toUpperCase();
  return up.length === 1 && charset.includes(up) ? up : '';
}

/** True if every character of the ramp is printable. */
export function rampIsPrintable(mapping, charset) {
  return mapping.every(ch => toTeletypeChar(ch, charset) === ch);
}

/**
 * Text lines to send: each grid row placed `leftGap` columns from the margin,
 * trailing spaces trimmed, blank rows removed from the top and bottom.
 */
export function artLines(grid, leftGap = 0) {
  const pad = ' '.repeat(Math.max(0, leftGap));
  const lines = grid.map(row => (pad + row.join('')).replace(/ +$/, ''));
  while (lines.length && !lines[0]) lines.shift();
  while (lines.length && !lines[lines.length - 1]) lines.pop();
  return lines;
}

/**
 * Codes the machine receives, as ttystation's BaudotCodec counts them: every
 * character, a LTRS or FIGS code whenever the shift changes, and CR, LF plus
 * crFill LTRS codes at the end of each line. Space prints in either shift.
 */
export function printCodes(lines, crFill = 1) {
  let codes = 0;
  let shift = null;
  for (const line of lines) {
    for (const ch of line) {
      if (ch !== ' ') {
        const want = LETTER_CHARS.includes(ch) ? 'L' : 'F';
        if (shift !== want) { codes++; shift = want; }
      }
      codes++;
    }
    codes += 2 + crFill;
    if (crFill > 0) shift = 'L';
  }
  return codes;
}

export function printSeconds(lines, info) {
  return printCodes(lines, info.cr_fill) / info.chars_per_second;
}

export function formatDuration(seconds) {
  if (seconds < 60) return `${Math.max(1, Math.round(seconds))} s`;
  const m = Math.floor(seconds / 60), s = Math.round(seconds % 60);
  return s ? `${m} min ${s} s` : `${m} min`;
}

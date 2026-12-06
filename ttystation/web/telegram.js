// Send a Telegram: to a Teletype station, by its telex number.
// The exchange (POST /api/telex) types the preview, so the page shows exactly
// what the station will print; it also checks the words and the limits.

const API = '/api/telex';
const $ = (id) => document.getElementById(id);

const form = $('form');
const fields = { number: $('number'), to: $('to'), text: $('text'), sender: $('sender') };
const code = $('code');
const codeBox = $('code-box');
const send = $('send');
const problem = $('problem');
const preview = $('preview');
const stationNote = $('station');
const count = $('count');

let station = null;      // {number, name, place, max_words} once looked up
let previewOk = false;
let lookupTimer = 0;
let previewTimer = 0;
let lookupSeq = 0;
let previewSeq = 0;
let statusTimer = 0;

async function call(payload) {
  const response = await fetch(API, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  let data = {};
  try { data = await response.json(); } catch { /* not JSON */ }
  if (!response.ok) throw new Error(data.error || `The exchange answered ${response.status}.`);
  return data;
}

const digits = (value) => value.replace(/[\s-]/g, '');
const showNumber = (n) => (n.length === 7 ? `${n.slice(0, 3)} ${n.slice(3)}` : n);

function setProblem(text) {
  problem.textContent = text || '';
  problem.hidden = !text;
}

const needsCode = () => station && station.access === 'code';
const codeValue = () => code.value.toUpperCase().replace(/[^A-Z0-9]/g, '');

function updateSend() {
  const codeOk = !needsCode() || codeValue().length === 4;
  send.disabled = !(station && previewOk && codeOk && fields.text.value.trim());
}

function note(text, kind) {
  stationNote.textContent = text;
  stationNote.className = `tg-note${kind ? ` tg-note--${kind}` : ''}`;
}

async function lookUp() {
  const number = digits(fields.number.value);
  station = null;
  previewOk = false;
  codeBox.hidden = true;
  updateSend();
  if (!/^\d{7}$/.test(number)) {
    note(number ? 'A telex number is 7 figures, e.g. 910 4271.' : '', number ? 'bad' : '');
    preview.textContent = '';
    return;
  }
  const seq = ++lookupSeq;
  note('Looking up the station...');
  try {
    const found = await call({ action: 'telegram_station', number });
    if (seq !== lookupSeq) return;
    station = found;
    note(`${found.name}${found.place ? `, ${found.place}` : ''}`, 'ok');
    codeBox.hidden = !needsCode();
    schedulePreview(0);
  } catch (err) {
    if (seq !== lookupSeq) return;
    note(err.message, 'bad');
    preview.textContent = '';
  }
}

function payload(action) {
  return {
    action,
    number: station.number,
    to: fields.to.value,
    text: fields.text.value,
    sender: fields.sender.value,
    code: needsCode() ? codeValue() : '',
  };
}

async function updatePreview() {
  if (!station) return;
  const seq = ++previewSeq;
  try {
    const result = await call(payload('telegram_preview'));
    if (seq !== previewSeq) return;
    preview.textContent = result.lines.join('\n');
    const max = station.max_words;
    count.textContent = `${result.words} of ${max} words`;
    count.className = `tg-count${result.words > max ? ' tg-count--over' : ''}`;
    previewOk = !result.problem;
    setProblem(fields.text.value.trim() ? result.problem : '');
  } catch (err) {
    if (seq !== previewSeq) return;
    previewOk = false;
    setProblem(err.message);
  }
  updateSend();
}

function schedulePreview(delay = 600) {
  clearTimeout(previewTimer);
  previewOk = false;
  updateSend();
  previewTimer = setTimeout(updatePreview, delay);
}

fields.number.addEventListener('input', () => {
  clearTimeout(lookupTimer);
  lookupTimer = setTimeout(lookUp, 500);
});
code.addEventListener('input', () => {
  code.value = codeValue();
  updateSend();
});
for (const name of ['to', 'text', 'sender']) {
  fields[name].addEventListener('input', () => schedulePreview());
}

// ── Sending, and the receipt ────────────────────────────────────────────────

const PAPER_NOTE = $('paper-note').textContent;

const STATES = {
  waiting: 'Waiting at the exchange. It prints when the station’s Teletype is free.',
  held: 'Received. The station’s operator reads web telegrams before they print.',
  printed: 'Printed',
  declined: 'The station did not print this telegram.',
};

function describe(status) {
  if (status.state === 'printed') {
    const when = new Date(status.at * 1000);
    return `Printed at ${status.name} on ${when.toLocaleString()}.`;
  }
  return STATES[status.state] || status.state;
}

function showReceipt(ref, name) {
  const link = `${location.origin}${location.pathname}?ref=${ref}`;
  $('ref').textContent = `${ref.slice(0, 4)}-${ref.slice(4)}`;
  $('ref-link').textContent = link;
  $('ref-link').href = link;
  $('state').textContent = name ? `Sent to ${name}. ${STATES.waiting}` : 'Checking...';
  $('receipt').hidden = false;
  form.hidden = true;
  watch(ref);
}

// The receipt shows the telegram as it was sent: after a reload, from the
// receipt link, or for a reply sent from a delivery page.
function showSent(status) {
  if (!status.lines || !status.lines.length) return;
  preview.textContent = status.lines.join('\n');
  $('paper-note').textContent = status.reply_to
    ? `Your reply to telegram ${status.reply_to}, as the Teletype types it.`
    : 'Your telegram, as the Teletype types it.';
}

async function watch(ref) {
  clearTimeout(statusTimer);
  try {
    const status = await call({ action: 'telegram_status', ref });
    $('state').textContent = describe(status);
    showSent(status);
    if (status.state === 'printed' || status.state === 'declined') return;
  } catch (err) {
    $('state').textContent = err.message;
    return;
  }
  statusTimer = setTimeout(() => watch(ref), 15000);
}

form.addEventListener('submit', async (event) => {
  event.preventDefault();
  if (send.disabled) return;
  send.disabled = true;
  setProblem('');
  try {
    const sent = await call(payload('telegram'));
    history.replaceState(null, '', `?ref=${sent.ref}`);
    showReceipt(sent.ref, sent.name);
  } catch (err) {
    setProblem(err.message);
    updateSend();
  }
});

$('another').addEventListener('click', () => {
  clearTimeout(statusTimer);
  $('receipt').hidden = true;
  form.hidden = false;
  preview.textContent = '';
  $('paper-note').textContent = PAPER_NOTE;
  fields.text.value = '';
  code.value = '';
  history.replaceState(null, '', station ? `?to=${station.number}` : location.pathname);
  schedulePreview(0);
});

// ── Start: ?to=9104271 fills in the number; ?ref= shows a receipt ───────────

const params = new URLSearchParams(location.search);
const ref = (params.get('ref') || '').toUpperCase().replace(/[^A-Z0-9]/g, '');
if (ref.length === 8) {
  showReceipt(ref, '');
} else if (params.get('to')) {
  fields.number.value = showNumber(digits(params.get('to')));
  lookUp();
}

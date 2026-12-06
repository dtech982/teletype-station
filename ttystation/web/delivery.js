// A Telegram: one typed at a Teletype station and shared, read here with the
// delivery code typed under it. It can be answered once; the reply prints at
// the station it came from.

const API = '/api/telex';
const $ = (id) => document.getElementById(id);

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

const clean = (value) => value.toUpperCase().replace(/[^A-Z0-9]/g, '');
const show = (code) => (code.length > 4 ? `${code.slice(0, 4)}-${code.slice(4)}` : code);
const showNumber = (n) => (n.length === 7 ? `${n.slice(0, 3)} ${n.slice(3)}` : n);

function setProblem(el, text) {
  el.textContent = text || '';
  el.hidden = !text;
}

let telegram = null;   // as the exchange gave it

// ── Reading ─────────────────────────────────────────────────────────────────

const lookup = $('lookup');
const codeInput = $('code');

codeInput.addEventListener('input', () => {
  codeInput.value = show(clean(codeInput.value).slice(0, 8));
});

lookup.addEventListener('submit', (event) => {
  event.preventDefault();
  openTelegram(clean(codeInput.value));
});

async function openTelegram(code) {
  if (code.length !== 8) {
    setProblem($('lookup-problem'), 'A delivery code is 8 letters and figures, e.g. K7Q4-MX2P.');
    return;
  }
  setProblem($('lookup-problem'), '');
  $('read').disabled = true;
  try {
    telegram = await call({ action: 'shared', code });
  } catch (err) {
    setProblem($('lookup-problem'), err.message);
    $('read').disabled = false;
    return;
  }
  history.replaceState(null, '', `?code=${telegram.code}`);
  lookup.hidden = true;
  showTelegram();
}

function showTelegram() {
  const typed = $('typed');
  typed.textContent = telegram.lines.join('\n');
  // Courier is 0.6 em wide: fit the longest line to the paper.
  const cols = Math.max(40, ...telegram.lines.map((line) => line.length));
  typed.style.setProperty('--cols-em', String(cols * 0.6 + 0.4));
  const from = `${telegram.name}${telegram.place ? `, ${telegram.place}` : ''}`;
  const when = new Date(telegram.shared * 1000).toLocaleDateString();
  $('about').textContent = `Typed at ${from} (telex ${showNumber(telegram.number)}) on ${when}.` +
    (telegram.telegram ? ` Telegram ${telegram.telegram}.` : '');
  $('delivered').hidden = false;
  document.title = `A Telegram from ${telegram.name} · Teletype Station`;

  if (telegram.can_reply) {
    $('to').value = telegram.sender || '';
    $('reply').hidden = false;
    updateSend();
  } else {
    $('no-reply').textContent = telegram.replied
      ? 'This telegram has been answered.'
      : 'The station that sent this telegram does not take replies.';
    $('no-reply').hidden = false;
  }
}

// ── Sharing the page ────────────────────────────────────────────────────────

$('share').addEventListener('click', async () => {
  const url = `${location.origin}${location.pathname}?code=${telegram.code}`;
  const title = `A telegram from ${telegram.name}`;
  if (navigator.share) {
    try { await navigator.share({ title, url }); return; } catch { /* closed, or refused */ }
  }
  try {
    await navigator.clipboard.writeText(url);
    $('shared-note').textContent = 'Link copied.';
  } catch {
    $('shared-note').textContent = url;
  }
});

// ── The one reply ───────────────────────────────────────────────────────────

const fields = { to: $('to'), text: $('text'), sender: $('sender') };
const send = $('send');

// Roughly as the station counts: each period is the word STOP.
const words = () => `${fields.text.value.replace(/\./g, ' STOP ')} ${fields.sender.value}`
  .split(/\s+/).filter(Boolean).length;

function updateSend() {
  const n = words();
  const max = telegram.max_words;
  $('count').textContent = `${n} of ${max} words`;
  $('count').className = `tg-count${n > max ? ' tg-count--over' : ''}`;
  send.disabled = !fields.text.value.trim() || n > max;
}

for (const field of Object.values(fields)) field.addEventListener('input', updateSend);

$('reply').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (send.disabled) return;
  send.disabled = true;
  setProblem($('problem'), '');
  try {
    const sent = await call({
      action: 'reply',
      code: telegram.code,
      to: fields.to.value,
      text: fields.text.value,
      sender: fields.sender.value,
    });
    const link = `${location.origin}/telegram?ref=${sent.ref}`;
    $('ref').textContent = show(sent.ref);
    $('ref-link').textContent = link;
    $('ref-link').href = link;
    $('reply').hidden = true;
    $('receipt').hidden = false;
  } catch (err) {
    setProblem($('problem'), err.message);
    updateSend();
  }
});

// ── Start: ?code=K7Q4MX2P opens the telegram ────────────────────────────────

const given = clean(new URLSearchParams(location.search).get('code') || '');
if (given) {
  codeInput.value = show(given.slice(0, 8));
  openTelegram(given);
}

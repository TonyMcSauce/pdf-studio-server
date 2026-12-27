// When the browser hangs up mid-job (the person pressed Cancel), the server stops the job
// at once instead of letting it run on, and stays ready for the next request.
const test = require('node:test');
const assert = require('node:assert');
const { spawn, execFileSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const PORT = 38418;
const BASE = `http://127.0.0.1:${PORT}`;
let server, pdf, fontPdf, temp, log = '';

test.before(async () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'cancel-'));
  pdf = path.join(dir, 'big.pdf');
  // Many pages of text, so finding every line takes long enough to be cancelled part way
  execFileSync('python3', ['-c', `
import pymupdf, sys
d = pymupdf.open()
for n in range(400):
    p = d.new_page()
    for y in range(60, 780, 14):
        p.insert_text((40, y), f'Line {y} on page {n} with enough words to make the work real', fontsize=9, fontname='helv')
d.save(sys.argv[1])
`, pdf]);
  fontPdf = path.join(dir, 'font.pdf');
  // A font that is in the file whole is written to disk while the job runs
  execFileSync('python3', ['-c', `
import pymupdf, sys
d = pymupdf.open()
for n in range(150):
    p = d.new_page()
    for y in range(60, 780, 14):
        p.insert_text((40, y), f'Line {y} on page {n} with enough words to make the work real', fontsize=9, fontname='cal', fontfile='/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf')
d.save(sys.argv[1], garbage=3)
`, fontPdf]);
  temp = path.join(dir, 'temp');
  fs.mkdirSync(temp);
  server = spawn('node', [path.join(__dirname, '..', 'server.js')], { env: { ...process.env, PORT: String(PORT), API_KEY: '', TMPDIR: temp }, stdio: ['ignore', 'pipe', 'pipe'] });
  server.stdout.on('data', d => { log += d; });
  for (let i = 0; i < 50; i++) {
    try { await fetch(`${BASE}/ping`); return; } catch (_) { await new Promise(r => setTimeout(r, 100)); }
  }
  throw new Error('server did not start');
});
test.after(() => { if (server) server.kill(); });

const jobsRunning = () => {
  try { return execFileSync('pgrep', ['-f', 'convert.py edit-lines'], { encoding: 'utf8' }).trim().split('\n').filter(Boolean).length; }
  catch (_) { return 0; }                                           // pgrep exits 1 when nothing matches
};

test('a cancelled request stops its job and the server keeps working', async () => {
  const form = new FormData();
  form.append('file', new Blob([fs.readFileSync(pdf)], { type: 'application/pdf' }), 'big.pdf');
  const ctrl = new AbortController();
  const req = fetch(`${BASE}/edit-pdf/lines`, { method: 'POST', body: form, signal: ctrl.signal }).catch(e => e);

  // Wait until the job has really started, then hang up like the Cancel button does
  for (let i = 0; i < 100 && !jobsRunning(); i++) await new Promise(r => setTimeout(r, 50));
  assert.ok(jobsRunning() > 0, 'the job should be running before we cancel');
  ctrl.abort();                                                     // the headers are already in (the server streams), so this drops the body
  await req;

  for (let i = 0; i < 40 && jobsRunning(); i++) await new Promise(r => setTimeout(r, 50));
  assert.strictEqual(jobsRunning(), 0, 'the job should stop as soon as the browser leaves');
  for (let i = 0; i < 40 && !/\[cancel\]/.test(log); i++) await new Promise(r => setTimeout(r, 50));   // the log line arrives through a pipe
  assert.match(log, /\[cancel\]/);

  const ping = await (await fetch(`${BASE}/ping`)).json();
  assert.strictEqual(ping.ok, true);
});

test('a cancelled job leaves no temporary files behind', async () => {
  const form = new FormData();
  form.append('file', new Blob([fs.readFileSync(fontPdf)], { type: 'application/pdf' }), 'font.pdf');
  const ctrl = new AbortController();
  const req = fetch(`${BASE}/edit-pdf/lines`, { method: 'POST', body: form, signal: ctrl.signal }).catch(e => e);
  const files = () => fs.readdirSync(temp, { recursive: true }).map(String);
  for (let i = 0; i < 200 && !files().some(f => f.endsWith('.ttf')); i++) await new Promise(r => setTimeout(r, 25));
  assert.ok(files().some(f => f.endsWith('.ttf')), 'the job should have written its font before we cancel');
  ctrl.abort();
  await req;
  for (let i = 0; i < 40 && (jobsRunning() || files().length); i++) await new Promise(r => setTimeout(r, 50));
  assert.deepStrictEqual(files(), []);
});

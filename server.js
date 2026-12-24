'use strict';
const express     = require('express');
const multer      = require('multer');
const { execFile } = require('child_process');
const { friendlyError, logFailure } = require('./friendly-error');
const fs          = require('fs');
const path        = require('path');
const os          = require('os');

const app    = express();
const upload = multer({ storage: multer.memoryStorage(), limits: { fileSize: 100 * 1024 * 1024 } });
// Marks what goes wrong while the file arrives, so the error handler at the end can explain it
const receiveFile = (req, res, next) => upload.single('file')(req, res, err => {
  if (err) err.duringUpload = true;
  next(err);
});

// ── CORS — set manually on EVERY response ──────────────────────────────────
// Render's proxy strips cors() middleware headers on error responses (502 etc).
// Hardcoding headers in a global middleware is the only reliable fix.
const ALLOWED_ORIGINS = [
  'https://tonymcsauce.github.io',
  'http://localhost:3000',
  'http://localhost:5500',
  'http://127.0.0.1:5500',
];

function setCors(req, res) {
  const origin  = req.headers.origin;
  const allowed = !origin || ALLOWED_ORIGINS.includes(origin);
  res.set('Access-Control-Allow-Origin',   allowed ? (origin || '*') : 'null');
  res.set('Access-Control-Allow-Methods',  'GET, POST, OPTIONS');
  res.set('Access-Control-Allow-Headers',  'Content-Type, Accept, X-Requested-With, X-API-Key');
  res.set('Access-Control-Expose-Headers', 'Content-Disposition');
  res.set('Vary', 'Origin');
}

app.options('*', (req, res) => {
  setCors(req, res);
  res.set('Access-Control-Max-Age', '86400');
  res.sendStatus(200);
});

app.use((req, res, next) => { setCors(req, res); next(); });
app.use(express.json());

// ── OPTIONAL SHARED-SECRET GATE ─────────────────────────────────────────────
// Honesty about what this is and isn't: this is NOT real authentication.
// It ships in the frontend's script.js, so anyone who opens dev tools and
// reads the source can find it. What it DOES do is stop the casual,
// automated abuse that shows up the moment a URL is discoverable — bots
// scanning for open endpoints, scripts hammering /convert. If this server
// ever handles documents on behalf of other real people (not just you),
// this needs to be replaced with per-user tokens issued after a real login,
// not a constant baked into client-side code.
//
// To enable: set API_KEY in Render's environment variables, then set the
// same value as API_KEY in the frontend's script.js. Leave both unset to
// disable this check entirely (useful for local testing).
const API_KEY = process.env.API_KEY || null;
function checkApiKey(req, res, next) {
  if (!API_KEY) return next(); // disabled — no key configured
  const provided = req.get('X-API-Key');
  if (provided !== API_KEY) {
    return res.status(401).json({ ok: false, error: 'This page could not be verified by the server. Please refresh it and try again.' });
  }
  next();
}

// ── RATE LIMITING ────────────────────────────────────────────────────────
// Basic in-memory sliding-window limiter, per client IP. Honest caveats:
// state lives in process memory, so it resets on every deploy/restart, and
// won't be shared across multiple server instances if this ever scales
// beyond one. For a single free-tier Render instance this is a real and
// useful backstop against one bad actor burning your compute quota — just
// not a substitute for a proper limiter (e.g. Redis-backed) at real scale.
const RATE_LIMIT_WINDOW_MS = 60 * 1000; // 1 minute
const RATE_LIMIT_MAX       = 20;        // max requests per window per IP
const hits = new Map(); // ip -> [timestamps]

function rateLimit(req, res, next) {
  const ip  = req.headers['x-forwarded-for']?.split(',')[0].trim() || req.socket.remoteAddress || 'unknown';
  const now = Date.now();
  const arr = (hits.get(ip) || []).filter(t => now - t < RATE_LIMIT_WINDOW_MS);
  arr.push(now);
  hits.set(ip, arr);

  if (arr.length > RATE_LIMIT_MAX) {
    return res.status(429).json({ ok: false, error: 'That was a lot of requests in a short time. Please wait a minute, then try again.' });
  }
  next();
}

setInterval(() => {
  const now = Date.now();
  for (const [ip, arr] of hits) {
    const fresh = arr.filter(t => now - t < RATE_LIMIT_WINDOW_MS);
    if (fresh.length) hits.set(ip, fresh); else hits.delete(ip);
  }
}, RATE_LIMIT_WINDOW_MS).unref();

// ── Helpers ───────────────────────────────────────────────────────────────
function cleanup(dir) {
  try { fs.rmSync(dir, { recursive: true, force: true }); } catch (_) {}
}

// When the browser hangs up before the answer is sent (the person pressed Cancel, or closed the
// tab), stop the job straight away. Otherwise it keeps running for minutes on a small machine
// and slows down the next person. Set job.child to the process once it has started.
function abandonGuard(res, heartbeat, tmpDir) {
  const job = { child: null };
  res.on('close', () => {
    clearInterval(heartbeat);
    if (res.writableEnded) { cleanup(tmpDir); return; }             // the answer was sent: nothing to stop
    if (job.child && job.child.exitCode === null) job.child.kill('SIGKILL');
    cleanup(tmpDir);
    console.log('[cancel] the browser left, so the job was stopped');
  });
  return job;
}

// Ends a job that went wrong: the detail goes to the log, the person gets a plain message.
// `secrets` are passwords that must never reach the log.
function failJob(res, mode, stderr, err, secrets) {
  logFailure(mode, stderr, err, secrets);
  res.end(JSON.stringify({ ok: false, error: friendlyError(stderr, err, mode) }));
}

// Passwords go to convert.py through stdin. As arguments, anyone on the machine could see them in the
// process list, and Node would repeat them in its error message.
function sendSecrets(child, secrets) {
  child.stdin?.on('error', () => {});                               // it ended before reading them: its exit code tells the story
  child.stdin?.end(JSON.stringify(secrets));
}

const MIME = {
  docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  pptx: 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
};

// ── Streaming converter ───────────────────────────────────────────────────
// Render free tier kills idle connections after ~25s.
// Fix: open a chunked stream immediately and send a space byte every 5s
// while Python converts. This keeps Render's proxy from issuing a 502.
// Response is a single JSON object at the end containing base64 file data.
function convertWithKeepAlive(req, res, type, ext) {
  if (!req.file) {
    return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  }
  if (req.file.mimetype !== 'application/pdf') {
    return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });
  }

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), `pdf${type}-`));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, `output.${ext}`);

  console.log(`[${type}] ${req.file.originalname} (${(req.file.size / 1024).toFixed(1)} KB)`);
  fs.writeFileSync(inFile, req.file.buffer);

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();

  const heartbeat = setInterval(() => {
    try { res.write(' '); } catch (_) { clearInterval(heartbeat); }
  }, 5000);

  // SECURITY: execFile with an argv array — never a shell string. `type`
  // is always one of 'word'/'excel'/'pptx' (chosen by our own route, never
  // user input), and inFile/outFile are paths we generated ourselves, but
  // execFile is the correct tool regardless: no shell is invoked at all,
  // so there is nothing here for a shell metacharacter to exploit.
  const scriptPath = path.join(__dirname, 'convert.py');
  console.log(`[exec] python3 ${scriptPath} ${type} ${inFile} ${outFile}`);

  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', [scriptPath, type, inFile, outFile], { timeout: 180000, maxBuffer: 10 * 1024 * 1024 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (stdout) console.log(`[stdout] ${stdout}`);
    if (stderr && !err) console.log(`[stderr] ${stderr}`);          // a failure is logged by failJob

    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, type, stderr, err);
      return;
    }

    try {
      const fileBytes = fs.readFileSync(outFile);
      const rawName   = Buffer.from(req.file.originalname, 'latin1').toString('utf8');
      const safeName  = rawName.replace(/\.pdf$/i, `.${ext}`);
      cleanup(tmpDir);

      const payload = JSON.stringify({
        ok:       true,
        filename: safeName,
        mime:     MIME[ext],
        data:     fileBytes.toString('base64'),
      });
      res.end(payload);
      console.log(`[done] ${safeName} (${(fileBytes.length / 1024).toFixed(1)} KB)`);
    } catch (readErr) {
      cleanup(tmpDir);
      failJob(res, type, '', readErr);
    }
  });
}

// ── Routes ────────────────────────────────────────────────────────────────
app.get('/', (req, res) => {
  res.json({ status: 'ok', service: 'PDF Studio Server', version: '3.1.0' });
});

app.get('/ping', (req, res) => {
  res.json({ ok: true, ts: Date.now() });
});

app.post('/convert/word',  checkApiKey, rateLimit, receiveFile, (req, res) => {
  convertWithKeepAlive(req, res, 'word', 'docx');
});

app.post('/convert/excel', checkApiKey, rateLimit, receiveFile, (req, res) => {
  convertWithKeepAlive(req, res, 'excel', 'xlsx');
});

app.post('/convert/pptx', checkApiKey, rateLimit, receiveFile, (req, res) => {
  convertWithKeepAlive(req, res, 'pptx', 'pptx');
});

// ── Encrypt PDF (add password) ─────────────────────────────────────────────
app.post('/encrypt', checkApiKey, rateLimit, receiveFile, (req, res) => {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  const userPwd  = (req.body.userPassword  || '').trim();
  const ownerPwd = (req.body.ownerPassword || '').trim() || userPwd;   // never empty: an empty owner password would open the file for anyone
  if (!userPwd) return res.status(400).json({ ok: false, error: 'Please enter a password first.' });

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfenc-'));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, 'encrypted.pdf');
  fs.writeFileSync(inFile, req.file.buffer);

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();

  const heartbeat = setInterval(() => {
    try { res.write(' '); } catch (_) { clearInterval(heartbeat); }
  }, 5000);

  // SECURITY: execFile with an argv array, so no shell is involved, and the passwords go through
  // stdin (see sendSecrets), so they are not on the command line either.
  const scriptPath = path.join(__dirname, 'convert.py');

  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', [scriptPath, 'encrypt', inFile, outFile], { timeout: 60000 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, 'encrypt', stderr, err, [userPwd, ownerPwd]);
      return;
    }
    try {
      const fileBytes = fs.readFileSync(outFile);
      cleanup(tmpDir);
      res.end(JSON.stringify({ ok: true, data: fileBytes.toString('base64'), filename: 'protected.pdf', mime: 'application/pdf' }));
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, 'encrypt', '', e, [userPwd, ownerPwd]);
    }
  });
  sendSecrets(guard.child, { user: userPwd, owner: ownerPwd });
});

// ── Decrypt PDF (remove password) ───────────────────────────────────────────
app.post('/decrypt', checkApiKey, rateLimit, receiveFile, (req, res) => {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  // Try the password exactly as typed first (it may really start or end with a space), then without edge spaces
  // (files protected through PDF Studio were saved that way).
  const typedPwd = String(req.body.password || '');
  const candidates = typedPwd !== typedPwd.trim() ? [typedPwd, typedPwd.trim()] : [typedPwd];

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfdec-'));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, 'decrypted.pdf');
  fs.writeFileSync(inFile, req.file.buffer);

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();

  const heartbeat = setInterval(() => {
    try { res.write(' '); } catch (_) { clearInterval(heartbeat); }
  }, 5000);

  // Same as /encrypt: no shell, and the password goes through stdin.
  const scriptPath = path.join(__dirname, 'convert.py');

  const guard = abandonGuard(res, heartbeat, tmpDir);
  const tryDecrypt = (i) => {
    guard.child = execFile('python3', [scriptPath, 'decrypt', inFile, outFile], { timeout: 60000 }, (err, stdout, stderr) => {
    const failed = err || !fs.existsSync(outFile);
    if (failed && friendlyError(stderr, err, 'decrypt') === 'Incorrect password.' && i + 1 < candidates.length) return tryDecrypt(i + 1);
    clearInterval(heartbeat);
    if (failed) {
      cleanup(tmpDir);
      failJob(res, 'decrypt', stderr, err, candidates);
      return;
    }
    try {
      const fileBytes = fs.readFileSync(outFile);
      cleanup(tmpDir);
      res.end(JSON.stringify({ ok: true, data: fileBytes.toString('base64'), filename: 'unlocked.pdf', mime: 'application/pdf' }));
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, 'decrypt', '', e, candidates);
    }
  });
    sendSecrets(guard.child, { password: candidates[i] });
  };
  tryDecrypt(0);
});

// ── Extract text spans (Edit Text — step 1: find what's clickable) ─────────
app.post('/edit-text/extract', checkApiKey, rateLimit, receiveFile, (req, res) => {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfextract-'));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, 'spans.json');
  fs.writeFileSync(inFile, req.file.buffer);

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();
  const heartbeat = setInterval(() => { try { res.write(' '); } catch (_) { clearInterval(heartbeat); } }, 5000);

  const scriptPath = path.join(__dirname, 'convert.py');
  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', [scriptPath, 'extract-text', inFile, outFile], { timeout: 60000 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, 'extract-text', stderr, err);
      return;
    }
    try {
      const spansJson = fs.readFileSync(outFile, 'utf-8');
      cleanup(tmpDir);
      // spansJson is already a JSON object ({"pages":[...]}) — splice it
      // straight into the response rather than double-encoding it as a string.
      res.end(`{"ok":true,"result":${spansJson}}`);
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, 'extract-text', '', e);
    }
  });
});

// ── Apply text edits (Edit Text — step 2: genuinely remove old text, draw new) ──
app.post('/edit-text/apply', checkApiKey, rateLimit, receiveFile, (req, res) => {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  let edits;
  try { edits = JSON.parse(req.body.edits || '[]'); }
  catch (_) { return res.status(400).json({ ok: false, error: 'Your changes did not arrive in one piece. Please try again.' }); }

  const tmpDir    = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfedit-'));
  const inFile    = path.join(tmpDir, 'input.pdf');
  const outFile   = path.join(tmpDir, 'output.pdf');
  const editsFile = path.join(tmpDir, 'edits.json');
  fs.writeFileSync(inFile, req.file.buffer);
  fs.writeFileSync(editsFile, JSON.stringify(edits));

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();
  const heartbeat = setInterval(() => { try { res.write(' '); } catch (_) { clearInterval(heartbeat); } }, 5000);

  const scriptPath = path.join(__dirname, 'convert.py');
  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', [scriptPath, 'apply-text-edits', inFile, outFile, editsFile], { timeout: 120000 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, 'apply-text-edits', stderr, err);
      return;
    }
    try {
      const fileBytes = fs.readFileSync(outFile);
      cleanup(tmpDir);
      res.end(JSON.stringify({ ok: true, data: fileBytes.toString('base64'), filename: 'edited.pdf', mime: 'application/pdf' }));
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, 'apply-text-edits', '', e);
    }
  });
});

// ── Redact (TRUE removal, not a painted box — see convert.py's redact_apply) ──
app.post('/redact/apply', checkApiKey, rateLimit, receiveFile, (req, res) => {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  let redactions;
  try { redactions = JSON.parse(req.body.redactions || '[]'); }
  catch (_) { return res.status(400).json({ ok: false, error: 'Your changes did not arrive in one piece. Please try again.' }); }

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfredact-'));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, 'output.pdf');
  const redFile = path.join(tmpDir, 'redactions.json');
  fs.writeFileSync(inFile, req.file.buffer);
  fs.writeFileSync(redFile, JSON.stringify(redactions));

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();
  const heartbeat = setInterval(() => { try { res.write(' '); } catch (_) { clearInterval(heartbeat); } }, 5000);

  const scriptPath = path.join(__dirname, 'convert.py');
  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', [scriptPath, 'redact', inFile, outFile, redFile], { timeout: 120000 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, 'redact', stderr, err);
      return;
    }
    try {
      const fileBytes = fs.readFileSync(outFile);
      cleanup(tmpDir);
      res.end(JSON.stringify({ ok: true, data: fileBytes.toString('base64'), filename: 'redacted.pdf', mime: 'application/pdf' }));
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, 'redact', '', e);
    }
  });
});

// ── Edit PDF (the workspace): find editable lines, then apply edits and redactions ──
// One helper for both routes. `mode` is 'edit-lines' or 'edit-apply', chosen by our own route, never by the caller.
function runEditJob(req, res, mode) {
  if (!req.file) return res.status(400).json({ ok: false, error: 'No file arrived. Please choose a PDF and try again.' });
  if (req.file.mimetype !== 'application/pdf') return res.status(400).json({ ok: false, error: 'This only works with PDF files. Please choose a PDF.' });

  const apply = mode === 'edit-apply';
  let job = null;
  if (apply) {
    try {
      const edits = JSON.parse(req.body.edits || '[]'), redactions = JSON.parse(req.body.redactions || '[]');
      if (!Array.isArray(edits) || !Array.isArray(redactions)) throw new Error('not lists');
      job = { edits, redactions };
    } catch (_) { return res.status(400).json({ ok: false, error: 'Your changes did not arrive in one piece. Please try again.' }); }
  }

  const tmpDir  = fs.mkdtempSync(path.join(os.tmpdir(), 'pdfeditjob-'));
  const inFile  = path.join(tmpDir, 'input.pdf');
  const outFile = path.join(tmpDir, apply ? 'output.pdf' : 'lines.json');
  fs.writeFileSync(inFile, req.file.buffer);
  const args = [path.join(__dirname, 'convert.py'), mode, inFile, outFile];
  if (apply) { const jobFile = path.join(tmpDir, 'job.json'); fs.writeFileSync(jobFile, JSON.stringify(job)); args.push(jobFile); }

  res.setHeader('Content-Type', 'application/json; charset=utf-8');
  res.setHeader('Transfer-Encoding', 'chunked');
  res.setHeader('X-Accel-Buffering', 'no');
  res.setHeader('Cache-Control', 'no-cache');
  res.flushHeaders();
  const heartbeat = setInterval(() => { try { res.write(' '); } catch (_) { clearInterval(heartbeat); } }, 5000);

  const guard = abandonGuard(res, heartbeat, tmpDir);
  guard.child = execFile('python3', args, { timeout: apply ? 120000 : 60000, maxBuffer: 10 * 1024 * 1024 }, (err, stdout, stderr) => {
    clearInterval(heartbeat);
    if (err || !fs.existsSync(outFile)) {
      cleanup(tmpDir);
      failJob(res, mode, stderr, err);
      return;
    }
    try {
      if (!apply) {
        const lines = fs.readFileSync(outFile, 'utf-8');
        cleanup(tmpDir);
        res.end(`{"ok":true,"result":${lines}}`);                 // already a JSON object, so it is spliced in, not double encoded
      } else {
        const bytes = fs.readFileSync(outFile), report = fs.readFileSync(outFile + '.report.json', 'utf-8');
        cleanup(tmpDir);
        res.end(`{"ok":true,"filename":"edited.pdf","mime":"application/pdf","data":"${bytes.toString('base64')}","report":${report}}`);
      }
    } catch (e) {
      cleanup(tmpDir);
      failJob(res, mode, '', e);
    }
  });
}
app.post('/edit-pdf/lines', checkApiKey, rateLimit, receiveFile, (req, res) => runEditJob(req, res, 'edit-lines'));
app.post('/edit-pdf/apply', checkApiKey, rateLimit, receiveFile, (req, res) => runEditJob(req, res, 'edit-apply'));

// ── Requests that never became a job ──────────────────────────────────────
// Express would answer these with an HTML page, which the app cannot read. Always the same JSON instead.
app.use((req, res) => res.status(404).json({ ok: false, error: 'There is nothing at this address. Please refresh the page and try again.' }));

app.use((err, req, res, next) => {
  // The message or stack may quote what was sent (JSON errors do), so only its kind and place are logged
  const place = String(err?.stack || '').split('\n').filter(l => /^\s+at /.test(l)).slice(0, 6).join('\n');
  console.error(`[request] ${req.method} ${req.path} failed (${err?.name || 'error'}, ${err?.code || err?.type || 'no code'})\n${place}`);

  let status = err?.status >= 400 && err.status < 500 ? err.status : 500;
  let error  = 'Something went wrong on our side. Please try again in a moment.';
  if (err?.code === 'LIMIT_FILE_SIZE') {
    status = 413; error = 'This file is over the 100 MB limit. Please try a smaller one.';
  } else if (err?.code === 'LIMIT_FIELD_VALUE' && /^(edits|redactions)$/.test(err.field)) {
    status = 413; error = 'There are too many changes to send at once. Please apply fewer at a time.';
  } else if (err?.duringUpload) {
    status = 400; error = 'Your file did not arrive in one piece. Please try again.';
  } else if (status < 500) {
    error = 'The server could not read this request. Please refresh the page and try again.';
  }
  if (res.headersSent) { res.end(JSON.stringify({ ok: false, error })); return; }   // the job had begun answering
  setCors(req, res);
  res.status(status).json({ ok: false, error });
});

// ── Start ─────────────────────────────────────────────────────────────────
const PORT = process.env.PORT || 3000;
app.listen(PORT, '0.0.0.0', () => {
  console.log(`PDF Studio Server v3.1 running on port ${PORT}${API_KEY ? ' (API key required)' : ' (no API key set — open access)'}`);
});

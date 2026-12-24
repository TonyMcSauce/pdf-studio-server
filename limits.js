'use strict';
/* Keeps one visitor, or a flood of them, from tying up a small server.

   A request can claim any address it likes in X-Forwarded-For, so a limit per visitor is not enough by itself.
   There are two layers:
   1. Per visitor: fair shares, using the address that is hardest to fake.
   2. For everyone together: how many jobs run at once and how many start in a minute. Nothing a request says
      about itself changes these, so inventing a new address each time gains nothing.

   The counts live in memory: a restart clears them, and several instances would each keep their own. */
const net = require('node:net');

const WINDOW_MS = 60 * 1000;
const LIMITS = {
  visitorPerMinute: 20, visitorAtOnce: 3,
  everyonePerMinute: +process.env.LIMIT_PER_MINUTE || 90,      // can be raised on a bigger server
  everyoneAtOnce: +process.env.LIMIT_AT_ONCE || 6,
};

// Someone with an IPv6 connection usually has a whole /64 to pick addresses from, so that counts as one visitor
function sameVisitor(ip) {
  const v4 = ip.match(/^::ffff:(\d+\.\d+\.\d+\.\d+)$/i);
  if (v4) return v4[1];
  if (net.isIP(ip) !== 6) return ip;
  const [head, tail] = ip.toLowerCase().split('%')[0].split('::');
  const left = head ? head.split(':') : [], right = tail ? tail.split(':') : [];
  const all = tail === undefined ? left : [...left, ...Array(Math.max(0, 8 - left.length - right.length)).fill('0'), ...right];
  return all.slice(0, 4).map(p => parseInt(p, 16).toString(16)).join(':') + '::/64';
}

// Render sits behind Cloudflare, which writes the caller's address in CF-Connecting-IP. X-Forwarded-For is only
// a fallback, because its first entry may have been written by the caller. Anything that is not an address is ignored.
function visitorOf(req) {
  const claims = [req.headers['cf-connecting-ip'], String(req.headers['x-forwarded-for'] || '').split(',')[0], req.socket.remoteAddress];
  const ip = claims.map(c => String(c || '').trim()).find(c => net.isIP(c));
  return ip ? sameVisitor(ip) : 'unknown';
}

const WAIT_A_MINUTE = 'That was a lot of requests in a short time. Please wait a minute, then try again.';
const FINISH_FIRST  = 'Your earlier files are still being worked on. Please let one finish, then try again.';
const BUSY          = 'The converter is helping a lot of people right now. Your file is safe with you. Please try again in a minute.';

function createLimiter(limits = LIMITS, now = Date.now) {
  const visitors = new Map();                      // address -> { times, running }
  let times = [], running = 0;
  const recent = list => { const from = now() - WINDOW_MS; return list.filter(t => t > from); };

  function limiter(req, res, next) {
    const refuse = (error, wait) => {
      res.set('Retry-After', String(wait));
      res.status(429).json({ ok: false, error, retry: true });
    };
    const id = visitorOf(req), v = visitors.get(id) || { times: [], running: 0 };
    v.times = recent(v.times); times = recent(times);

    // A refused request is not counted, so waiting the minute it asks for is always enough, and a flood
    // of invented addresses is turned away before it can fill the memory.
    if (v.times.length >= limits.visitorPerMinute) return refuse(WAIT_A_MINUTE, 60);
    if (v.running >= limits.visitorAtOnce) return refuse(FINISH_FIRST, 15);
    if (running >= limits.everyoneAtOnce || times.length >= limits.everyonePerMinute) {
      console.log(`[limit] busy: ${running} running, ${times.length} in the last minute`);       // no addresses in the log
      return refuse(BUSY, 60);
    }

    v.times.push(now()); times.push(now()); v.running++; running++;
    visitors.set(id, v);
    // 'close' comes once, whether the answer was sent, the job failed or the person left
    res.once('close', () => { v.running--; running--; });
    next();
  }
  limiter.sweep = () => { for (const [id, v] of visitors) if (!v.running && !recent(v.times).length) visitors.delete(id); };
  limiter.size = () => visitors.size;
  setInterval(limiter.sweep, WINDOW_MS).unref();
  return limiter;
}

module.exports = { createLimiter, visitorOf, sameVisitor, LIMITS };

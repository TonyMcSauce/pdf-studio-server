const test = require('node:test');
const assert = require('node:assert');
const { friendlyError } = require('../friendly-error');

test('uses the last Error line and drops the prefix', () => {
  const stderr = 'FutureWarning: fitz is deprecated\n[pptx] page 2: using a full page picture (boom)\nError: This PDF is locked. Unlock it first, then convert it.\n';
  assert.strictEqual(friendlyError(stderr, new Error('Command failed: python3 /app/convert.py pptx /tmp/x')), 'This PDF is locked. Unlock it first, then convert it.');
});

test('a timeout gets a friendly message with no paths', () => {
  const err = Object.assign(new Error('Command failed: python3 /app/convert.py pptx /tmp/in.pdf /tmp/out.pptx'), { killed: true, signal: 'SIGTERM' });
  const msg = friendlyError('', err);
  assert.match(msg, /took too long/);
  assert.doesNotMatch(msg, /tmp|python3/);
});

test('anything else gets a plain message, never a command line', () => {
  const msg = friendlyError('some noise without an error line', new Error('Command failed: python3 /app/convert.py word /tmp/in.pdf'));
  assert.match(msg, /conversion failed/i);
  assert.doesNotMatch(msg, /tmp|python3/);
});

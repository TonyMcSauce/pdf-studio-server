'use strict';
// Turns a failed job into a short message a person can act on. Full detail goes to the server log
// only, through logFailure, and never with a password in it.

// convert.py puts this in front of the messages it wrote for people. Anything else it prints,
// such as "Error: ..." from a library, is technical and is never passed on.
const FOR_PEOPLE = 'PDFSTUDIO_MESSAGE: ';

// What each convert.py mode was doing: [We couldn't ..., ... took too long]
const ACTIONS = {
  'word':             ['convert this PDF to Word',       'Converting this PDF'],
  'excel':            ['convert this PDF to Excel',      'Converting this PDF'],
  'pptx':             ['convert this PDF to PowerPoint', 'Converting this PDF'],
  'encrypt':          ['protect this PDF',               'Protecting this PDF'],
  'decrypt':          ['unlock this PDF',                'Unlocking this PDF'],
  'extract-text':     ['find the text in this PDF',      'Finding the text in this PDF'],
  'apply-text-edits': ['apply your text changes',        'Applying your text changes'],
  'redact':           ['redact this PDF',                'Redacting this PDF'],
  'edit-lines':       ['find the text in this PDF',      'Finding the text in this PDF'],
  'edit-apply':       ['apply your changes',             'Applying your changes'],
};

function friendlyError(stderr, err, mode) {
  const [action, doing] = ACTIONS[mode] || ['finish this file', 'This file'];
  if (err && (err.killed || err.signal === 'SIGTERM')) {
    return `${doing} took too long, so we stopped. The server may be busy. Please try again in a minute.`;
  }
  if (err && err.signal === 'SIGKILL') {                             // the system stops a job that runs out of memory
    return 'This file was too much for the server to handle. Please try a smaller file or fewer pages.';
  }
  const last = String(stderr || '').split('\n').map(l => l.trim()).reverse().find(l => l.startsWith(FOR_PEOPLE));
  if (last) return last.slice(FOR_PEOPLE.length);
  return `We couldn't ${action}. Please try again, or try a different file.`;
}

// The whole line goes, not just the password: "Comm[hidden] failed" would give the password away.
function withoutSecrets(text, secrets = []) {
  const forms = secrets.filter(Boolean).flatMap(s => [s, s.trim(), JSON.stringify(s).slice(1, -1)]).flatMap(s => s.split(/[\r\n]+/)).filter(Boolean);
  return String(text).split('\n').map(l => forms.some(f => l.includes(f)) ? '[line hidden because it may contain a password]' : l).join('\n');
}

function logFailure(mode, stderr, err, secrets) {
  const how = err ? `code ${err.code ?? 'none'}, signal ${err.signal ?? 'none'}` : 'no output file';
  const detail = String(stderr || '').trim() || err?.stack || err?.message || '';
  console.error(`[${mode}] failed (${how})\n${withoutSecrets(detail, secrets)}`);
}

module.exports = { friendlyError, logFailure, withoutSecrets };

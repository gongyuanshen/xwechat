'use strict';

const crypto = require('node:crypto');

const REQUEST_HEADER = 'X-XWechat-App-Lock-Request';
const RECEIPT_HEADER = 'X-XWechat-App-Lock-Receipt';
const PREFIX = 'xwechat-app-lock-transport:v1';

function transportKey(secret, role) {
  return crypto.createHmac('sha256', Buffer.from(secret, 'hex')).update(`${PREFIX}:${role}`).digest();
}

function sealControlRequest(secret, counter, method, path, body) {
  const nonce = crypto.randomBytes(12);
  const cipher = crypto.createCipheriv('aes-256-gcm', transportKey(secret, 'request'), nonce);
  cipher.setAAD(Buffer.from(`${method}\n${path}\n${counter}`));
  const plaintext = Buffer.from(body === undefined ? '' : JSON.stringify(body));
  try {
    const sealed = Buffer.concat([nonce, cipher.update(plaintext), cipher.final(), cipher.getAuthTag()]);
    return `v1.${counter}.${sealed.toString('base64url')}`;
  } finally {
    plaintext.fill(0);
  }
}

async function readControlReceipt(secret, packet, response) {
  const proof = response.headers.get(RECEIPT_HEADER);
  const length = response.headers.get('content-length');
  if (!/^[a-f0-9]{64}$/.test(proof) || !/^\d{1,5}$/.test(length) || Number(length) > 32768) {
    throw new Error('Missing or invalid application lock receipt');
  }
  const bytes = Buffer.from(await response.arrayBuffer());
  const expected = crypto.createHmac('sha256', transportKey(secret, 'receipt'))
    .update(`${packet}\n${response.status}\n`).update(bytes).digest();
  if (bytes.length !== Number(length) || !crypto.timingSafeEqual(expected, Buffer.from(proof, 'hex'))) {
    throw new Error('Application lock receipt authentication failed');
  }
  return JSON.parse(bytes.toString('utf8'));
}

module.exports = { REQUEST_HEADER, sealControlRequest, readControlReceipt };

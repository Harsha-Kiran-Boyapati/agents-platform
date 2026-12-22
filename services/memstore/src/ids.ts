import { randomBytes, createHash } from 'node:crypto';

const ALPHABET = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz';

export function randomBase62(len: number): string {
  // Rejection sampling keeps the distribution uniform.
  let out = '';
  while (out.length < len) {
    for (const b of randomBytes(len * 2)) {
      if (b < 248) out += ALPHABET[b % 62];
      if (out.length === len) break;
    }
  }
  return out;
}

export const newId = (prefix: string) => `${prefix}_01${randomBase62(22)}`;

export const sha256Hex = (s: string) => createHash('sha256').update(s, 'utf8').digest('hex');

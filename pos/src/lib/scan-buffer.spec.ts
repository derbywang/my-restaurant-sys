import { describe, expect, it } from 'vitest';

import { billToOpen, createScanBuffer, normalizeQuery, readScanAutoOpen } from './scan-buffer';

/** Types `keys` with `gap` ms between them; returns what the last key gave. */
function type(keys: string[], gap = 10, buffer = createScanBuffer()) {
  let result: string | null = null;
  keys.forEach((key, index) => {
    result = buffer.push(key, 1000 + index * gap);
  });
  return result;
}

const scan = (text: string) => [...text, 'Enter'];

describe('createScanBuffer', () => {
  it('takes a fast burst ended by Enter', () => {
    expect(type(scan('INV-00023'))).toBe('INV-00023');
  });

  it('ignores the Shift keys between the capitals', () => {
    expect(type(['Shift', 'I', 'Shift', 'N', 'V', '-', '0', '0', '2', '3', 'Enter'])).toBe('INV-0023');
  });

  it('reads full-width and lower case characters', () => {
    expect(type(scan('ｉｎｖ－００２３'))).toBe('INV-0023');
  });

  it('does not take typing by hand', () => {
    expect(type(scan('INV-00023'), 200)).toBeNull();
  });

  it('drops what was typed before a pause', () => {
    const buffer = createScanBuffer();
    'ABCDEF'.split('').forEach((key, index) => buffer.push(key, index * 10));
    expect(buffer.push('Enter', 5000)).toBeNull();
  });

  it('does not take short or odd bursts', () => {
    expect(type(scan('12345'))).toBeNull();
    expect(type(scan('INV 00023'))).toBeNull();
    expect(type(scan('テーブル番号です'))).toBeNull();
    expect(type(['I', 'N', 'V', '-', '0', 'ArrowLeft', '1', 'Enter'])).toBeNull();
  });

  it('can be ended by silence, once', () => {
    const buffer = createScanBuffer();
    'INV-00023'.split('').forEach((key, index) => buffer.push(key, index * 10));
    expect(buffer.finish()).toBe('INV-00023');
    expect(buffer.finish()).toBeNull();
  });
});

describe('billToOpen', () => {
  const printed = { name: 'INV-00023', invoice_printed: 1 };

  it('opens the only result with exactly that number', () => {
    expect(billToOpen('INV-00023', [printed], true)).toBe(printed);
  });

  it('never opens a bill that is not printed', () => {
    expect(billToOpen('INV-00023', [{ ...printed, invoice_printed: 0 }], true)).toBeNull();
    expect(billToOpen('INV-00023', [{ name: 'INV-00023' }], true)).toBeNull();
  });

  it('does not open a partial match, several results, or when switched off', () => {
    expect(billToOpen('INV-0002', [printed], true)).toBeNull();
    expect(billToOpen('INV-00023', [printed, { ...printed, name: 'INV-000230' }], true)).toBeNull();
    expect(billToOpen('INV-00023', [], true)).toBeNull();
    expect(billToOpen('INV-00023', [printed], false)).toBeNull();
  });
});

describe('readScanAutoOpen', () => {
  const memory = () => {
    const values: Record<string, string> = {};
    return {
      getItem: (key: string) => values[key] ?? null,
      setItem: (key: string, value: string) => void (values[key] = value),
    };
  };

  it('is on by default and remembers the address parameter', () => {
    const storage = memory();
    expect(readScanAutoOpen('', storage)).toBe(true);
    expect(readScanAutoOpen('?scanopen=0', storage)).toBe(false);
    expect(readScanAutoOpen('', storage)).toBe(false);
    expect(readScanAutoOpen('?scanopen=1', storage)).toBe(true);
    expect(readScanAutoOpen('', storage)).toBe(true);
  });

  it('follows the address when there is no storage', () => {
    const broken = {
      getItem: () => {
        throw new Error('no storage');
      },
      setItem: () => {
        throw new Error('no storage');
      },
    };
    expect(readScanAutoOpen('?scanopen=0', broken)).toBe(false);
  });
});

describe('normalizeQuery', () => {
  it('makes full-width digits half-width and trims', () => {
    expect(normalizeQuery(' ００２３ ')).toBe('0023');
  });
});

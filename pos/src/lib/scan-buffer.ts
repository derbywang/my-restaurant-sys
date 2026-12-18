/**
 * A keyboard-wedge barcode scanner on the orders screen: it "types" the invoice number very fast and ends with Enter.
 * Pure rules only (no DOM), so that they can be tested.
 */

/** The longest pause between two characters of one scan; slower input is typing by hand. */
export const SCAN_MAX_GAP_MS = 100;
/** A scan without Enter ends after this silence. */
export const SCAN_IDLE_MS = 150;
/** Shorter bursts are not taken for a scan. */
export const SCAN_MIN_LENGTH = 6;

const SCAN_PATTERN = /^[A-Z0-9-]+$/;
const MODIFIER_KEYS = new Set(['Shift', 'CapsLock', 'Control', 'Alt', 'Meta']);
const AUTO_OPEN_KEY = 'ury.scanAutoOpen';

/** Full-width characters (a Japanese input method) to half-width, without the spaces around. */
export function normalizeQuery(text: string): string {
  return text.normalize('NFKC').trim();
}

export function createScanBuffer() {
  let text = '';
  let lastAt = 0;

  const take = (): string | null => {
    const code = normalizeQuery(text).toUpperCase();
    text = '';
    return code.length >= SCAN_MIN_LENGTH && SCAN_PATTERN.test(code) ? code : null;
  };

  return {
    /** A key pressed at `at` (ms). Returns the scanned code when this key is the Enter that ends a scan. */
    push(key: string, at: number): string | null {
      // the scanner holds Shift for the capitals: it is not a character and does not end the burst
      if (MODIFIER_KEYS.has(key)) return null;
      if (text && at - lastAt > SCAN_MAX_GAP_MS) text = '';
      if (key === 'Enter') return take();
      if (key.length !== 1) {
        text = '';
        return null;
      }
      text += key;
      lastAt = at;
      return null;
    },
    /** The scan so far, ended by silence. */
    finish: take,
    reset() {
      text = '';
    },
  };
}

/** The one bill a scan opens by itself: the only result, exactly that number, and its bill already printed. */
export function billToOpen<T extends { name: string; invoice_printed?: number | string | null }>(
  code: string,
  results: T[],
  autoOpen: boolean
): T | null {
  if (!autoOpen || results.length !== 1) return null;
  const [bill] = results;
  return bill.name.toUpperCase() === code.toUpperCase() && Number(bill.invoice_printed) === 1 ? bill : null;
}

/** Opening by itself is on unless this device was told otherwise: `?scanopen=0` turns it off, `?scanopen=1` on. */
export function readScanAutoOpen(search: string, storage: Pick<Storage, 'getItem' | 'setItem'> | null): boolean {
  try {
    const asked = new URLSearchParams(search).get('scanopen');
    if (asked === '0' || asked === '1') storage?.setItem(AUTO_OPEN_KEY, asked);
    return (asked === '0' || asked === '1' ? asked : storage?.getItem(AUTO_OPEN_KEY)) !== '0';
  } catch {
    // a browser that refuses storage: the address of this visit still counts
    return new URLSearchParams(search).get('scanopen') !== '0';
  }
}

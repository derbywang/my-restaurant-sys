import { useEffect, useRef } from 'react';

import { createScanBuffer, SCAN_IDLE_MS } from '../lib/scan-buffer';

const EDITABLE = 'input, textarea, select, [contenteditable="true"]';
/** Anything laid over the screen: a scan must not change what is behind a dialog. */
const OVERLAY = '[role="dialog"], [aria-modal="true"], .fixed.inset-0';

/**
 * Listens for a barcode scanner while no input field has the focus. It never moves the focus (Safari on the iPad does
 * not allow that without a touch). With the focus in a field, the keys go to that field as before.
 */
export function useBarcodeScan(enabled: boolean, onScan: (code: string) => void) {
  const handler = useRef(onScan);
  handler.current = onScan;

  useEffect(() => {
    if (!enabled) return;
    const buffer = createScanBuffer();
    let timer: ReturnType<typeof setTimeout> | undefined;

    const onKeyDown = (event: KeyboardEvent) => {
      clearTimeout(timer);
      const target = event.target instanceof Element ? event.target : null;
      if (event.ctrlKey || event.metaKey || event.altKey || event.repeat || target?.closest(EDITABLE) || document.querySelector(OVERLAY)) {
        buffer.reset();
        return;
      }
      const code = buffer.push(event.key, event.timeStamp);
      if (code) {
        // the Enter of the scanner must not press the button that happens to have the focus
        event.preventDefault();
        event.stopPropagation();
        handler.current(code);
      } else if (event.key !== 'Enter') {
        timer = setTimeout(() => {
          const ended = buffer.finish();
          if (ended) handler.current(ended);
        }, SCAN_IDLE_MS);
      }
    };

    document.addEventListener('keydown', onKeyDown, true);
    return () => {
      clearTimeout(timer);
      document.removeEventListener('keydown', onKeyDown, true);
    };
  }, [enabled]);
}

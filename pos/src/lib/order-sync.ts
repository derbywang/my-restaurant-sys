// Why `sync_order` refused a write. The server returns `{ status: 'Failure' }` and says why in a
// message (its title); the POS used to say "modified" whatever the reason.

const TITLES: Record<string, string> = {
  'order has been modified': 'errors.order_modified',
  'table occupied': 'errors.table_occupied',
  'invoice already billed': 'errors.order_already_billed',
};

function serverTitles(response: unknown): string[] {
  const raw = (response as { _server_messages?: unknown } | null | undefined)?._server_messages;
  if (typeof raw !== 'string') return [];
  try {
    const list = JSON.parse(raw);
    if (!Array.isArray(list)) return [];
    return list.flatMap((item) => {
      try {
        const title = JSON.parse(item)?.title;
        return typeof title === 'string' ? [title.trim().toLowerCase()] : [];
      } catch {
        return [];
      }
    });
  } catch {
    return [];
  }
}

/** The i18n key of the message to show for a refused write; `updating` picks the old default. */
export function syncFailureMessageKey(response: unknown, updating: boolean): string {
  for (const title of serverTitles(response)) {
    if (TITLES[title]) return TITLES[title];
  }
  return updating ? 'errors.order_modified' : 'errors.order_sync_failed';
}

/**
 * The server would not make a second bill on a table whose bill is printed and not paid: the numbers of the
 * printed bills, or null for any other answer. The order is sent again with `new_guests` when the user says
 * these are the next guests.
 */
export function printedBillsOf(response: unknown): string[] | null {
  const message = (response as { message?: { status?: unknown; reason?: unknown; invoices?: unknown } } | null | undefined)?.message;
  if (message?.status !== 'Failure' || message.reason !== 'printed_bill_on_table') return null;
  return Array.isArray(message.invoices) ? message.invoices.filter((name): name is string => typeof name === 'string') : [];
}

/** The server refused to take back a dish that was already sent (`sync_order` throws with this title). */
export function refusedTakingBack(response: unknown): boolean {
  return serverTitles(response).includes('reduce not permitted');
}

/** The server refused to change the note of a dish that was already sent (`sync_order` throws with this title). */
export function refusedNoteChange(response: unknown): boolean {
  return serverTitles(response).includes('sent note locked');
}

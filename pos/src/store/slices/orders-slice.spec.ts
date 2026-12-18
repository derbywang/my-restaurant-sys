import { beforeEach, describe, expect, it, vi } from 'vitest';
import { create } from 'zustand';

const api = vi.hoisted(() => ({
  searchPosInvoice: vi.fn(),
  getPOSInvoices: vi.fn(),
  getPOSInvoiceItems: vi.fn(),
  getSplitGroup: vi.fn(),
  mapSplitGroupInvoiceToPOSInvoice: vi.fn(),
}));

vi.mock('../../lib/invoice-api', () => api);
vi.mock('@ury/core', () => ({ call: {} }));

import { createOrdersSlice, type OrdersSlice } from './orders-slice';

const bill = { name: 'INV-00023', invoice_printed: 1 };
const newStore = () => create<OrdersSlice>()((...args) => createOrdersSlice(...args));

describe('searchScanned', () => {
  beforeEach(() => {
    vi.stubGlobal('sessionStorage', { getItem: () => null });
    vi.resetAllMocks();
    api.getPOSInvoiceItems.mockResolvedValue({ items: [], taxes: [] });
    api.getSplitGroup.mockResolvedValue({ invoices: [], current: '', group: null });
  });

  /** The screen fetches when the query changes; here the test does. */
  async function scan(store: ReturnType<typeof newStore>, code: string) {
    await store.getState().searchScanned(code);
    await store.getState().fetchOrders();
  }

  it('selects the printed bill with exactly that number', async () => {
    api.searchPosInvoice.mockResolvedValue({ data: [bill] });
    const store = newStore();
    await scan(store, 'INV-00023');
    expect(store.getState().selectedOrder?.name).toBe('INV-00023');
    expect(store.getState().pendingScan).toBeNull();
  });

  it('only narrows the list for a bill that is not printed', async () => {
    api.searchPosInvoice.mockResolvedValue({ data: [{ ...bill, invoice_printed: 0 }] });
    const store = newStore();
    await scan(store, 'INV-00023');
    expect(store.getState().orders).toHaveLength(1);
    expect(store.getState().selectedOrder).toBeNull();
    expect(store.getState().error).toBeNull();
  });

  it('takes away the bill selected before, also when the scan finds nothing', async () => {
    api.searchPosInvoice.mockResolvedValue({ data: [] });
    const store = newStore();
    store.setState({ selectedOrder: { name: 'INV-00001' } as never });
    await scan(store, 'INV-00099');
    expect(store.getState().selectedOrder).toBeNull();
  });

  it('does not open anything for a search typed by hand', async () => {
    api.searchPosInvoice.mockResolvedValue({ data: [bill] });
    const store = newStore();
    store.getState().setOrderSearchQuery('INV-00023');
    await store.getState().fetchOrders();
    expect(store.getState().selectedOrder).toBeNull();
  });

  it('ignores the answer of an older search', async () => {
    let answerOld: (value: unknown) => void = () => {};
    api.searchPosInvoice.mockImplementationOnce(() => new Promise((resolve) => (answerOld = resolve)));
    api.searchPosInvoice.mockResolvedValue({ data: [] });
    const store = newStore();
    store.getState().setOrderSearchQuery('INV');
    const old = store.getState().fetchOrders();
    await scan(store, 'INV-00099');
    answerOld({ data: [bill] });
    await old;
    expect(store.getState().orders).toEqual([]);
  });
});

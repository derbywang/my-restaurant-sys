import { beforeEach, describe, expect, it } from 'vitest';
import { insertLine, placeToppings, toppingCodes } from './topping-order';
import { cartLinesFromInvoice } from './invoice-cart';
import { linesToAdd } from './product-lines';
import { generateUniqueId, usePOSStore, type MenuItem, type OrderItem } from '../store/pos-store';
import type { POSInvoiceItem } from './order-api';

const menu = (code: string, isAddon = false): MenuItem =>
  ({ id: code, item: code, name: code, item_name: code, price: 100, is_addon: isAddon ? 1 : 0 }) as MenuItem;

const MENU = [
  menu('並'),
  menu('上'),
  menu('上・わさび', true),
  menu('上・大盛り', true),
  menu('並・大盛り', true),
  menu('唐揚げ'),
  menu('唐揚げ・ポテト'), // a dish of its own whose name has a ・
];
const CODES = toppingCodes(MENU);
const line = (code: string, comment = ''): OrderItem => {
  const made = { ...menu(code), quantity: 1, comment: comment || undefined } as OrderItem;
  return { ...made, uniqueId: generateUniqueId(made) };
};
const names = (lines: OrderItem[]) => lines.map((l) => l.name);

describe('placeToppings', () => {
  it('moves a topping that came before its dish, or after another dish, to its dish', () => {
    expect(names(placeToppings([line('並'), line('上・わさび'), line('上'), line('上・大盛り')], CODES))).toEqual([
      '並', '上', '上・わさび', '上・大盛り',
    ]);
    expect(names(placeToppings([line('上'), line('並'), line('上・大盛り')], CODES))).toEqual(['上', '上・大盛り', '並']);
  });

  it('keeps a topping with the line of the same dish that it follows', () => {
    const order = [line('上'), line('上・わさび'), line('上', '急ぎ'), line('上・大盛り')];
    expect(placeToppings(order, CODES)).toEqual(order);
  });

  it('leaves a topping without its dish, and a dish with a ・ in its name, where they are', () => {
    const order = [line('唐揚げ'), line('並'), line('唐揚げ・ポテト'), line('上・大盛り')];
    expect(placeToppings(order, CODES)).toEqual(order);
  });
});

describe('insertLine', () => {
  const order = [line('上'), line('上・わさび'), line('並')];

  it('puts a line at the old place of the edited one', () => {
    expect(names(insertLine(order.slice(1), line('上'), CODES, { at: 0 }))).toEqual(['上', '上・わさび', '並']);
  });

  it('puts a topping after its dish and the toppings it has', () => {
    expect(names(insertLine(order, line('上・大盛り'), CODES, { after: order[0].uniqueId }))).toEqual([
      '上', '上・わさび', '上・大盛り', '並',
    ]);
  });
});

describe('the three ways an order got out of order', () => {
  beforeEach(() => usePOSStore.setState({ activeOrders: [], menuItems: MENU, posProfile: null, error: null }));

  const choose = (dish: string, toppings: string[], options: { toppingsOnly?: boolean; comment?: string } = {}) =>
    linesToAdd(
      {
        selectedItem: menu(dish), basePrice: 100, quantity: 1, comment: options.comment ?? '',
        addons: toppings.map((t) => ({ id: t, name: t, price: 0 })), toppingsOnly: Boolean(options.toppingsOnly),
      },
      MENU
    );
  // what the dialog of a dish does with the lines it makes
  const add = (lines: OrderItem[], at?: number) => {
    const dish = lines.find((l) => !CODES.has(l.item));
    const after = dish && generateUniqueId(dish);
    lines.forEach((l) => usePOSStore.getState().addToOrder(l, l === dish ? { at } : { after }));
  };
  const edit = (name: string, toppings: string[]) => {
    const orders = usePOSStore.getState().activeOrders;
    const at = orders.findIndex((l) => l.name === name);
    usePOSStore.getState().removeFromOrder(orders[at].uniqueId!);
    add(choose(name, toppings), at);
  };
  const cart = () => usePOSStore.getState().activeOrders;

  it('1. editing a dish keeps its place, and the toppings chosen before stay below it', () => {
    add(choose('並', []));
    add(choose('上', []));
    add(choose('唐揚げ', []));
    edit('上', ['上・わさび']);
    edit('上', ['上・大盛り']);
    expect(names(cart())).toEqual(['並', '上', '上・わさび', '上・大盛り', '唐揚げ']);
  });

  it('2. choosing a dish of the cart again with a topping puts the topping under that dish', () => {
    add(choose('上', []));
    add(choose('並', []));
    add(choose('上', ['上・大盛り']));
    expect(names(cart())).toEqual(['上', '上・大盛り', '並']);
    expect(cart()[0].quantity).toBe(2);
  });

  it('2b. with two lines of the dish the topping goes to the one it was chosen with', () => {
    add(choose('上', [], { comment: '急ぎ' }));
    add(choose('上', []));
    add(choose('上', ['上・わさび'], { comment: '急ぎ' }));
    expect(cart().map((l) => [l.name, l.comment ?? ''])).toEqual([['上', '急ぎ'], ['上・わさび', ''], ['上', '']]);
  });

  it('2c. only toppings added later go to the dish', () => {
    add(choose('上', []));
    add(choose('並', []));
    add(choose('上', ['上・大盛り'], { toppingsOnly: true }));
    expect(names(cart())).toEqual(['上', '上・大盛り', '並']);
  });

  it('3. an order with rows of one dish from several rounds keeps each topping under its dish', () => {
    const row = (code: string) => ({ item_code: code, item_name: code, qty: 1, rate: 100, amount: 100, comment: '' }) as POSInvoiceItem;
    const lines = cartLinesFromInvoice(['上', '並', '上', '上・大盛り'].map(row), generateUniqueId, CODES);
    expect(names(lines)).toEqual(['上', '上・大盛り', '並']);
    expect(lines[0].quantity).toBe(2);
  });
});

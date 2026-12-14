import type { MenuItem, OrderItem } from '../store/pos-store';

/** What joins the name of a dish and of its topping: a topping is a dish of its own named 「dish・topping」. */
export const TOPPING_JOINER = '・';

/** The codes of the toppings of the menu (the dishes that another dish lists as its add-on). */
export function toppingCodes(menuItems: MenuItem[]): Set<string> {
  return new Set(menuItems.filter((item) => item.is_addon).map((item) => item.item));
}

/** Is the line a topping of this dish? Both the menu (it is a topping) and the name (of this dish) must say so. */
export function isToppingOf(line: OrderItem, dish: OrderItem, codes: ReadonlySet<string>): boolean {
  return codes.has(line.item) && line.name.startsWith(dish.name + TOPPING_JOINER);
}

/**
 * The lines with every topping directly after its dish. A topping has no link to a line of its dish, so: it stays with the
 * dish it follows; else it goes to the nearest line of its dish before it, else to the first one after it; with no dish of
 * its own in the order it stays where it is. The other lines keep their order.
 */
export function placeToppings(lines: OrderItem[], codes: ReadonlySet<string>): OrderItem[] {
  const isDish = (line: OrderItem) => !codes.has(line.item);
  const owned = new Map<OrderItem, OrderItem[]>();
  const moved = new Set<OrderItem>();
  let preceding: OrderItem | undefined;
  lines.forEach((line, index) => {
    if (isDish(line)) {
      preceding = line;
      return;
    }
    const fits = (dish: OrderItem) => isDish(dish) && isToppingOf(line, dish, codes);
    const owner =
      preceding && fits(preceding) ? preceding : lines.slice(0, index).reverse().find(fits) ?? lines.slice(index + 1).find(fits);
    if (!owner) return;
    owned.set(owner, [...(owned.get(owner) ?? []), line]);
    moved.add(line);
  });
  return lines.filter((line) => !moved.has(line)).flatMap((line) => [line, ...(owned.get(line) ?? [])]);
}

/**
 * Put a new line in the order: at the place `at` (the edited line's old place), or after the dish with the id `after` and its
 * toppings, else at the end.
 */
export function insertLine(
  lines: OrderItem[],
  line: OrderItem,
  codes: ReadonlySet<string>,
  place: { at?: number; after?: string } = {}
): OrderItem[] {
  let position = lines.length;
  const dishAt = place.after === undefined ? -1 : lines.findIndex((other) => other.uniqueId === place.after);
  if (place.at !== undefined && place.at >= 0) {
    position = Math.min(place.at, lines.length);
  } else if (dishAt >= 0) {
    position = dishAt + 1;
    while (position < lines.length && isToppingOf(lines[position], lines[dishAt], codes)) position += 1;
  }
  return [...lines.slice(0, position), line, ...lines.slice(position)];
}

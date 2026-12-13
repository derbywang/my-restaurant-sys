/** The most of one line. A dish stops at 99; the service charge item (entered as 1 yen × amount) goes far above. */
export const MAX_QUANTITY = 99;
export const MAX_SERVICE_QUANTITY = 99999;

export function maxQuantityFor(itemCode: string | undefined, serviceItem: string | null | undefined): number {
  return serviceItem && itemCode === serviceItem ? MAX_SERVICE_QUANTITY : MAX_QUANTITY;
}

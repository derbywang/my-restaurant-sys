import { describe, expect, it } from 'vitest';
import { maxQuantityFor } from './quantity-limit';

describe('maxQuantityFor', () => {
  it('lets the service charge item go over 99, and no other item', () => {
    expect(maxQuantityFor('SVC', 'SVC')).toBe(99999);
    expect(maxQuantityFor('DISH', 'SVC')).toBe(99);
  });

  it('stays at 99 when the restaurant has no service charge item', () => {
    expect(maxQuantityFor('SVC', null)).toBe(99);
    expect(maxQuantityFor(undefined, undefined)).toBe(99);
  });
});

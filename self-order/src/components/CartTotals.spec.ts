import { beforeAll, describe, expect, it } from 'vitest'

import { setLanguage, t } from '../i18n'
import CartTotals, { cartTotalText } from './CartTotals'

function shown(failed: boolean | 'quantity') {
  const element = CartTotals({ preview: null, failed }) as unknown as { props: { children: string } } | null
  return element ? element.props.children : null
}

describe('the cart total when the server could not give it', () => {
  beforeAll(async () => {
    await setLanguage('ja')
  })

  it('too many in the cart: the guest is told what to do, not to try again', () => {
    expect(shown('quantity')).toBe(t('errors.quantity'))
    expect(shown('quantity')).not.toBe(t('errors.total_failed'))
  })

  it('any other reason: the total could not be had', () => {
    expect(shown(true)).toBe(t('errors.total_failed'))
  })

  it('nothing is said when nothing failed; the amount shows a dash in both failed cases', () => {
    expect(shown(false)).toBeNull()
    expect(cartTotalText(null, 'quantity')).toBe(cartTotalText(null, true))
    expect(cartTotalText(null, true)).toMatch(/—$/)
  })
})

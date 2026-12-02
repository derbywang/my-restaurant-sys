import { useCallback, useEffect, useReducer, useRef, useState } from 'react'
import {
  addItems,
  bootstrap,
  createPaymentRequest,
  getCurrentOrder,
  confirmAge,
  getMenu,
  getStoredContext,
  getProduct,
  getStoredToken,
  setSessionLanguage,
  previewCart,
  requestAssistance,
  requestBill,
  getStatus,
  type OrderStatus,
  type CartPreview,
  type CustomerOrder,
  type Grade,
  type OptionItem,
  type MenuItem,
  type OrderingContext,
  type PaymentRequestResult,
} from '../lib/api'
import { tokenFromSearch } from '../lib/qr-link'
import { billSwitched } from '../lib/bill-switch'
import { canResume } from '../lib/resume'
import { noticeReducer } from '../lib/notice'
import { startAutoRefresh } from '../lib/auto-refresh'
import { orderSignature } from '../lib/order-lines'
import { clearStoredCart, loadCart, saveCart } from '../lib/cart-store'
import { classifyFailure, isOrderingOver, orderingEndOf, type FailureKind } from '../lib/failure'
import { billAsked } from '../lib/bill-request'
import { staffCalled } from '../lib/staff-call'
import { setLanguage, t } from '../i18n'
import { languageFromPhone, renameCart } from '../lib/language'
import {
  addToCart as addToCartLine,
  decrementCart as decrementCartLine,
  hasAgeCheckedDish,
  incrementCart as incrementCartLine,
  lineKey,
  NOTE_MAX_LENGTH,
  setNote,
  toPayload,
  toPreviewPayload,
  type Cart,
} from '../lib/cart'
import { cartAddon, cartMain, needsAgeQuestion } from '../lib/options'

/** The total is asked of the server this long after the last change of the cart. */
const PREVIEW_DELAY_MS = 300

// Same keys api.ts uses internally for sessionStorage persistence. api.ts
// doesn't expose a clear function (only get/store), so resetSession clears
// them directly here rather than changing api.ts's exported surface.
const SESSION_KEY = 'ury_order_session'
const CONTEXT_KEY = 'ury_order_context'
const TOKEN_KEY = 'ury_order_token'

function useQueryToken(): string | null {
  return tokenFromSearch(window.location.search)
}

/**
 * Owns all the stateful ordering logic shared across layouts: token
 * bootstrap, menu/order loading, cart management, order submission, and
 * bill requests. Layout components consume this hook and are responsible
 * only for rendering.
 *
 * Pass `initialContext` when the caller has already resolved a context
 * through some other bootstrap path (e.g. device-credential bootstrap for
 * a kiosk/tablet, done once in App.tsx before a layout is chosen) — this
 * skips the QR-token/session-resume bootstrap entirely and loads menu/order
 * directly against the given context, so a device only ever bootstraps once.
 */
export function useOrderingSession(initialContext?: OrderingContext) {
  const token = useQueryToken()
  const [context, setContext] = useState<OrderingContext | null>(null)
  const [menu, setMenu] = useState<MenuItem[]>([])
  const [order, setOrder] = useState<CustomerOrder | null>(null)
  const [cart, setCart] = useState<Cart>({})
  const [loading, setLoading] = useState(true)
  // the language of this session (the guest's choice, or the profile's default); the words of the page follow it
  const [language, setLanguageState] = useState<string>('ja')
  const [submitting, setSubmitting] = useState(false)
  // The red notice: a failure shows it, the next request that succeeds (and the guest's close button) takes it away.
  const [error, dispatchNotice] = useReducer(noticeReducer, null)
  const setError = useCallback(
    (text: string | null) => dispatchNotice(text === null ? { type: 'ok' } : { type: 'fail', text }),
    [],
  )
  const dismissError = useCallback(() => dispatchNotice({ type: 'dismiss' }), [])
  // The cart is kept for a reload of the page once it has been restored (lib/cart-store.ts): saving before that
  // would overwrite the stored cart with the empty one the page starts with.
  const [cartRestored, setCartRestored] = useState(false)
  const [billPressed, setBillPressed] = useState(false)
  const [staffPressed, setStaffPressed] = useState(false)
  const [staffStatus, setStaffStatus] = useState<OrderStatus | null>(null)
  const [paymentRequest, setPaymentRequest] = useState<PaymentRequestResult | null>(null)
  const [payingOnline, setPayingOnline] = useState(false)
  const [cartPreview, setCartPreview] = useState<CartPreview | null>(null)
  // the server could not give the total of the cart: the page says so instead of waiting for it
  // ('quantity': the cart has more than can be ordered at once, which the guest can mend; true: any other reason)
  const [previewFailed, setPreviewFailed] = useState<boolean | 'quantity'>(false)
  // why the ordering is over for this page (the table was closed ...): a notice replaces the menu and the cart
  const [closed, setClosed] = useState<FailureKind | null>(null)
  // the alcohol the guest is being asked about ("20歳以上ですか？"); it is not in the cart until the answer is yes
  const [ageQuestion, setAgeQuestion] = useState<{ item_name: string } | null>(null)
  // what goes in the cart once the guest has answered 「はい」 (a dish, or a dish with grade and toppings from the dialog)
  const pendingAdd = useRef<(() => void) | null>(null)
  // the card whose dialog (grades, toppings) is open
  const [optionsItem, setOptionsItem] = useState<MenuItem | null>(null)
  // asked once per session: after a yes the next alcohol goes straight in (the server keeps the answer too)
  const [ageConfirmed, setAgeConfirmed] = useState(false)

  // the page follows another part of a split bill (the bill it showed was printed, paid or cancelled): the guests are
  // told where the next dishes go, once, until they close the note
  const [billSwitch, setBillSwitch] = useState(false)
  const lastOrder = useRef<CustomerOrder | null>(null)
  useEffect(() => {
    if (billSwitched(lastOrder.current, order)) setBillSwitch(true)
    if (order?.invoice) lastOrder.current = order
  }, [order])
  const dismissBillSwitch = useCallback(() => setBillSwitch(false), [])

  const loadOrder = useCallback(async (session: string) => {
    const current = await getCurrentOrder(session)
    setOrder(current)
  }, [])

  // What a failed call means for the page. When the ordering is over (the table was closed or opened again
  // for the next guests, the shift is closed, the order is paid, the session ran out) the cart is dropped
  // and a notice replaces the menu: nothing more can be ordered from this page. Anything else is said in
  // words of the page (no connection, a problem of the server), never in the raw text of the server.
  const endOrdering = useCallback((kind: FailureKind) => {
    setCart({})
    setCartPreview(null)
    setPreviewFailed(false)
    setAgeQuestion(null)
    setError(null)
    setClosed(kind)
  }, [])

  const handleFailure = useCallback((err: unknown) => {
    const kind = classifyFailure(err)
    if (isOrderingOver(kind)) {
      endOrdering(kind)
    } else {
      if (kind === 'age') setAgeConfirmed(false) // the server has no answer of this guest: ask again
      setError(t(`errors.${kind}`))
    }
    return kind
  }, [endOrdering])

  const init = useCallback(async () => {
    setLoading(true)
    try {
      let ctx: OrderingContext
      // a session taken from the stored one (a reload) is tried first and replaced by a new one if the
      // server no longer accepts it (the table was opened again, the session expired)
      let resumed = false
      const stored = getStoredContext()
      if (initialContext) {
        ctx = initialContext
      } else if (token) {
        // The address keeps the code after a reload; a new session for every reload would forget the
        // age answer and the order of the guest.
        if (canResume(token, getStoredToken(), stored)) {
          ctx = stored
          resumed = true
        } else {
          ctx = await bootstrap(token)
        }
      } else {
        const storedContext = getStoredContext()
        if (storedContext) {
          // No fresh token in the URL (e.g. a bookmarked/refreshed page)
          // — reuse the full context saved at bootstrap time, not just
          // the session token, so capabilities/table/layout survive a
          // refresh too. The backend still rejects the session once it
          // actually expires.
          ctx = storedContext
        } else {
          setError(t('errors.no_code'))
          setLoading(false)
          return
        }
      }
      let menuResponse
      try {
        menuResponse = await getMenu(ctx.session)
      } catch (err) {
        if (!resumed || !token) throw err
        ctx = await bootstrap(token)
        menuResponse = await getMenu(ctx.session)
      }
      // The page speaks the language of the session: the profile's default for a new session (a tablet after the staff
      // opened the table again, a kiosk after its idle reset), what the guest chose for a resumed one. A phone that
      // scanned the code starts in its own language when the profile allows it.
      let sessionLanguage = menuResponse.language ?? ctx.language
      if (!resumed && !initialContext) {
        const wanted = languageFromPhone(
          navigator.languages ?? [navigator.language],
          (ctx.languages ?? []).map((entry) => entry.code),
          sessionLanguage,
          ctx.layout,
        )
        if (wanted !== sessionLanguage) {
          await setSessionLanguage(ctx.session, wanted)
          menuResponse = await getMenu(ctx.session)
          sessionLanguage = wanted
        }
      }
      if (sessionLanguage) {
        await setLanguage(sessionLanguage)
        setLanguageState(sessionLanguage)
      }
      setContext(ctx)
      const menuItems = menuResponse.items.filter((item) => !item.disabled)
      setMenu(menuItems)
      setCart(loadCart(sessionStorage, ctx.session, menuItems))
      setCartRestored(true)
      setAgeConfirmed(Boolean(menuResponse.age_confirmed))
      await loadOrder(ctx.session)
      setError(null) // the page works: a notice of an earlier problem is over
    } catch (err) {
      handleFailure(err)
    } finally {
      setLoading(false)
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialContext, token, handleFailure, setError])

  useEffect(() => {
    init()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  /**
   * Manual "start a fresh order" action — the MVP alternative to an
   * auto-idle-reset timer (not wired up yet). Always clears the cart and
   * any in-memory order/payment/bill state, and always clears both
   * sessionStorage keys so a stale session/context can never leak into the
   * next customer.
   *
   * For device-bootstrapped sessions (kiosk/tablet — `initialContext` was
   * passed to the hook) there's a durable device credential behind the
   * context, so we can immediately re-bootstrap a fresh session via `init`
   * without sending the customer back through a QR scan.
   *
   * For QR/link-based sessions there is no device credential to re-derive
   * a session from — clearing storage here means the next `init` run finds
   * neither a token override nor a stored context, so the hook falls back
   * to its normal "missing ordering code" error state and the customer (or
   * staff) must rescan/re-open the link. That is the correct outcome, not
   * a bug: a QR session's only source of truth is the token in the URL.
   */
  const resetSession = useCallback(() => {
    sessionStorage.removeItem(SESSION_KEY)
    sessionStorage.removeItem(CONTEXT_KEY)
    sessionStorage.removeItem(TOKEN_KEY)
    clearStoredCart(sessionStorage)
    lastOrder.current = null
    setBillSwitch(false)
    setCartRestored(false)
    setCart({})
    setOrder(null)
    setBillPressed(false)
    setPaymentRequest(null)
    setPayingOnline(false)
    setSubmitting(false)
    setError(null)
    setAgeConfirmed(false)
    setClosed(null)
    setPreviewFailed(false)
    setContext(null)
    setMenu([])
    init()
  }, [init])

  // The guest chose another language: the server keeps it, the words of the page change at once, and the dishes (menu,
  // cart, the order so far) are named in it. The cart keeps its quantities and notes.
  async function changeLanguage(next: string) {
    if (!context || next === language) return
    try {
      await setSessionLanguage(context.session, next)
      await setLanguage(next)
      setLanguageState(next)
      const menuResponse = await getMenu(context.session)
      const menuItems = menuResponse.items.filter((item) => !item.disabled)
      setMenu(menuItems)
      // the grades and toppings in the cart are not on the menu: their names come from the dialog of their dish
      const optionNames: Record<string, { item_name: string; label?: string }> = {}
      const cards = [...new Set(Object.values(cart).filter((e) => e.addons.length > 0 || e.card !== e.item.item).map((e) => e.card))]
      const products = await Promise.allSettled(cards.map((card) => getProduct(context.session, card)))
      for (const found of products) {
        if (found.status !== 'fulfilled') continue
        for (const grade of found.value.variants) {
          optionNames[grade.item_code] = { item_name: grade.item_name }
          for (const a of grade.addons) optionNames[a.item_code] = { item_name: a.item_name, label: a.label }
        }
        for (const a of found.value.addons) optionNames[a.item_code] = { item_name: a.item_name, label: a.label }
      }
      setCart((prev) => renameCart(prev, menuItems, optionNames))
      await loadOrder(context.session)
    } catch (err) {
      handleFailure(err)
    }
  }

  // the first alcohol of a session is asked about; after a yes the next ones are not
  function askAgeThen(name: string, add: () => void) {
    if (ageConfirmed) {
      add()
      return
    }
    pendingAdd.current = add
    setAgeQuestion({ item_name: name })
  }

  // a dish without grades or toppings goes in the cart at once (one of it)
  function addToCart(item: MenuItem) {
    const add = () => setCart((prev) => addToCartLine(prev, item))
    if (item.age_check) askAgeThen(item.item_name, add)
    else add()
  }

  // the card of the grid was touched: a dish with grades or toppings opens its dialog
  function selectItem(item: MenuItem) {
    if (item.has_options) setOptionsItem(item)
    else addToCart(item)
  }

  // 「カートに入れる」 of the dialog: the grade and the toppings (as many as the dish) go in the cart as one line
  function addLine(card: MenuItem, grade: Grade, addons: OptionItem[], qty: number, note: string) {
    const main = cartMain(card, grade)
    const lineAddons = addons.map(cartAddon)
    const add = () => {
      setCart((prev) => {
        const next = addToCartLine(prev, main, lineAddons, qty, card.item)
        return note.trim() ? setNote(next, lineKey(main.item, lineAddons), note.trim().slice(0, NOTE_MAX_LENGTH)) : next
      })
      setOptionsItem(null)
    }
    if (needsAgeQuestion(grade, addons)) askAgeThen(grade.item_name, add)
    else add()
  }

  // 「はい」 is recorded on the session at once (a reload before the order is sent does not ask again);
  // 「いいえ」 records nothing and nothing is put in the cart
  async function answerAge(yes: boolean) {
    const add = pendingAdd.current
    pendingAdd.current = null
    setAgeQuestion(null)
    if (!yes || !add || !context) return
    try {
      await confirmAge(context.session)
    } catch (err) {
      handleFailure(err)
      return
    }
    setAgeConfirmed(true)
    add()
  }

  function incrementCart(key: string) {
    setCart((prev) => incrementCartLine(prev, key))
  }

  function decrementCart(key: string) {
    setCart((prev) => decrementCartLine(prev, key))
  }

  function setCartNote(key: string, note: string) {
    setCart((prev) => setNote(prev, key, note))
  }

  const cartItems = Object.values(cart)
  const cartCount = cartItems.reduce((sum, entry) => sum + entry.qty, 0)

  // The total with the tax is the server's: the prices are not added up here. It is asked for when the cart
  // changes (and after an order is placed), and the last answer stays on the screen until the next one comes.
  const session = context?.session
  const cartKey = JSON.stringify(toPreviewPayload(cart))
  const orderKey = orderSignature(order)
  useEffect(() => {
    if (!session) return
    if (cartKey === '[]') {
      setCartPreview(null)
      setPreviewFailed(false)
      return
    }
    let current = true
    const timer = window.setTimeout(() => {
      previewCart(session, JSON.parse(cartKey))
        .then((preview) => {
          if (!current) return
          setCartPreview(preview)
          setPreviewFailed(false)
          setError(null) // the total came: an earlier "could not connect" is over
        })
        .catch((err) => {
          if (!current) return
          setCartPreview(null)
          // when the ordering is over a notice takes the place of the page; otherwise the total area says
          // that it has no total
          const kind = classifyFailure(err)
          if (isOrderingOver(kind)) {
            handleFailure(err)
            return
          }
          // the guest can mend this one, so say what it is
          if (kind === 'quantity') handleFailure(err)
          setPreviewFailed(kind === 'quantity' ? 'quantity' : true)
        })
    }, PREVIEW_DELAY_MS)
    return () => {
      current = false
      window.clearTimeout(timer)
    }
  }, [session, cartKey, orderKey, handleFailure, setError])

  // What the table has ordered changes from other phones and from the staff: ask again when the page comes back to
  // the front and about every 30 seconds. A problem of the network is not shown for this (the guest did nothing);
  // when the ordering turned out to be over the notice comes.
  const closedNow = closed !== null
  useEffect(() => {
    if (!session || closedNow) return
    return startAutoRefresh(async () => {
      try {
        const current = await getCurrentOrder(session)
        // the answer is given after the table was closed too (the order can be read): it says whether the ordering is over
        const over = orderingEndOf(current, { device: Boolean(initialContext) })
        if (over) endOrdering(over)
        else setOrder(current)
      } catch (err) {
        if (isOrderingOver(classifyFailure(err))) handleFailure(err)
      }
    })
  }, [session, closedNow, handleFailure, endOrdering, initialContext])

  // the guest's call for the staff: ask the server how it stands now and then, so the button comes back once the staff have been
  const callStaffOn = Boolean(context?.capabilities.call_staff_enabled)
  useEffect(() => {
    if (!session || closedNow || !callStaffOn) return
    let stopped = false
    const stop = startAutoRefresh(async () => {
      try {
        const status = await getStatus(session)
        if (!stopped) setStaffStatus(status)
      } catch {
        // the next look tries again
      }
    })
    return () => {
      stopped = true
      stop()
    }
  }, [session, closedNow, callStaffOn])

  // keep the cart for a reload of the page
  useEffect(() => {
    if (session && cartRestored) saveCart(sessionStorage, session, cart)
  }, [session, cart, cartRestored])
  const cartTotal = cartPreview?.rounded_total ?? null

  async function submitCart() {
    if (!context || cartItems.length === 0) return
    setSubmitting(true)
    setError(null)
    try {
      const payload = toPayload(cart, Boolean(context.capabilities.item_notes_enabled))
      // the answer is sent with an order that has alcohol; the server records it on the session
      const updated = await addItems(context.session, payload, ageConfirmed && hasAgeCheckedDish(cart))
      setOrder(updated)
      setCart({})
    } catch (err) {
      handleFailure(err)
    } finally {
      setSubmitting(false)
    }
  }

  async function handleRequestBill() {
    if (!context) return
    try {
      await requestBill(context.session)
      setBillPressed(true)
    } catch (err) {
      handleFailure(err)
    }
  }

  async function handleCallStaff() {
    if (!context) return
    try {
      await requestAssistance(context.session)
      setStaffPressed(true)
      setStaffStatus(null) // until the next look, the press counts
    } catch (err) {
      handleFailure(err)
    }
  }

  async function payOnline() {
    if (!context) return
    setPayingOnline(true)
    setError(null)
    try {
      const result = await createPaymentRequest(context.session)
      setPaymentRequest(result)
      if (result.payment_url) {
        window.location.href = result.payment_url
      }
    } catch (err) {
      handleFailure(err)
    } finally {
      setPayingOnline(false)
    }
  }

  return {
    context,
    language,
    changeLanguage,
    menu,
    order,
    cart,
    loading,
    submitting,
    error,
    // after a reload the order itself says it (the call is still there for the staff)
    billRequested: billAsked(order, billPressed),
    staffCalled: staffCalled(staffStatus, staffPressed),
    handleCallStaff,
    paymentRequest,
    payingOnline,
    addToCart,
    selectItem,
    addLine,
    optionsItem,
    closeOptions: () => setOptionsItem(null),
    incrementCart,
    decrementCart,
    setCartNote,
    submitCart,
    handleRequestBill,
    payOnline,
    resetSession,
    cartItems,
    cartCount,
    cartTotal,
    cartPreview,
    previewFailed,
    closed,
    dismissError,
    ageQuestion,
    answerAge,
    billSwitch,
    dismissBillSwitch,
  }
}

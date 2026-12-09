import React, { useState, useEffect } from 'react';
import { X, Percent, Coins } from 'lucide-react';
import { usePOSStore } from '../store/pos-store';
import { formatCurrency, call } from '@ury/core';
import { Button, Input, Dialog, DialogContent, showToast } from '@ury/ui';
import { defaultCashMode } from '../lib/payment-change';
import { canShowDiscount, friendlyError } from '../lib/pos-permissions';
import { useRootStore } from '../store/root-store';
import { t } from '../i18n';
import { drawerAfterPayment, finishPayment } from '../lib/drawer';
import { offerReceipt } from '../lib/receipt-offer';
import { printOrder } from '../lib/print';
import { stampNotice } from '../lib/stamp-duty';
import { checkPayments, paymentModeLabel, type PaymentRow } from '../lib/payment-change';
import { isAmountChangedError, previewOrderTotals, type OrderTotals } from '../lib/order-totals-api';


interface PaymentDialogProps {
  onClose: () => void;
  grandTotal: number;
  roundedTotal: number;
  invoice: string;
  customer: string;
  posProfile: string;
  table: string | null;
  tableLabel?: string | null;
  cashier: string;
  owner: string;
  fetchOrders: () => Promise<void>;
  clearSelectedOrder: () => void;
  discountPercentage?: number;
  /** The print format of this invoice (a merged bill has its own): the receipt offered after the payment is printed with it. */
  receiptFormat?: string | null;
}

const PaymentDialog: React.FC<PaymentDialogProps> = ({
  onClose,
  grandTotal,
  roundedTotal,
  invoice,
  customer,
  posProfile,
  table,
  tableLabel,
  cashier,
  owner,
  fetchOrders,
  clearSelectedOrder,
  discountPercentage,
  receiptFormat
}) => {
  const { paymentModes, paymentModeTypes, fetchPaymentModes, posProfile: storePosProfile } = usePOSStore();
  const permissions = useRootStore((state) => state.permissions);
  const [isProcessing, setIsProcessing] = useState(false);
  const [error, setError] = useState<string | null>(null);
  
  const [discountValue, setDiscountValue] = useState<string>(discountPercentage ? String(discountPercentage) : '');
  // The percentage the person applied; until then the order's own discount counts.
  const [appliedPercentage, setAppliedPercentage] = useState<number | null>(null);
  // Every amount comes from the server (tax and rounding are calculated there).
  const [totals, setTotals] = useState<OrderTotals | null>(null);
  // Bumped to read the amount due again; `amountChanged` asks the cashier to confirm the new one.
  const [reloadKey, setReloadKey] = useState(0);
  const [amountChanged, setAmountChanged] = useState(false);
  const [paymentInputs, setPaymentInputs] = useState<{ [mode: string]: string }>({});

  useEffect(() => {
    fetchPaymentModes();
  }, [fetchPaymentModes]);

  useEffect(() => {
    let cancelled = false;
    previewOrderTotals(invoice, appliedPercentage)
      .then((result) => {
        if (cancelled) return;
        setTotals(result);
        setError(null);
        if (appliedPercentage === null && result.discount_percentage > 0) {
          setDiscountValue(String(result.discount_percentage));
        }
      })
      .catch((err) => {
        if (!cancelled) setError(friendlyError(err, t('errors.payment_failed'), (key: string) => t(key)));
      });
    return () => {
      cancelled = true;
    };
  }, [invoice, appliedPercentage, reloadKey]);

  const handleApplyDiscount = () => {
    const value = parseFloat(discountValue);
    if (isNaN(value) || value <= 0) {
      setError(t('errors.invalid_discount'));
      return;
    }
    if (value > 100) {
      setError(t('errors.discount_exceeds_max'));
      return;
    }
    setAppliedPercentage(value);
    setError(null);
  };

  // Order summary: what the server calculated (the props are shown until it answers)
  const finalTotal = totals ? totals.rounded_total : roundedTotal;
  const adjustment = totals ? totals.rounded_total - totals.grand_total : roundedTotal - grandTotal;
  const showAdjustment = Math.abs(adjustment) > 0.001;
  // The tables as the server reads them now (the list this dialog was opened from may be old)
  const shownTableLabel = totals?.table_label ?? tableLabel;
  const discountPercentageToSend = appliedPercentage ?? totals?.discount_percentage ?? discountPercentage ?? 0;

  // Calculate split payment total
  const payments = paymentModes
    .map((mode: any) => {
      const id = typeof mode === 'string' ? mode : mode.id;
      const amount = parseFloat(paymentInputs[id] || '');
      return amount > 0 ? { mode_of_payment: id, amount } : null;
    })
    .filter(Boolean);
  const paymentsTotal = payments.reduce((sum, p: any) => sum + p.amount, 0);
  // Money over the amount due is change, and change is only given in cash
  const check = checkPayments(payments as PaymentRow[], finalTotal, paymentModeTypes);
  // cash of 50,000 yen or more without the tax: the paper receipt needs a 収入印紙 (the cashier is told before paying)
  const stamp = stampNotice(payments as PaymentRow[], paymentModeTypes, finalTotal, totals?.net_total ?? finalTotal);
  const shortfall = check.short;
  const isShort = shortfall > 0.005;
  const changeNotCash = check.error === 'change_not_cash';

  useEffect(()=>{
    const defaultPaymentMode=defaultCashMode(paymentModes, paymentModeTypes)
    //only one payment mode should be present, then autofill the final amount, if not do not fill
    const otherPaymentModesNotEntered=Object.keys(paymentInputs).length<=1;
    // after the amount changed the cashier enters the money again: never fill in the new amount
    if(!amountChanged && finalTotal && paymentModes && defaultPaymentMode && otherPaymentModesNotEntered){
      //the default payment mode is the cash one, if the profile has it
      setPaymentInputs((prev)=>({ 
        ...prev,
        [defaultPaymentMode]:String(finalTotal) 
      }))
    }
  },[finalTotal,paymentModes])

  // Helper to calculate remaining balance
  const getRemainingBalance = (currentId: string) => {
    const totalEntered = Object.entries(paymentInputs)
      .filter(([id]) => id !== currentId)
      .reduce((sum, [_, val]) => sum + (parseFloat(val) || 0), 0);
    return Math.max(0, finalTotal - totalEntered);
  };

  // Handler for input focus to auto-fill remaining balance
  const handlePaymentInputFocus = (id: string) => {
    setPaymentInputs(inputs => {
      // Only auto-fill if the field is empty or zero
      if (!inputs[id] || parseFloat(inputs[id]) === 0) {
        const remaining = getRemainingBalance(id);
        return { ...inputs, [id]: remaining > 0 ? String(remaining) : '' };
      }
      return inputs;
    });
  };

  const handlePayment = async () => {
    setIsProcessing(true);
    setError(null);
    setAmountChanged(false);
    try {
      await call.post('ury.ury.doctype.ury_order.ury_order.make_invoice', {
        additionalDiscount: discountPercentageToSend > 0 ? discountPercentageToSend : null,
        // the amount this dialog shows: refused by the server when the bill has changed since
        expected_total: finalTotal,
        cashier,
        customer,
        invoice,
        owner,
        payments,
        pos_profile: posProfile,
        table,
      });
      showToast.success(t('payment.success', { amount: formatCurrency(paymentsTotal) }));
      // the window closes at once; the drawer opens in the background (cash in or change out) and a drawer that does not open is a
      // red message that stays, with the table's name: the payment stays paid
      finishPayment({
        openDrawer: storePosProfile?.print_type === 'server' && invoice ? () => drawerAfterPayment(invoice, undefined, t('drawer.failed')) : null,
        notify: (message, id) => showToast.errorStay(message, id),
        onClosed: onClose,
        // the receipt is not printed by itself: the cashier is offered it for a few seconds (a failure is a red message that stays)
        offerReceipt: () =>
          offerReceipt({
            invoice,
            table: tableLabel || table || null,
            print: async () => {
              if (!storePosProfile) throw new Error(t('errors.receipt_no_profile'));
              await printOrder({ orderId: invoice, posProfile: storePosProfile, printFormat: receiptFormat });
            },
            show: (message, button, press, id) => showToast.withAction(message, button, press, id),
            notifyFailure: (message, id) => showToast.errorStay(message, id),
            texts: {
              offer: (name) => t('payment.receipt_offer', { name }),
              button: t('payment.receipt_button'),
              failed: (reason) => t('errors.receipt_failed', { reason }),
            },
          }),
        table,
        invoice,
      });
      clearSelectedOrder();
      await fetchOrders();
    } catch (err) {
      console.error('Payment failed:', err);
      if (isAmountChangedError(err)) {
        // Nothing was paid: show the new amount due and ask the cashier to confirm it.
        setPaymentInputs({});
        setAmountChanged(true);
        setReloadKey((key) => key + 1);
        // the order list behind the dialog is old as well
        await fetchOrders();
        return;
      }
      // parseFrappeError extracts human-readable message from _server_messages (e.g. stock validation error)
      setError(friendlyError(err, t('errors.payment_failed'), (key: string) => t(key)));
    } finally {
      setIsProcessing(false);
    }
  };

  return (
    <Dialog open={true} onOpenChange={onClose}>
      <DialogContent variant="xlarge" className="bg-white w-full max-w-4xl max-h-dialog-max-h flex flex-col md:flex-row p-0" showCloseButton={false}>
        {/* Left Column - Discount and Payment Mode */}
        <div className="md:w-1/2 p-6 border-b md:border-b-0 md:border-r border-gray-200 overflow-y-auto">
          <div className="flex justify-between items-center mb-6">
            <h2 className="text-2xl font-bold text-gray-900">{t('payment.title')}</h2>
            <Button
              onClick={onClose}
              variant="ghost"
              size="icon"
              className="p-2"
            >
              <X className="w-5 h-5" />
            </Button>
          </div>

          {/* Discount Section (conditional) */}
          {canShowDiscount(permissions, storePosProfile?.enable_discount) && (
            <div className="space-y-4 mb-6">
              <h3 className="text-lg font-semibold flex items-center gap-2">
                <Percent className="w-5 h-5" />
                {t('payment.apply_discount')}
              </h3>
              <div className="flex gap-2">
                <Input
                  type="number"
                  value={discountValue}
                  onChange={(e) => setDiscountValue(e.target.value)}
                  placeholder={t('payment.discount_placeholder')}
                  size="sm"
                  className="flex-1"
                />
                <Button
                  onClick={handleApplyDiscount}
                  variant="default"
                  size="sm"
                >
                  {t('common.apply')}
                </Button>
              </div>
            </div>
          )}

          {/* Payment Methods Section - Split Payment */}
          <div className="space-y-4 mb-6">
            <h3 className="text-lg font-semibold">{t('payment.payment_methods')}</h3>
            <div className="grid grid-cols-1 gap-3">
              {paymentModes.map((mode: any) => {
                const id = typeof mode === 'string' ? mode : mode.id;
                return (
                  <div key={id} className="flex items-center gap-3">
                    <span className="w-24 font-medium">{paymentModeLabel(typeof mode === 'string' ? mode : mode.name, paymentModeTypes, t('payment.cash'), id)}</span>
                    <Input
                      type="number"
                      min="0"
                      step="0.01"
                      value={paymentInputs[id] || ''}
                      onChange={e => setPaymentInputs(inputs => ({ ...inputs, [id]: e.target.value }))}
                      onFocus={() => handlePaymentInputFocus(id)}
                      placeholder={t('payment.amount_placeholder')}
                      className="flex-1"
                      size="sm"
                      disabled={isProcessing}
                    />
                  </div>
                );
              })}
            </div>
            <div className="flex justify-between mt-2 text-sm">
              <span className="font-medium">{t('payment.total_entered')}</span>
              <span className={`${isShort ? 'text-amber-700' : 'text-green-600'} font-semibold flex items-center gap-1`}>
                {formatCurrency(paymentsTotal)} / {formatCurrency(finalTotal)}
                {check.change > 0 && !changeNotCash && (
                  <span className="text-yellow-700 font-semibold">
                    <Coins className="inline w-4 h-4 ml-1 text-yellow-500" />
                    <span className="text-yellow-500 font-bold ml-1">{formatCurrency(check.change)}</span>
                  </span>
                )}
              </span>
            </div>
            {isShort && (
              <p role="status" className="text-amber-700 text-sm font-medium">
                {t('payment.short_by', { amount: formatCurrency(shortfall) })}
              </p>
            )}
            {check.change > 0 && !changeNotCash && (
              <p className="text-yellow-700 text-sm font-medium">
                {t('payment.change_due', { amount: formatCurrency(check.change) })}
              </p>
            )}
            {stamp.needed && (
              <p role="status" data-testid="stamp-notice" className="rounded-md bg-amber-50 px-3 py-2 text-sm font-medium text-amber-900">
                {t('payment.stamp_notice', { amount: formatCurrency(stamp.netCash) })}
              </p>
            )}
            {changeNotCash && (
              <p role="alert" className="text-red-600 text-sm font-medium">
                {t('payment.change_not_cash', { amount: formatCurrency(check.change) })}
              </p>
            )}
          </div>
        </div>

        {/* Right Column - Order Summary and Pay Button */}
        <div className="md:w-1/2 p-6 overflow-y-auto">
          {amountChanged && (
            <div className="mb-4 p-3 bg-amber-50 border border-amber-200 rounded-lg" role="alert">
              <p className="text-amber-800 text-sm font-medium">
                {t('payment.amount_changed', { amount: formatCurrency(finalTotal) })}
              </p>
            </div>
          )}

          {/* Error Message */}
          {error && (
            <div className="mb-4 p-3 bg-red-50 border border-red-200 rounded-lg">
              <p className="text-red-700 text-sm">{error}</p>
            </div>
          )}

          {/* Order Summary */}
          <div className="space-y-3 mb-6">
            <h3 className="text-lg font-semibold">{t('payment.order_summary')}</h3>
            {shownTableLabel && (
              <div className="flex justify-between text-sm">
                <span className="text-gray-600">{t('tables.table_name')}</span>
                <span className="font-medium">{shownTableLabel}</span>
              </div>
            )}
            <div className="space-y-2 text-sm">
              {/* Items without tax, the discount, the tax of each rate */}
              <div className="flex justify-between">
                <span className="text-gray-600">{t('payment.subtotal')}</span>
                <span>{formatCurrency(totals ? totals.total : grandTotal)}</span>
              </div>
              {totals && totals.discount_amount > 0 && (
                <div className="flex justify-between text-green-600">
                  <span>{t('payment.discount')}</span>
                  <span>-{formatCurrency(totals.discount_amount)}</span>
                </div>
              )}
              {totals?.taxes.map((tax) => (
                <div key={tax.account_head}>
                  {(tax.discount_amount ?? 0) > 0 && (
                    <>
                      <div className="flex justify-between text-gray-600">
                        <span>{t(totals.inclusive ? 'payment.tax_before_discount_inclusive' : 'payment.tax_before_discount', { rate: tax.rate })}</span>
                        <span>{formatCurrency(tax.gross_amount ?? 0)}</span>
                      </div>
                      <div className="flex justify-between text-gray-600">
                        <span>{t('payment.tax_discount', { rate: tax.rate })}</span>
                        <span>-{formatCurrency(tax.discount_amount ?? 0)}</span>
                      </div>
                    </>
                  )}
                  <div className="flex justify-between">
                    <span className="text-gray-600">
                      {totals.inclusive ? t('payment.tax_line_inclusive', { rate: tax.rate }) : t('payment.tax_line', { rate: tax.rate, base: formatCurrency(tax.taxable_amount) })}
                    </span>
                    <span>{formatCurrency(tax.tax_amount)}</span>
                  </div>
                </div>
              ))}
              {/* Adjustment (if any) */}
              {showAdjustment && (
                <div className="flex justify-between text-blue-600">
                  <span>{t('payment.adjustment')}</span>
                  <span>{adjustment > 0 ? '+' : ''}{formatCurrency(adjustment)}</span>
                </div>
              )}
              {/* Final Total (Rounded) */}
              <div className="border-t pt-2">
                <div className="flex justify-between font-semibold text-lg">
                  <span>{t('payment.total')}</span>
                  <span>{formatCurrency(finalTotal)}</span>
                </div>
              </div>
            </div>
          </div>

          {/* Payment Button */}
          <Button
            onClick={handlePayment}
            disabled={isProcessing || payments.length === 0 || isShort || changeNotCash}
            variant={isProcessing || payments.length === 0 || isShort || changeNotCash ? "secondary" : "default"}
            className="w-full"
          >
            {isProcessing ? t('payment.processing') : t('payment.pay_button', { amount: formatCurrency(paymentsTotal > 0 ? paymentsTotal : finalTotal) })}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
};

export default PaymentDialog; 
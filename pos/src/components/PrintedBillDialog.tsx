import { Button, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@ury/ui';
import { t } from '../i18n';

interface PrintedBillDialogProps {
  /** The printed, unpaid bills of the table; null while there is nothing to ask. */
  invoices: string[] | null;
  onClose: () => void;
  onNewGuests: () => void;
}

/**
 * Asked when an order would become a second bill on a table whose bill is printed and not paid. Closing is the
 * safe answer (nothing was saved); an addition of the same guests is made from the printed bill in the order list.
 */
const PrintedBillDialog = ({ invoices, onClose, onNewGuests }: PrintedBillDialogProps) => (
  <Dialog open={invoices !== null} onOpenChange={(open) => !open && onClose()}>
    <DialogContent size="sm" showCloseButton onClose={onClose}>
      <DialogHeader>
        <DialogTitle>{t('printed_bill.title')}</DialogTitle>
        <DialogDescription>{t('printed_bill.description', { invoices: (invoices ?? []).join(', ') })}</DialogDescription>
      </DialogHeader>
      <p className="px-6 text-sm text-gray-700">{t('printed_bill.same_guests')}</p>
      <DialogFooter>
        <Button variant="outline" onClick={onNewGuests}>
          {t('printed_bill.new_guests')}
        </Button>
        <Button onClick={onClose}>{t('printed_bill.close')}</Button>
      </DialogFooter>
    </DialogContent>
  </Dialog>
);

export default PrintedBillDialog;

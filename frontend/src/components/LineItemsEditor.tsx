import { useEffect, useId, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { AppIcon } from '@/components/AppIcon';
import type { Item } from '../types/contract';
import { formatVnd } from '../utils/money';

interface LineItemsEditorProps {
  items: Item[];
  onChange: (nextItems: Item[]) => void;
  onApplyTotal?: (sumVnd: number) => void;
  invoiceAmountVnd?: number;
}

/** Normalize editable line items before sending them to the backend API. */
export function sanitizeLineItems(items: Item[]): Item[] {
  return items
    .filter((it) => it.name.trim().length > 0 && Number(it.quantity) > 0)
    .map((it) => {
      const qty = Number(it.quantity) || 1;
      const price = Math.max(0, Math.round(Number(it.unit_price_vnd) || 0));
      return {
        name: it.name.trim(),
        unit: (it.unit || 'Đơn vị').trim(),
        quantity: qty,
        unit_price_vnd: price,
        line_total_vnd: Math.max(0, Math.round(qty * price)),
      };
    });
}

/**
 * Editable line-item list for invoices/receipts so merchants can correct AI-extracted
 * item names, units, quantities, and unit prices (reflecting directly into Excel S2d-HKD).
 */
export function LineItemsEditor({
  items,
  onChange,
  onApplyTotal,
  invoiceAmountVnd,
}: LineItemsEditorProps) {
  const baseId = useId();
  const [qtyDrafts, setQtyDrafts] = useState<Record<number, string>>({});
  const [priceDrafts, setPriceDrafts] = useState<Record<number, string>>({});

  useEffect(() => {
    setQtyDrafts({});
    setPriceDrafts({});
  }, [items.length]);
  const totalSum = items.reduce((acc, it) => acc + (Number(it.line_total_vnd) || 0), 0);
  const hasMismatch =
    items.length > 0 &&
    totalSum > 0 &&
    typeof invoiceAmountVnd === 'number' &&
    invoiceAmountVnd > 0 &&
    Math.abs(totalSum - invoiceAmountVnd) > 0;

  const updateRow = (idx: number, patch: Partial<Item>) => {
    const next = items.map((it, i) => {
      if (i !== idx) return it;
      const merged = { ...it, ...patch };
      const qty = Math.max(0, Number(merged.quantity) || 0);
      const price = Math.max(0, Math.round(Number(merged.unit_price_vnd) || 0));
      return {
        ...merged,
        quantity: qty,
        unit_price_vnd: price,
        line_total_vnd: Math.max(0, Math.round(qty * price)),
      };
    });
    onChange(next);
  };

  const addRow = () => {
    onChange([
      ...items,
      { name: '', unit: 'Đơn vị', quantity: 1, unit_price_vnd: 0, line_total_vnd: 0 },
    ]);
  };

  const removeRow = (idx: number) => {
    onChange(items.filter((_, i) => i !== idx));
  };

  return (
    <div className="space-y-2.5 rounded-xl border border-border bg-muted/40 p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="inline-flex items-center gap-1.5 text-xs font-bold text-foreground">
          <AppIcon name="receipt_long" className="text-sm text-brand-ink" />
          Danh sách mặt hàng ({items.length} dòng)
        </span>
        <Button type="button" variant="outline" size="sm" onClick={addRow} className="font-bold">
          + Thêm dòng hàng
        </Button>
      </div>

      {items.length === 0 ? (
        <p className="text-xs text-muted-foreground">
          Chưa có dòng hàng hóa chi tiết. Bấm "+ Thêm dòng hàng" nếu muốn ghi chi tiết lên sổ kho S2d-HKD.
        </p>
      ) : (
        <div className="space-y-2">
          {items.map((item, idx) => {
            const nameId = `${baseId}-name-${idx}`;
            const unitId = `${baseId}-unit-${idx}`;
            const qtyId = `${baseId}-qty-${idx}`;
            const priceId = `${baseId}-price-${idx}`;
            return (
              <div
                key={idx}
                className="grid grid-cols-1 gap-2 rounded-lg border border-border/70 bg-card p-2.5 sm:grid-cols-12 sm:items-end"
              >
                <div className="sm:col-span-4">
                  <label htmlFor={nameId} className="block text-xs font-semibold text-muted-foreground">
                    Tên mặt hàng #{idx + 1}
                  </label>
                  <Input
                    id={nameId}
                    type="text"
                    value={item.name}
                    placeholder="VD: Gạo ST25, Cà phê hạt..."
                    onChange={(e) => updateRow(idx, { name: e.target.value })}
                    className="mt-0.5 h-10 text-base font-semibold sm:h-8 sm:text-xs"
                  />
                </div>
                <div className="grid grid-cols-2 gap-2 sm:col-span-6 sm:grid-cols-3">
                  <div>
                    <label htmlFor={unitId} className="block text-xs font-semibold text-muted-foreground">
                      ĐVT
                    </label>
                    <Input
                      id={unitId}
                      type="text"
                      value={item.unit ?? 'Đơn vị'}
                      placeholder="kg, hộp..."
                      onChange={(e) => updateRow(idx, { unit: e.target.value })}
                      className="mt-0.5 h-10 text-base sm:h-8 sm:text-xs"
                    />
                  </div>
                  <div>
                    <label htmlFor={qtyId} className="block text-xs font-semibold text-muted-foreground">
                      Số lượng
                    </label>
                    <Input
                      id={qtyId}
                      type="number"
                      min={0.01}
                      step="any"
                      value={qtyDrafts[idx] !== undefined ? qtyDrafts[idx] : String(item.quantity)}
                      onChange={(e) => {
                        const raw = e.target.value;
                        setQtyDrafts((prev) => ({ ...prev, [idx]: raw }));
                        const parsed = Number.parseFloat(raw);
                        if (Number.isFinite(parsed) && parsed >= 0) {
                          updateRow(idx, { quantity: parsed });
                        } else if (raw === '') {
                          updateRow(idx, { quantity: 0 });
                        }
                      }}
                      onBlur={() =>
                        setQtyDrafts((prev) => {
                          const next = { ...prev };
                          delete next[idx];
                          return next;
                        })
                      }
                      className="mt-0.5 h-10 font-mono text-base sm:h-8 sm:text-xs"
                    />
                  </div>
                  <div className="col-span-2 sm:col-span-1">
                    <label htmlFor={priceId} className="block text-xs font-semibold text-muted-foreground">
                      Đơn giá (đ)
                    </label>
                    <Input
                      id={priceId}
                      type="number"
                      min={0}
                      step={1}
                      value={priceDrafts[idx] !== undefined ? priceDrafts[idx] : String(item.unit_price_vnd)}
                      onChange={(e) => {
                        const raw = e.target.value;
                        setPriceDrafts((prev) => ({ ...prev, [idx]: raw }));
                        const parsed = Number.parseInt(raw, 10);
                        if (Number.isFinite(parsed) && parsed >= 0) {
                          updateRow(idx, { unit_price_vnd: parsed });
                        } else if (raw === '') {
                          updateRow(idx, { unit_price_vnd: 0 });
                        }
                      }}
                      onBlur={() =>
                        setPriceDrafts((prev) => {
                          const next = { ...prev };
                          delete next[idx];
                          return next;
                        })
                      }
                      className="mt-0.5 h-10 font-mono text-base sm:h-8 sm:text-xs"
                    />
                  </div>
                </div>
                <div className="flex items-center justify-between gap-2 sm:col-span-2 sm:justify-end">
                  <span className="font-mono text-xs font-bold text-brand-ink tabular-nums">
                    {formatVnd(item.line_total_vnd)}
                  </span>
                  <button
                    type="button"
                    onClick={() => removeRow(idx)}
                    title="Xóa dòng hàng này"
                    aria-label={`Xóa dòng hàng ${idx + 1}`}
                    className="inline-flex h-9 w-9 cursor-pointer items-center justify-center rounded-lg text-crimson-ink hover:bg-red-50 sm:h-8 sm:w-8 dark:hover:bg-red-950/60"
                  >
                    <AppIcon name="delete_forever" className="text-sm" />
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {items.length > 0 && (
        <div className="space-y-1.5 border-t border-border/60 pt-2 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-muted-foreground">
              Cộng danh sách hàng:{' '}
              <strong className="font-mono text-brand-ink tabular-nums">
                {formatVnd(totalSum)}
              </strong>
            </span>
            {onApplyTotal && totalSum > 0 && (
              <button
                type="button"
                onClick={() => onApplyTotal(totalSum)}
                className="min-h-8 cursor-pointer px-1 text-xs font-bold text-emerald-ink hover:underline"
              >
                Lấy làm tổng tiền hóa đơn
              </button>
            )}
          </div>
          {hasMismatch && (
            <p className="font-medium text-amber-ink">
              Tổng các dòng hàng ({formatVnd(totalSum)}) đang lệch so với tổng tiền nhập (
              {formatVnd(invoiceAmountVnd)}). Anh/chị kiểm tra lại hoặc bấm "Lấy làm tổng tiền hóa đơn".
            </p>
          )}
        </div>
      )}
    </div>
  );
}

import { useId, useState } from 'react';
import { motion } from 'motion/react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Separator } from '@/components/ui/separator';
import { api } from '../api/endpoints';
import { LineItemsEditor } from '../components/LineItemsEditor';
import { formatWarningCode, vi } from '../i18n/vi';
import type { Item, Transaction } from '../types/contract';
import { formatDateVi, formatVnd, parseVndInput } from '../utils/money';
import { toggleSpeakVietnamese, useSpeakingId } from '../utils/speech';
import { AppIcon } from '@/components/AppIcon';

interface ReviewPageProps {
  allTransactions: Transaction[];
  onUpdated: () => void;
}

export function ReviewPage({ allTransactions, onUpdated }: ReviewPageProps) {
  const reviewItems = allTransactions.filter((t) => t.status === 'needs_review');
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editAmount, setEditAmount] = useState<string>('');
  const [editCounterparty, setEditCounterparty] = useState<string>('');
  const [editItems, setEditItems] = useState<Item[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [brokenImgIds, setBrokenImgIds] = useState<Record<string, boolean>>({});
  const [reviewError, setReviewError] = useState<string | null>(null);
  const speakingId = useSpeakingId();
  const uid = useId();

  const handleConfirm = async (tx: Transaction, mergeIntoDuplicate: boolean) => {
    setBusyId(tx.id);
    setReviewError(null);
    try {
      await api.confirmTransaction(tx.id, mergeIntoDuplicate);
      onUpdated();
    } catch (err) {
      setReviewError((err as Error).message || 'Không thể xác nhận chứng từ này.');
    } finally {
      setBusyId(null);
    }
  };

  const handleReject = async (txId: string) => {
    setBusyId(txId);
    setReviewError(null);
    try {
      await api.rejectTransaction(txId, 'Chủ hộ bỏ qua chứng từ trùng/sai');
      onUpdated();
    } catch (err) {
      setReviewError((err as Error).message || 'Không thể bỏ qua chứng từ này.');
    } finally {
      setBusyId(null);
    }
  };

  const isMissingAmountTx = (tx: Transaction) =>
    tx.amount_vnd === 1000 &&
    tx.warnings.some((w) => w.code === 'MISSING_FIELD' && w.message.includes('số tiền'));

  const startEdit = (tx: Transaction) => {
    setEditingId(tx.id);
    setEditAmount(isMissingAmountTx(tx) ? '' : String(tx.amount_vnd));
    setEditCounterparty(tx.counterparty || '');
    setEditItems(tx.items ? tx.items.map((it) => ({ ...it })) : []);
  };

  const saveEditAndConfirm = async (txId: string) => {
    setReviewError(null);
    const amt = parseVndInput(editAmount);
    if (!Number.isFinite(amt) || amt <= 0) {
      setReviewError('Vui lòng nhập số tiền dương hợp lệ lớn hơn 0 đ trước khi lưu và ghi sổ.');
      return;
    }
    setBusyId(txId);
    try {
      const cleanedItems = editItems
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
      await api.patchTransaction(txId, {
        amount_vnd: amt,
        counterparty: editCounterparty.trim() ? editCounterparty.trim() : null,
        items: cleanedItems,
      });
      await api.confirmTransaction(txId, false);
      setEditingId(null);
      onUpdated();
    } catch (err) {
      setReviewError((err as Error).message || 'Không thể lưu chỉnh sửa.');
    } finally {
      setBusyId(null);
    }
  };

  if (reviewItems.length === 0) {
    return (
      <Card className="p-10 text-center">
        <AppIcon name="task_alt" className="mx-auto text-5xl text-emerald-ink" />
        <h2 className="font-heading mt-3 text-xl font-bold text-foreground">
          Tất cả chứng từ đã được kiểm tra rõ ràng
        </h2>
        <p className="mx-auto mt-1 max-w-md text-sm text-muted-foreground">
          Hiện không có hóa đơn hay chuyển khoản nào nghi trùng hoặc bất thường cần hỏi lại anh/chị.
        </p>
      </Card>
    );
  }

  return (
    <div className="space-y-5">
      {reviewError && (
        <div
          role="alert"
          className="rounded-xl border border-red-200 bg-red-50 px-4 py-3 text-xs font-semibold text-crimson-ink dark:border-red-500/35 dark:bg-red-950/50"
        >
          {reviewError}
        </div>
      )}

      <Card className="border-crimson-ink/25 bg-gradient-to-r from-[#FFF8F8] via-white to-[#FFF8F8] p-4 shadow-xs sm:p-5 dark:border-red-500/30 dark:from-red-950/35 dark:via-card dark:to-red-950/35">
        <div className="flex items-start gap-3">
          <div className="relative mt-0.5 flex h-9 w-9 shrink-0 items-center justify-center rounded-xl bg-red-100 text-crimson-ink dark:bg-red-950/70">
            <AppIcon name="notification_important" className="text-xl" />
            <span className="audit-live-dot -top-1 -right-1 absolute h-2.5 w-2.5 rounded-full bg-destructive" />
          </div>
          <div className="min-w-0">
            <h2 className="font-heading text-lg font-bold text-foreground">
              Keiki cần hỏi lại anh/chị ({reviewItems.length} chứng từ)
            </h2>
            <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
              Khi phát hiện dấu hiệu trùng hóa đơn với chuyển khoản hoặc giá nhập tăng bất thường,
              Keiki tạm giữ chứng từ để anh/chị xác nhận trước khi ghi vào sổ chính thức.
            </p>
          </div>
        </div>
      </Card>

      {reviewItems.map((tx, index) => {
        const isCrossDup = tx.warnings.some((w) => w.code === 'CROSS_DUPLICATE');
        const origTx = tx.duplicate_of_id
          ? allTransactions.find((x) => x.id === tx.duplicate_of_id)
          : null;
        const counterpartyInputId = `${uid}-cp-${tx.id}`;
        const amountInputId = `${uid}-amt-${tx.id}`;
        const parsedEditAmt = parseInt(editAmount.replace(/[^\d]/g, ''), 10) || tx.amount_vnd;

        return (
          <motion.div
            key={tx.id}
            initial={{ opacity: 0, y: 16, scale: 0.985 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            transition={{ duration: 0.36, delay: Math.min(index * 0.08, 0.32), ease: [0.16, 1, 0.3, 1] }}
          >
          <Card className="card-interactive gap-0 overflow-hidden border-crimson-ink/45 py-0 shadow-sm dark:border-red-500/40">
            {/* Proactive Question Header with Read-Aloud Button */}
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-border bg-highlight-surface p-4 sm:p-5">
              <div className="min-w-0 flex-1">
                <h3 className="font-heading text-base font-bold leading-snug text-foreground">
                  "{tx.clarification_question || tx.warnings[0]?.message}"
                </h3>
                <div className="mt-2 flex flex-wrap items-center gap-2">
                  <Badge variant="destructive" className="font-mono text-xs">
                    Chứng từ #{index + 1} / {reviewItems.length}
                  </Badge>
                  <span className="text-xs font-medium text-foreground/80">
                    Câu hỏi xác minh tự động từ Keiki
                  </span>
                </div>
              </div>
              {(() => {
                const speakKey = `review:${tx.id}`;
                const isSpeakingThis = speakingId === speakKey;
                return (
                  <Button
                    type="button"
                    size="sm"
                    variant={isSpeakingThis ? 'destructive-solid' : 'default'}
                    onClick={() =>
                      void toggleSpeakVietnamese(
                        tx.clarification_question || tx.warnings[0]?.message || '',
                        speakKey
                      )
                    }
                    className="h-9 shrink-0 font-bold"
                  >
                    <AppIcon name={isSpeakingThis ? 'stop_circle' : 'volume_up'} className="text-lg" />
                    {isSpeakingThis ? 'Dừng đọc' : vi.actions.speakAloud}
                  </Button>
                );
              })()}
            </div>

            <div className="grid grid-cols-1 gap-5 p-4 sm:p-5 lg:grid-cols-12">
              {/* Left: Original Document Image Preview */}
              <div className="min-w-0 lg:col-span-5">
                {tx.document_id ? (
                  <div className="overflow-hidden rounded-xl bg-muted/55 p-3">
                    <div className="mb-2 flex flex-wrap items-center justify-between gap-2 text-xs font-bold text-muted-foreground">
                      <span className="font-mono">{tx.document_id}</span>
                      <Badge variant="outline" className="text-brand-ink">
                        {tx.document_mime?.startsWith('audio/')
                          ? 'File ghi âm giọng nói'
                          : tx.document_mime?.startsWith('text/') || (tx.transcript && !tx.document_mime?.startsWith('image/'))
                            ? 'Lệnh giọng nói / văn bản'
                            : tx.payment_method === 'transfer'
                              ? 'Ảnh chuyển khoản'
                              : 'Ảnh hóa đơn giấy'}
                      </Badge>
                    </div>
                    {tx.document_mime?.startsWith('audio/') ? (
                      <div className="space-y-3 rounded-lg border border-border bg-card p-4">
                        <div className="flex items-center gap-2 text-xs font-bold text-brand-ink">
                          <AppIcon name="graphic_eq" className="text-lg" />
                          <span>Nghe lại đoạn ghi âm gốc</span>
                        </div>
                        <audio
                          controls
                          preload="metadata"
                          src={`/api/documents/${tx.document_id}/file`}
                          className="w-full"
                        />
                        {tx.transcript && (
                          <p className="rounded-lg bg-muted/60 p-2.5 text-xs italic text-foreground">
                            "{tx.transcript}"
                          </p>
                        )}
                      </div>
                    ) : tx.document_mime?.startsWith('text/') || (brokenImgIds[tx.id] && tx.transcript) ? (
                      <div className="space-y-2 rounded-lg border border-brand-ink/20 bg-card p-4">
                        <div className="flex items-center gap-2 text-xs font-bold text-brand-ink">
                          <AppIcon name="mic" className="text-base" />
                          <span>Nội dung lời nói ghi sổ</span>
                        </div>
                        <p className="text-sm font-medium italic text-foreground">
                          "{tx.transcript}"
                        </p>
                        <p className="text-xs text-muted-foreground">
                          Ngày: {formatDateVi(tx.date)} • Số tiền: {formatVnd(tx.amount_vnd)}
                        </p>
                      </div>
                    ) : brokenImgIds[tx.id] ? (
                      <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-card px-4 py-8 text-center">
                        <AppIcon name="receipt_long" className="text-3xl text-brand-ink" />
                        <p className="text-xs font-bold text-foreground">
                          Không thể tải ảnh chứng từ gốc
                        </p>
                        <p className="text-xs text-muted-foreground">
                          Số tiền đối soát: {formatVnd(tx.amount_vnd)} • {formatDateVi(tx.date)}
                        </p>
                      </div>
                    ) : (
                      <img
                        src={`/api/documents/${tx.document_id}/file`}
                        alt="Chứng từ cần duyệt"
                        loading="lazy"
                        decoding="async"
                        onError={() =>
                          setBrokenImgIds((prev) => ({ ...prev, [tx.id]: true }))
                        }
                        className="mx-auto max-h-72 w-auto rounded-lg object-contain"
                      />
                    )}
                  </div>
                ) : (
                  <div className="rounded-xl bg-muted/55 p-6 text-center text-sm text-muted-foreground">
                    Chứng từ ghi âm / văn bản
                  </div>
                )}
              </div>

              {/* Right: Extracted Fields, Warnings & Action Buttons */}
              <div className="flex min-w-0 flex-col justify-between space-y-4 lg:col-span-7">
                <div className="space-y-3">
                  {/* Warning Bands */}
                  <div className="space-y-1.5">
                    {tx.warnings.map((w, idx) => (
                      <div
                        key={idx}
                        className="flex items-start gap-2 rounded-xl bg-red-50/90 px-3.5 py-2.5 text-xs font-semibold text-crimson-ink dark:bg-red-950/50"
                      >
                        <AppIcon name="warning" className="mt-0.5 shrink-0 text-base" />
                        <span>
                          <strong>{formatWarningCode(w.code)}:</strong> {w.message}
                        </span>
                      </div>
                    ))}
                  </div>

                  {/* Side-by-Side Comparison when CROSS_DUPLICATE is detected */}
                  {isCrossDup && origTx && (
                    <div className="rounded-xl bg-accent/75 p-3.5 text-xs">
                      <div className="inline-flex items-center gap-1.5 font-bold text-brand-ink">
                        <AppIcon name="link" className="text-base" />
                        Đối chiếu với Hóa đơn gốc đã ghi sổ trước đó (Mã #{origTx.id}):
                      </div>
                      <div className="mt-2 grid grid-cols-1 gap-1.5 text-foreground sm:grid-cols-2">
                        <div>
                          • Đối tác: <strong>{origTx.counterparty}</strong>
                        </div>
                        <div className="tabular-nums">
                          • Số tiền: <strong>{formatVnd(origTx.amount_vnd)}</strong>
                        </div>
                        <div>• Ngày hóa đơn: {formatDateVi(origTx.date)}</div>
                        <div className="font-mono">
                          • Chứng từ hiện có: {origTx.linked_document_ids.join(', ')}
                        </div>
                      </div>
                    </div>
                  )}

                  {/* Extracted Fields */}
                  {editingId === tx.id ? (
                    <div className="space-y-3 rounded-xl bg-muted/55 p-4">
                      <div>
                        <label htmlFor={counterpartyInputId} className="block text-xs font-bold text-foreground">
                          Sửa tên đối tác / diễn giải:
                        </label>
                        <Input
                          id={counterpartyInputId}
                          type="text"
                          value={editCounterparty}
                          onChange={(e) => setEditCounterparty(e.target.value)}
                          className="mt-1 bg-card font-semibold"
                        />
                      </div>
                      <div>
                        <label htmlFor={amountInputId} className="block text-xs font-bold text-foreground">
                          Sửa tổng số tiền (VND):
                        </label>
                        <Input
                          id={amountInputId}
                          type="number"
                          min={1}
                          step={1}
                          value={editAmount}
                          onChange={(e) => setEditAmount(e.target.value)}
                          className="mt-1 bg-card font-mono text-base font-bold text-brand-ink"
                        />
                      </div>
                      <LineItemsEditor
                        items={editItems}
                        onChange={setEditItems}
                        onApplyTotal={(sum) => setEditAmount(String(sum))}
                        invoiceAmountVnd={parsedEditAmt}
                      />
                      <div className="flex flex-wrap gap-2">
                        <Button
                          type="button"
                          variant="emerald"
                          size="sm"
                          disabled={busyId === tx.id}
                          onClick={() => saveEditAndConfirm(tx.id)}
                        >
                          Lưu sửa đổi &amp; Ghi vào sổ
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          disabled={busyId === tx.id}
                          onClick={() => setEditingId(null)}
                        >
                          Hủy
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <div className="grid grid-cols-1 gap-3 rounded-xl bg-muted/55 p-4 text-sm sm:grid-cols-2">
                      <div>
                        <span className="text-xs text-muted-foreground">Đối tác / Cửa hàng:</span>
                        <div
                          className={`mt-0.5 font-bold text-foreground ${
                            (tx.confidence?.counterparty ?? 1) < 0.85
                              ? 'inline-block rounded bg-highlight-surface px-1.5 py-0.5 text-foreground'
                              : ''
                          }`}
                        >
                          {tx.counterparty || 'Chưa rõ'}
                        </div>
                      </div>
                      <div>
                        <span className="text-xs text-muted-foreground">Tổng số tiền đọc được:</span>
                        <div>
                          <span className="mt-0.5 inline-block rounded bg-highlight-surface px-2 py-0.5 font-mono text-base font-extrabold text-crimson-ink tabular-nums">
                            {isMissingAmountTx(tx) ? 'Chưa rõ số tiền' : formatVnd(tx.amount_vnd)}
                          </span>
                        </div>
                      </div>
                      <div>
                        <span className="text-xs text-muted-foreground">Ngày chứng từ:</span>
                        <div className="mt-0.5 font-mono font-semibold text-foreground">
                          {formatDateVi(tx.date)}
                        </div>
                      </div>
                      <div>
                        <span className="text-xs text-muted-foreground">Nhóm ngành &amp; Sổ kế toán:</span>
                        <div className="mt-0.5 text-xs font-semibold text-foreground">
                          {vi.taxGroupLabels[tx.tax_group]}
                        </div>
                      </div>
                      {tx.items && tx.items.length > 0 && (
                        <div className="sm:col-span-2">
                          <span className="text-xs text-muted-foreground">Mặt hàng chi tiết:</span>
                          <div className="mt-0.5 text-xs font-medium text-foreground">
                            {tx.items
                              .map((i) => `${i.name} (${i.quantity} ${i.unit || 'Đơn vị'} × ${formatVnd(i.unit_price_vnd)})`)
                              .join(' • ')}
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>

                <Separator />

                {/* Action Buttons */}
                <div className="flex flex-wrap gap-2.5">
                  {isCrossDup && tx.duplicate_of_id && (
                    <Button
                      type="button"
                      size="lg"
                      disabled={busyId === tx.id}
                      onClick={() => handleConfirm(tx, true)}
                      className="h-11 flex-1 font-bold"
                    >
                      <AppIcon name="merge" className="text-xl" />
                      {vi.actions.mergeDuplicate}
                    </Button>
                  )}

                  <Button
                    type="button"
                    variant="emerald"
                    size="lg"
                    disabled={busyId === tx.id}
                    onClick={() => handleConfirm(tx, false)}
                    className="h-11 font-bold"
                  >
                    <AppIcon name="check_circle" className="text-lg" />
                    {isCrossDup ? 'Ghi thành giao dịch riêng' : vi.actions.confirmRecord}
                  </Button>

                  <Button
                    type="button"
                    variant="outline"
                    size="lg"
                    disabled={busyId === tx.id}
                    onClick={() => startEdit(tx)}
                    className="h-11 text-xs font-bold"
                  >
                    <AppIcon name="edit" className="text-base" />
                    {vi.actions.editTransaction}
                  </Button>

                  <Button
                    type="button"
                    variant="destructive"
                    size="lg"
                    disabled={busyId === tx.id}
                    onClick={() => handleReject(tx.id)}
                    className="h-11 text-xs font-bold"
                  >
                    <AppIcon name="delete_forever" className="text-base" />
                    {vi.actions.rejectTransaction}
                  </Button>
                </div>
              </div>
            </div>
          </Card>
          </motion.div>
        );
      })}
    </div>
  );
}

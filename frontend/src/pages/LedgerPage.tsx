import React, { useCallback, useEffect, useState } from 'react';
import { motion } from 'motion/react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { api } from '../api/endpoints';
import { LineItemsEditor } from '../components/LineItemsEditor';
import { OdometerNumber } from '../components/OdometerNumber';
import { Stamp } from '../components/Stamp';
import { vi } from '../i18n/vi';
import type { Item, PaymentMethodType, TaxGroupType, Transaction } from '../types/contract';
import {
  formatDateVi,
  formatVnd,
  getLocalMonthIso,
  getLocalTodayIso,
  parseVndInput,
} from '../utils/money';
import { AppIcon } from '@/components/AppIcon';

const PAGE_SIZE = 50;

interface LedgerPageProps {
  transactions: Transaction[];
  month?: string;
  onMonthChange?: (month: string) => void;
  onRefresh: () => void;
  onSelectReviewItem: () => void;
}

export function LedgerPage({
  transactions,
  month: controlledMonth,
  onMonthChange,
  onRefresh,
  onSelectReviewItem,
}: LedgerPageProps) {
  const [filterType, setFilterType] = useState<'all' | 'revenue' | 'expense'>('all');
  const [internalMonth, setInternalMonth] = useState(() => getLocalMonthIso());
  const activeMonth = controlledMonth ?? internalMonth;
  const [userPickedMonth, setUserPickedMonth] = useState(false);
  const [scopeAllMonths, setScopeAllMonths] = useState(false);
  const [visibleCount, setVisibleCount] = useState(PAGE_SIZE);
  const [searchQuery, setSearchQuery] = useState('');
  const [selectedTx, setSelectedTx] = useState<Transaction | null>(null);
  const [brokenDocIds, setBrokenDocIds] = useState<Record<string, boolean>>({});
  const [showManualModal, setShowManualModal] = useState(false);
  const [manualError, setManualError] = useState<string | null>(null);
  const [txActionError, setTxActionError] = useState<string | null>(null);
  const [confirmDeleteId, setConfirmDeleteId] = useState<string | null>(null);
  const [showItemDetails, setShowItemDetails] = useState(false);

  // Soft-deleted Trash & Restore state
  const [viewTrash, setViewTrash] = useState(false);
  const [trashedItems, setTrashedItems] = useState<Transaction[]>([]);
  const [trashLoading, setTrashLoading] = useState(false);
  const [restoringId, setRestoringId] = useState<string | null>(null);

  // Full Transaction & Line-Items Edit Mode inside Detail Modal
  const [isEditingTx, setIsEditingTx] = useState(false);
  const [editSaving, setEditSaving] = useState(false);
  const [editCounterparty, setEditCounterparty] = useState('');
  const [editDate, setEditDate] = useState('');
  const [editAmount, setEditAmount] = useState('');
  const [editPayment, setEditPayment] = useState<PaymentMethodType>('cash');
  const [editTaxGroup, setEditTaxGroup] = useState<TaxGroupType>('phan_phoi_hang_hoa');
  const [editItems, setEditItems] = useState<Item[]>([]);

  const loadTrash = useCallback(async () => {
    setTrashLoading(true);
    try {
      const res = await api.listTransactions({ status: 'rejected' });
      setTrashedItems(res.items);
    } catch {
      // ignore background trash load error
    } finally {
      setTrashLoading(false);
    }
  }, []);

  useEffect(() => {
    void loadTrash();
  }, [loadTrash]);

  const startEditSelectedTx = (tx: Transaction) => {
    setEditCounterparty(tx.counterparty || '');
    setEditDate(tx.date);
    setEditAmount(String(tx.amount_vnd));
    setEditPayment(tx.payment_method);
    setEditTaxGroup(tx.tax_group);
    setEditItems(tx.items ? tx.items.map((it) => ({ ...it })) : []);
    setTxActionError(null);
    setConfirmDeleteId(null);
    setIsEditingTx(true);
  };

  const handleSaveEditTx = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!selectedTx) return;
    setTxActionError(null);
    const amt = parseVndInput(editAmount);
    if (!Number.isFinite(amt) || amt <= 0) {
      setTxActionError('Số tiền ghi sổ phải là số dương hợp lệ lớn hơn 0.');
      return;
    }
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

    setEditSaving(true);
    try {
      const updated = await api.patchTransaction(selectedTx.id, {
        counterparty: editCounterparty.trim() ? editCounterparty.trim() : null,
        date: editDate || selectedTx.date,
        amount_vnd: amt,
        payment_method: editPayment,
        tax_group: selectedTx.type === 'revenue' ? editTaxGroup : selectedTx.tax_group,
        items: cleanedItems,
      });
      setSelectedTx(updated);
      setIsEditingTx(false);
      setShowItemDetails(cleanedItems.length > 0);
      onRefresh();
    } catch (err) {
      setTxActionError((err as Error).message || 'Không thể lưu thay đổi bút toán.');
    } finally {
      setEditSaving(false);
    }
  };

  const handleRestoreTx = async (txId: string) => {
    setRestoringId(txId);
    setTxActionError(null);
    try {
      await api.restoreTransaction(txId);
      if (selectedTx?.id === txId) {
        setSelectedTx(null);
      }
      onRefresh();
      await loadTrash();
    } catch (err) {
      setTxActionError((err as Error).message || 'Không thể khôi phục bút toán này.');
    } finally {
      setRestoringId(null);
    }
  };

  // Manual entry form state
  const [manualDate, setManualDate] = useState(() => getLocalTodayIso());
  const [manualType, setManualType] = useState<'revenue' | 'expense'>('revenue');
  const [manualTaxGroup, setManualTaxGroup] = useState<TaxGroupType>('phan_phoi_hang_hoa');
  const [manualAmount, setManualAmount] = useState('');
  const [manualCounterparty, setManualCounterparty] = useState('');
  const [manualPayment, setManualPayment] = useState<'cash' | 'transfer'>('cash');

  const sourceList = viewTrash ? trashedItems : transactions;
  const hasAnyInActiveMonth = transactions.some((t) => t.date.startsWith(activeMonth));
  const effectiveAllMonths =
    scopeAllMonths || (!userPickedMonth && !hasAnyInActiveMonth && transactions.length > 0);

  const matchesFilters = (t: Transaction, ignoreMonth = false) => {
    if (!ignoreMonth && !effectiveAllMonths && activeMonth && !t.date.startsWith(activeMonth)) return false;
    if (filterType !== 'all' && t.type !== filterType) return false;
    if (searchQuery.trim()) {
      const q = searchQuery.toLowerCase();
      const cp = (t.counterparty || '').toLowerCase();
      const tr = (t.transcript || '').toLowerCase();
      const itemsStr = t.items.map((i) => i.name.toLowerCase()).join(' ');
      if (!cp.includes(q) && !tr.includes(q) && !itemsStr.includes(q)) return false;
    }
    return true;
  };

  const filtered = sourceList.filter((t) => matchesFilters(t, viewTrash));
  const visibleItems = filtered.slice(0, visibleCount);
  const activeFiltered = transactions.filter((t) => matchesFilters(t, false));
  const periodLabel = effectiveAllMonths
    ? 'tất cả kỳ'
    : activeMonth.includes('-')
      ? `T${activeMonth.split('-')[1]}/${activeMonth.split('-')[0]}`
      : activeMonth;

  const totalRev = activeFiltered
    .filter((t) => t.type === 'revenue' && t.status === 'recorded')
    .reduce((acc, t) => acc + t.amount_vnd, 0);
  const totalExp = activeFiltered
    .filter((t) => t.type === 'expense' && t.status === 'recorded')
    .reduce((acc, t) => acc + t.amount_vnd, 0);

  const handleCreateManual = async (e: React.FormEvent) => {
    e.preventDefault();
    setManualError(null);
    const amt = parseVndInput(manualAmount);
    if (!Number.isFinite(amt) || amt <= 0) {
      setManualError('Vui lòng nhập số tiền dương hợp lệ lớn hơn 0 đ.');
      return;
    }
    if (!manualDate) {
      setManualError('Vui lòng chọn ngày ghi sổ hợp lệ.');
      return;
    }
    try {
      await api.createManualTransaction({
        date: manualDate,
        type: manualType,
        tax_group: manualType === 'revenue' ? manualTaxGroup : 'khong_tinh_thue',
        payment_method: manualPayment,
        amount_vnd: amt,
        counterparty:
          manualCounterparty.trim() ||
          (manualType === 'revenue' ? 'Bán hàng tại quán' : 'Chi mua hàng hóa'),
      });
      setShowManualModal(false);
      setManualAmount('');
      setManualCounterparty('');
      onRefresh();
    } catch (err) {
      setManualError((err as Error).message || 'Không thể ghi sổ bút toán.');
    }
  };

  const handleSoftDeleteTx = async (txId: string) => {
    setTxActionError(null);
    try {
      await api.deleteTransaction(txId);
      setConfirmDeleteId(null);
      setSelectedTx(null);
      setIsEditingTx(false);
      onRefresh();
      await loadTrash();
    } catch (err) {
      setTxActionError((err as Error).message || 'Không thể hủy bút toán này.');
    }
  };

  return (
    <div className="space-y-4">
      {/* Top Summary Ribbon */}
      <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
        <Card className="card-interactive relative gap-1 overflow-hidden p-4">
          <div className="absolute top-0 right-0 left-0 h-[3px] bg-gradient-to-r from-[#0B6E54] to-emerald-400" />
          <div className="text-xs font-semibold text-muted-foreground">Tổng Thu đã ghi sổ ({periodLabel})</div>
          <div className="font-heading text-lg font-extrabold text-[#0B6E54] tabular-nums dark:text-emerald-400">
            <OdometerNumber value={`+${formatVnd(totalRev)}`} />
          </div>
        </Card>
        <Card className="card-interactive relative gap-1 overflow-hidden p-4">
          <div className="absolute top-0 right-0 left-0 h-[3px] bg-gradient-to-r from-[#B91C1C] to-rose-400" />
          <div className="text-xs font-semibold text-muted-foreground">Tổng Chi đã ghi sổ ({periodLabel})</div>
          <div className="font-heading text-lg font-extrabold text-[#B91C1C] tabular-nums dark:text-red-400">
            <OdometerNumber value={`-${formatVnd(totalExp)}`} />
          </div>
        </Card>
        <Card className="card-interactive relative flex flex-row flex-wrap items-center justify-between gap-2.5 overflow-hidden p-4">
          <div className="absolute top-0 right-0 left-0 h-[3px] bg-gradient-to-r from-[#2E2396] to-indigo-400" />
          <div className="min-w-0">
            <div className="whitespace-nowrap text-xs font-semibold text-muted-foreground">
              Chênh lệch Thu - Chi
            </div>
            <div className="font-heading text-lg font-extrabold text-[#2E2396] tabular-nums dark:text-indigo-300">
              <OdometerNumber value={formatVnd(totalRev - totalExp)} />
            </div>
          </div>
          <Button
            type="button"
            size="sm"
            onClick={() => {
              setManualDate(getLocalTodayIso());
              setManualError(null);
              setShowManualModal(true);
            }}
            className="btn-shimmer h-9 shrink-0 text-xs font-bold shadow-xs"
          >
            <AppIcon name="edit_note" className="text-base" />
            {vi.actions.manualEntry}
          </Button>
        </Card>
      </div>

      {/* Filters & Search */}
      <Card className="flex flex-row flex-wrap items-center justify-between gap-2.5 p-3">
        <Tabs
          value={filterType}
          onValueChange={(val) => {
            setFilterType(val as 'all' | 'revenue' | 'expense');
            setVisibleCount(PAGE_SIZE);
          }}
        >
          <TabsList className="h-9 bg-muted p-1">
            <TabsTrigger value="all" className="cursor-pointer px-3 text-xs font-bold">
              Tất cả
            </TabsTrigger>
            <TabsTrigger value="revenue" className="cursor-pointer px-3 text-xs font-bold">
              Khoản Thu (+)
            </TabsTrigger>
            <TabsTrigger value="expense" className="cursor-pointer px-3 text-xs font-bold">
              Khoản Chi (-)
            </TabsTrigger>
          </TabsList>
        </Tabs>

        <div className="relative min-w-[160px] flex-1">
          <Input
            type="text"
            value={searchQuery}
            onChange={(e) => {
              setSearchQuery(e.target.value);
              setVisibleCount(PAGE_SIZE);
            }}
            placeholder="Tìm tên mặt hàng, đại lý, câu ghi âm..."
            className="h-9 text-xs"
          />
        </div>

        <div className="flex items-center gap-1.5">
          {!scopeAllMonths && (
            <Input
              type="month"
              aria-label="Chọn tháng xem sổ"
              value={activeMonth}
              onChange={(e) => {
                const nextM = e.target.value;
                if (nextM) {
                  setUserPickedMonth(true);
                  setInternalMonth(nextM);
                  onMonthChange?.(nextM);
                  setVisibleCount(PAGE_SIZE);
                }
              }}
              className="h-9 w-auto font-mono text-xs font-bold"
            />
          )}
          <Button
            type="button"
            size="sm"
            variant={scopeAllMonths ? 'secondary' : 'outline'}
            onClick={() => {
              setUserPickedMonth(true);
              setScopeAllMonths((prev) => !prev);
              setVisibleCount(PAGE_SIZE);
            }}
            className="h-9 shrink-0 text-xs font-bold"
          >
            <AppIcon name="calendar_month" className="text-sm" />
            {scopeAllMonths ? 'Lọc theo tháng' : 'Tất cả kỳ'}
          </Button>
        </div>

        <Button
          type="button"
          size="sm"
          variant={viewTrash ? 'destructive-solid' : 'outline'}
          onClick={() => {
            const next = !viewTrash;
            setViewTrash(next);
            setVisibleCount(PAGE_SIZE);
            if (next) void loadTrash();
          }}
          className="h-9 shrink-0 text-xs font-bold"
        >
          <AppIcon name={viewTrash ? 'menu_book' : 'delete_forever'} className="text-sm" />
          {viewTrash ? 'Quay lại sổ chính' : `Thùng rác${trashedItems.length > 0 ? ` (${trashedItems.length})` : ''}`}
        </Button>
      </Card>

      {/* Vietnamese Lined Notebook ("Vở Ô Ly") Ledger */}
      <Card className="notebook-paper gap-0 py-0">
        <div
          className={`flex flex-wrap items-center justify-between gap-2 border-b border-border px-4 py-3 ${
            viewTrash
              ? 'bg-red-50/75 dark:bg-red-950/35'
              : 'bg-[#FFF9DB]/55 dark:bg-[#1A2238]'
          }`}
        >
          <div className="flex items-center gap-2">
            <AppIcon
              name={viewTrash ? 'delete_forever' : 'menu_book'}
              className={viewTrash ? 'text-[#B91C1C] dark:text-red-400' : 'text-[#2E2396] dark:text-indigo-400'}
            />
            <h3 className="font-heading font-bold text-foreground">
              {viewTrash
                ? 'Thùng rác — Bút toán đã hủy / xóa mềm'
                : 'Sổ Ghi Chép Thu Chi Hộ Kinh Doanh'}
            </h3>
          </div>
          <Badge variant="outline" className="font-mono text-xs text-muted-foreground">
            {trashLoading && viewTrash ? 'Đang tải...' : `${filtered.length} dòng bút toán`}
          </Badge>
        </div>

        <div className="divide-y divide-border">
          {filtered.length === 0 ? (
            <div className="flex flex-col items-center justify-center gap-2.5 px-6 py-12 text-center">
              <span className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[#2E2396]/10 text-[#2E2396] dark:bg-indigo-500/20 dark:text-indigo-300">
                <AppIcon name={viewTrash ? 'delete_forever' : 'menu_book'} className="text-2xl" />
              </span>
              <p className="text-sm font-bold text-foreground">
                {viewTrash
                  ? 'Thùng rác đang trống'
                  : transactions.length === 0
                    ? 'Sổ kế toán chưa có giao dịch nào'
                    : 'Không tìm thấy giao dịch khớp bộ lọc'}
              </p>
              <p className="max-w-sm text-xs leading-relaxed text-muted-foreground">
                {viewTrash
                  ? 'Các bút toán bị xóa mềm hoặc từ chối sẽ được lưu an toàn tại đây (cùng nhật ký kiểm toán) để bạn khôi phục bất cứ lúc nào.'
                  : transactions.length === 0
                    ? 'Cô/chú hãy chụp ảnh hóa đơn, dán ảnh VietQR, nói một câu hoặc bấm Ghi tay để bắt đầu lên sổ.'
                    : 'Hãy xóa từ khóa tìm kiếm hoặc chuyển sang tab Tất cả để xem lại toàn bộ sổ.'}
              </p>
              {viewTrash ? (
                <Button type="button" variant="outline" size="sm" onClick={() => setViewTrash(false)}>
                  ← Quay lại sổ chính
                </Button>
              ) : transactions.length > 0 ? (
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => {
                    setFilterType('all');
                    setSearchQuery('');
                    setScopeAllMonths(true);
                    setVisibleCount(PAGE_SIZE);
                  }}
                >
                  Xem toàn bộ các kỳ
                </Button>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setManualDate(getLocalTodayIso());
                    setManualError(null);
                    setShowManualModal(true);
                  }}
                >
                  <AppIcon name="edit_note" className="text-base" />
                  Ghi tay giao dịch đầu tiên
                </Button>
              )}
            </div>
          ) : (
            <>
            {visibleItems.map((tx, idx) => {
            const isNeedsReview = tx.status === 'needs_review';
            const isRejected = tx.status === 'rejected';
            const hasMergedDocs = tx.linked_document_ids && tx.linked_document_ids.length >= 2;
            const docCount = tx.linked_document_ids?.length || (tx.document_id ? 1 : 0);
            const isVoiceOrText =
              tx.document_mime?.startsWith('audio/') ||
              tx.document_mime?.startsWith('text/') ||
              Boolean(tx.transcript && !tx.document_mime?.startsWith('image/'));

            const openRow = () => {
              if (isNeedsReview) {
                onSelectReviewItem();
              } else {
                setConfirmDeleteId(null);
                setTxActionError(null);
                setShowItemDetails(false);
                setIsEditingTx(false);
                setSelectedTx(tx);
              }
            };

            return (
              <motion.div
                key={tx.id}
                role="button"
                tabIndex={0}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                transition={{ duration: 0.25, delay: Math.min(idx * 0.035, 0.28), ease: [0.16, 1, 0.3, 1] }}
                onClick={openRow}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    openRow();
                  }
                }}
                className="group relative flex cursor-pointer flex-col gap-2.5 border-l-[3px] border-l-transparent px-4 py-3.5 transition-all hover:border-l-[#2E2396] hover:bg-[#2E2396]/[0.045] focus-visible:border-l-[#2E2396] focus-visible:bg-[#2E2396]/[0.045] sm:flex-row sm:items-start sm:gap-3 dark:hover:border-l-indigo-400 dark:hover:bg-indigo-500/10"
              >
                {/* 1px Hairline Date Margin */}
                <div className="flex items-center gap-2 sm:block sm:w-16 sm:shrink-0 sm:border-r sm:border-border sm:pr-2 sm:text-center">
                  <div className="font-mono text-xs font-bold text-foreground tabular-nums">
                    {formatDateVi(tx.date).slice(0, 5)}
                  </div>
                  <div className="font-mono text-xs text-muted-foreground">
                    {tx.date.slice(0, 4)}
                  </div>
                  <div className="sm:mt-1">
                    <span
                      className={`inline-block rounded px-1.5 py-0.5 text-xs font-bold ${
                        tx.payment_method === 'transfer'
                          ? 'bg-sky-100 text-sky-900 dark:bg-sky-950/70 dark:text-sky-300'
                          : 'bg-secondary text-foreground'
                      }`}
                    >
                      {tx.payment_method === 'transfer' ? 'CK/QR' : 'Tiền mặt'}
                    </span>
                  </div>
                </div>

                {/* Main Entry Content */}
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span
                      className={`font-bold text-foreground ${
                        isNeedsReview ? 'red-wavy-underline text-[#B91C1C] dark:text-red-400' : ''
                      }`}
                    >
                      {tx.counterparty || 'Giao dịch hộ kinh doanh'}
                    </span>

                    {hasMergedDocs && (
                      <Badge variant="secondary" className="text-xs text-[#2E2396] dark:text-indigo-300">
                        <AppIcon name="link" className="text-xs" />
                        {vi.mergedBadge}
                      </Badge>
                    )}

                    {!hasMergedDocs && docCount === 1 && (
                      <Badge variant="outline" className="text-xs text-muted-foreground">
                        <AppIcon name={isVoiceOrText ? 'graphic_eq' : 'image'} className="text-xs" />
                        {isVoiceOrText ? 'Ghi âm / Giọng nói' : 'Có ảnh gốc'}
                      </Badge>
                    )}
                  </div>

                  {tx.transcript && (
                    <p className="mt-1 inline-flex items-center gap-1 text-xs italic text-[#2E2396] dark:text-indigo-300">
                      <AppIcon name="graphic_eq" className="text-sm" />
                      Giọng nói: "{tx.transcript}"
                    </p>
                  )}

                  {tx.items && tx.items.length > 0 && (
                    <p className="mt-0.5 text-xs text-muted-foreground sm:truncate">
                      {tx.items
                        .map((i) => `${i.name} (SL: ${i.quantity} ${i.unit || 'Đơn vị'} × ${formatVnd(i.unit_price_vnd)})`)
                        .join(' • ')}
                    </p>
                  )}

                  <div className="mt-1.5 flex flex-wrap items-center gap-2">
                    <span className="rounded bg-secondary px-2 py-0.5 text-xs font-medium text-muted-foreground">
                      {vi.taxGroupLabels[tx.tax_group] || tx.tax_group}
                    </span>

                    {isNeedsReview && tx.warnings.length > 0 && (
                      <Badge variant="amber" className="font-bold">
                        <AppIcon name="warning" className="text-xs" />
                        {tx.warnings[0].code}: Bấm để xác nhận
                      </Badge>
                    )}
                  </div>
                </div>

                {/* Amount & Stamp */}
                <div className="flex items-center justify-between border-t border-border/60 pt-2.5 sm:block sm:shrink-0 sm:border-0 sm:pt-0 sm:text-right">
                  <div
                    className={`font-mono text-base font-extrabold tabular-nums sm:text-lg ${
                      isRejected
                        ? 'line-through text-muted-foreground'
                        : tx.type === 'revenue'
                          ? 'text-[#0B6E54] dark:text-emerald-400'
                          : 'text-foreground'
                    }`}
                  >
                    {tx.amount_vnd === 1000 &&
                    tx.warnings?.some(
                      (w) => w.code === 'MISSING_FIELD' && w.message.includes('số tiền')
                    ) ? (
                      <span className="text-sm text-[#B91C1C] dark:text-red-300">Chưa rõ số tiền</span>
                    ) : (
                      <>
                        {tx.type === 'revenue' ? '+' : '-'}
                        {formatVnd(tx.amount_vnd)}
                      </>
                    )}
                  </div>
                  <div className="flex flex-wrap items-center justify-end gap-1.5 sm:mt-1.5">
                    {isRejected ? (
                      <>
                        <Badge variant="outline" className="border-red-300 text-xs font-bold text-[#B91C1C] dark:border-red-500/40 dark:text-red-300">
                          Đã hủy
                        </Badge>
                        <Button
                          type="button"
                          size="sm"
                          variant="emerald"
                          disabled={restoringId === tx.id}
                          onClick={(e) => {
                            e.stopPropagation();
                            void handleRestoreTx(tx.id);
                          }}
                          className="h-7 px-2.5 text-xs font-bold"
                        >
                          <AppIcon name="replay" className="text-xs" />
                          {restoringId === tx.id ? 'Đang khôi phục...' : 'Khôi phục'}
                        </Button>
                      </>
                    ) : tx.status === 'recorded' ? (
                      <Stamp animate={false} />
                    ) : (
                      <Badge variant="destructive" className="font-bold">
                        Cần hỏi lại
                      </Badge>
                    )}
                  </div>
                </div>
              </motion.div>
            );
          })}
          {filtered.length > visibleCount && (
            <div className="flex items-center justify-center p-3.5">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setVisibleCount((c) => c + PAGE_SIZE)}
                className="text-xs font-bold"
              >
                Xem thêm {Math.min(PAGE_SIZE, filtered.length - visibleCount)} dòng cũ hơn (còn {filtered.length - visibleCount})
              </Button>
            </div>
          )}
          </>
          )}
        </div>
      </Card>

      {/* Transaction Detail & Evidence Modal */}
      <Dialog
        open={Boolean(selectedTx)}
        onOpenChange={(open) => {
          if (!open) {
            setSelectedTx(null);
            setIsEditingTx(false);
            setConfirmDeleteId(null);
          }
        }}
      >
        <DialogContent className="max-h-[90vh] overflow-y-auto p-5 sm:max-w-2xl">
          {selectedTx && (
            <>
              <DialogHeader className="border-b border-border pb-3">
                <DialogTitle className="text-lg font-bold text-foreground">
                  {selectedTx.counterparty || 'Giao dịch'}
                </DialogTitle>
                <DialogDescription className="font-mono text-xs text-muted-foreground">
                  Chi tiết bút toán #{selectedTx.id} • Ngày {formatDateVi(selectedTx.date)}
                </DialogDescription>
              </DialogHeader>

              {txActionError && (
                <div className="rounded-xl bg-red-50 px-3.5 py-2.5 text-xs font-medium text-[#B91C1C] dark:bg-red-950/50 dark:text-red-300">
                  {txActionError}
                </div>
              )}

              {isEditingTx ? (
                <form onSubmit={handleSaveEditTx} className="space-y-3.5">
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-bold text-foreground">
                        Đối tác / Diễn giải
                      </label>
                      <Input
                        type="text"
                        value={editCounterparty}
                        onChange={(e) => setEditCounterparty(e.target.value)}
                        className="mt-1 font-semibold"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-bold text-foreground">Ngày chứng từ</label>
                      <Input
                        type="date"
                        required
                        value={editDate}
                        onChange={(e) => setEditDate(e.target.value)}
                        className="mt-1 font-mono"
                      />
                    </div>
                  </div>

                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    <div>
                      <label className="block text-xs font-bold text-foreground">
                        Tổng số tiền ghi sổ (VND)
                      </label>
                      <Input
                        type="number"
                        required
                        min={1}
                        value={editAmount}
                        onChange={(e) => setEditAmount(e.target.value)}
                        className="mt-1 font-mono text-base font-bold text-[#2E2396] dark:text-indigo-300"
                      />
                    </div>
                    <div>
                      <label className="block text-xs font-bold text-foreground">
                        Hình thức thanh toán
                      </label>
                      <select
                        value={editPayment}
                        onChange={(e) => setEditPayment(e.target.value as PaymentMethodType)}
                        className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-sm text-foreground"
                      >
                        <option value="cash">Tiền mặt</option>
                        <option value="transfer">Chuyển khoản / VietQR</option>
                        <option value="unknown">Chưa rõ</option>
                      </select>
                    </div>
                  </div>

                  {selectedTx.type === 'revenue' && (
                    <div>
                      <label className="block text-xs font-bold text-foreground">
                        Nhóm ngành tính thuế (TT 152/2025)
                      </label>
                      <select
                        value={editTaxGroup}
                        onChange={(e) => setEditTaxGroup(e.target.value as TaxGroupType)}
                        className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-xs font-semibold text-foreground"
                      >
                        <option value="phan_phoi_hang_hoa">{vi.taxGroupLabels.phan_phoi_hang_hoa}</option>
                        <option value="san_xuat_van_tai_an_uong">{vi.taxGroupLabels.san_xuat_van_tai_an_uong}</option>
                        <option value="dich_vu_xay_dung">{vi.taxGroupLabels.dich_vu_xay_dung}</option>
                        <option value="cho_thue_tai_san">{vi.taxGroupLabels.cho_thue_tai_san}</option>
                        <option value="kinh_doanh_khac">{vi.taxGroupLabels.kinh_doanh_khac}</option>
                      </select>
                    </div>
                  )}

                  <LineItemsEditor
                    items={editItems}
                    onChange={setEditItems}
                    onApplyTotal={(sum) => setEditAmount(String(sum))}
                  />

                  <div className="flex flex-wrap justify-end gap-2 border-t border-border pt-3">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={editSaving}
                      onClick={() => setIsEditingTx(false)}
                    >
                      Hủy sửa
                    </Button>
                    <Button type="submit" variant="emerald" size="sm" disabled={editSaving}>
                      <AppIcon name="fact_check" className="text-sm" />
                      {editSaving ? 'Đang lưu...' : 'Lưu chỉnh sửa & Ghi nhật ký'}
                    </Button>
                  </div>
                </form>
              ) : (
                <div className="grid grid-cols-1 gap-3 rounded-xl bg-muted/55 p-4 text-sm sm:grid-cols-2">
                  <div>
                    <span className="text-xs text-muted-foreground">Số tiền ghi sổ:</span>
                    <div className="font-mono text-lg font-extrabold text-[#2E2396] tabular-nums dark:text-indigo-300">
                      {formatVnd(selectedTx.amount_vnd)}
                    </div>
                  </div>
                  <div>
                    <span className="text-xs text-muted-foreground">Nhóm ngành kinh doanh:</span>
                    <div className="font-semibold text-foreground">
                      {vi.taxGroupLabels[selectedTx.tax_group]}
                    </div>
                  </div>
                </div>
              )}

              {(selectedTx.linked_document_ids?.length > 0 || selectedTx.document_id) && (
                <div className="space-y-2.5">
                  <h4 className="inline-flex items-center gap-1.5 text-xs font-bold text-muted-foreground">
                    <AppIcon name="attach_file" className="text-sm text-[#2E2396] dark:text-indigo-400" />
                    Chứng từ gốc lưu trữ đối chiếu ({selectedTx.linked_document_ids.length || 1}{' '}
                    chứng từ)
                  </h4>
                  <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                    {(selectedTx.linked_document_ids.length > 0
                      ? selectedTx.linked_document_ids
                      : [selectedTx.document_id!]
                    ).map((docId, idx) => (
                      <div key={docId} className="overflow-hidden rounded-xl bg-muted/55 p-2.5">
                        <div className="mb-1.5 font-mono text-xs font-bold text-[#2E2396] dark:text-indigo-300">
                          Chứng từ #{idx + 1} ({docId})
                        </div>
                        {selectedTx.document_mime?.startsWith('audio/') && docId === selectedTx.document_id ? (
                          <div className="space-y-2 rounded-lg border border-border bg-card p-3">
                            <audio
                              controls
                              preload="metadata"
                              src={`/api/documents/${docId}/file`}
                              className="w-full"
                            />
                            {selectedTx.transcript && (
                              <p className="text-xs italic text-muted-foreground">
                                "{selectedTx.transcript}"
                              </p>
                            )}
                          </div>
                        ) : (selectedTx.document_mime?.startsWith('text/') && docId === selectedTx.document_id) ||
                          (brokenDocIds[docId] && docId === selectedTx.document_id && selectedTx.transcript) ? (
                          <div className="space-y-1.5 rounded-lg border border-[#2E2396]/20 bg-card p-4">
                            <div className="flex items-center gap-1.5 text-xs font-bold text-[#2E2396] dark:text-indigo-300">
                              <AppIcon name="mic" className="text-sm" />
                              <span>Nội dung lời nói ghi sổ</span>
                            </div>
                            <p className="text-xs italic text-foreground">"{selectedTx.transcript}"</p>
                          </div>
                        ) : brokenDocIds[docId] ? (
                          <div className="flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed border-border bg-card px-4 py-8 text-center">
                            <AppIcon name="receipt_long" className="text-3xl text-[#2E2396] dark:text-indigo-400" />
                            <p className="text-xs font-bold text-foreground">
                              Không hiển thị được ảnh chứng từ gốc
                            </p>
                            <p className="text-xs text-muted-foreground">
                              Mã chứng từ: {docId} • {formatVnd(selectedTx.amount_vnd)}
                            </p>
                          </div>
                        ) : (
                          <img
                            src={`/api/documents/${docId}/file`}
                            alt={`Chứng từ ${docId}`}
                            onError={() =>
                              setBrokenDocIds((prev) => ({ ...prev, [docId]: true }))
                            }
                            className="mx-auto max-h-72 w-auto rounded-lg object-contain"
                          />
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Invoice Line Items Detail */}
              {selectedTx.items && selectedTx.items.length > 0 && (
                <div className="space-y-2.5 border-t border-border pt-3">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setShowItemDetails((prev) => !prev)}
                    className="w-full justify-center gap-2 border-[#2E2396]/30 text-xs font-bold text-[#2E2396] hover:bg-[#2E2396]/5 dark:border-indigo-400/30 dark:text-indigo-300 dark:hover:bg-indigo-500/10"
                  >
                    <AppIcon name="receipt_long" className="text-sm" />
                    Chi tiết hóa đơn
                    <AppIcon
                      name={showItemDetails ? 'expand_less' : 'expand_more'}
                      className="text-base"
                    />
                  </Button>

                  {showItemDetails && (
                    <motion.div
                      initial={{ opacity: 0, height: 0 }}
                      animate={{ opacity: 1, height: 'auto' }}
                      exit={{ opacity: 0, height: 0 }}
                      transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
                      className="overflow-hidden"
                    >
                      <div className="overflow-x-auto rounded-xl bg-muted/60">
                        <table className="w-full text-left text-xs">
                          <thead>
                            <tr className="border-b border-border/60 text-muted-foreground">
                              <th className="px-3 py-2.5 font-bold">#</th>
                              <th className="px-3 py-2.5 font-bold">Tên mặt hàng</th>
                              <th className="px-3 py-2.5 font-bold">ĐVT</th>
                              <th className="px-3 py-2.5 text-right font-bold">SL</th>
                              <th className="px-3 py-2.5 text-right font-bold">Đơn giá</th>
                              <th className="px-3 py-2.5 text-right font-bold">Thành tiền</th>
                            </tr>
                          </thead>
                          <tbody className="divide-y divide-border/40">
                            {selectedTx.items.map((item, idx) => (
                              <tr
                                key={`${item.name}-${idx}`}
                                className="transition-colors hover:bg-card/70"
                              >
                                <td className="px-3 py-2 font-mono text-muted-foreground">{idx + 1}</td>
                                <td className="px-3 py-2 font-semibold text-foreground">
                                  {item.name}
                                </td>
                                <td className="px-3 py-2 text-muted-foreground">
                                  {item.unit || 'Đơn vị'}
                                </td>
                                <td className="px-3 py-2 text-right font-mono tabular-nums text-foreground">
                                  {item.quantity}
                                </td>
                                <td className="px-3 py-2 text-right font-mono tabular-nums text-foreground">
                                  {formatVnd(item.unit_price_vnd)}
                                </td>
                                <td className="px-3 py-2 text-right font-mono font-bold tabular-nums text-[#2E2396] dark:text-indigo-400">
                                  {formatVnd(item.line_total_vnd)}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                          <tfoot>
                            <tr className="border-t-2 border-[#2E2396]/20 bg-card/60 dark:border-indigo-400/25">
                              <td
                                colSpan={5}
                                className="px-3 py-2.5 text-right text-xs font-bold text-foreground"
                              >
                                Tổng cộng:
                              </td>
                              <td className="px-3 py-2.5 text-right font-mono text-sm font-extrabold tabular-nums text-[#2E2396] dark:text-indigo-400">
                                {formatVnd(
                                  selectedTx.items.reduce((sum, i) => sum + i.line_total_vnd, 0)
                                )}
                              </td>
                            </tr>
                          </tfoot>
                        </table>
                      </div>
                    </motion.div>
                  )}
                </div>
              )}

              <div className="space-y-2 border-t border-border pt-3">
                <div className="flex items-center gap-1.5 text-xs font-bold text-foreground">
                  <AppIcon name="fact_check" className="text-sm text-[#2E2396] dark:text-indigo-400" />
                  <span>Nhật ký kiểm toán (Audit Trail)</span>
                </div>
                {selectedTx.audit_log && selectedTx.audit_log.length > 0 ? (
                  <div className="space-y-1.5">
                    {selectedTx.audit_log.map((entry, idx) => (
                      <div
                        key={`${entry.timestamp}-${idx}`}
                        className="flex flex-wrap items-center justify-between gap-2 rounded-lg bg-muted/55 px-3 py-2 text-xs"
                      >
                        <div className="min-w-0 flex-1">
                          <span className="font-semibold text-foreground">{entry.summary}</span>
                          <span className="ml-2 text-muted-foreground">• {entry.actor}</span>
                        </div>
                        <span className="font-mono text-[11px] text-muted-foreground tabular-nums">
                          {entry.action} · {entry.timestamp.slice(0, 16).replace('T', ' ')}
                        </span>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted-foreground">Chưa có thay đổi nào sau khi ghi sổ.</p>
                )}
              </div>

              <DialogFooter className="border-t border-border pt-3">
                {selectedTx.status === 'rejected' ? (
                  <Button
                    type="button"
                    variant="emerald"
                    size="sm"
                    disabled={restoringId === selectedTx.id}
                    onClick={() => void handleRestoreTx(selectedTx.id)}
                    className="text-xs font-bold"
                  >
                    <AppIcon name="replay" className="text-sm" />
                    {restoringId === selectedTx.id ? 'Đang khôi phục...' : 'Khôi phục vào sổ chính'}
                  </Button>
                ) : (
                  <>
                    {!isEditingTx && (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => startEditSelectedTx(selectedTx)}
                        className="text-xs font-bold text-[#2E2396] dark:text-indigo-300"
                      >
                        <AppIcon name="edit" className="text-sm" />
                        Chỉnh sửa bút toán &amp; mặt hàng
                      </Button>
                    )}
                    {confirmDeleteId === selectedTx.id ? (
                      <div className="flex flex-wrap items-center gap-2">
                        <span className="text-xs font-bold text-[#B91C1C] dark:text-red-300">
                          Xác nhận bỏ bút toán này?
                        </span>
                        <Button
                          type="button"
                          variant="destructive-solid"
                          size="sm"
                          onClick={() => handleSoftDeleteTx(selectedTx.id)}
                          className="text-xs font-bold"
                        >
                          Đồng ý xóa mềm
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setConfirmDeleteId(null)}
                          className="text-xs font-bold"
                        >
                          Hủy
                        </Button>
                      </div>
                    ) : (
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => setConfirmDeleteId(selectedTx.id)}
                        className="border-red-200 text-xs font-bold text-[#B91C1C] hover:bg-red-50 dark:border-red-500/35 dark:text-red-300 dark:hover:bg-red-950/60"
                      >
                        <AppIcon name="delete_forever" className="text-sm" />
                        Xóa mềm (giữ vết kiểm toán)
                      </Button>
                    )}
                  </>
                )}
                <Button
                  type="button"
                  size="sm"
                  onClick={() => {
                    setTxActionError(null);
                    setIsEditingTx(false);
                    setSelectedTx(null);
                  }}
                >
                  Đóng
                </Button>
              </DialogFooter>
            </>
          )}
        </DialogContent>
      </Dialog>

      {/* Manual Entry Modal */}
      <Dialog open={showManualModal} onOpenChange={setShowManualModal}>
        <DialogContent className="p-0 sm:max-w-md">
          <DialogHeader className="border-b border-border bg-muted/60 px-5 py-4">
            <DialogTitle className="text-lg font-bold text-foreground">
              Ghi tay giao dịch vào sổ
            </DialogTitle>
            <DialogDescription className="text-xs text-muted-foreground">
              Bổ sung giao dịch tiền mặt hoặc chuyển khoản phát sinh trực tiếp.
            </DialogDescription>
          </DialogHeader>

          <form onSubmit={handleCreateManual} className="space-y-4 p-5">
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="block text-xs font-bold text-foreground">Loại giao dịch</label>
                <select
                  value={manualType}
                  onChange={(e) => setManualType(e.target.value as 'revenue' | 'expense')}
                  className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-sm font-semibold text-foreground"
                >
                  <option value="revenue">Thu vào (Doanh thu)</option>
                  <option value="expense">Chi ra (Chi phí)</option>
                </select>
              </div>
              <div>
                <label className="block text-xs font-bold text-foreground">Ngày ghi sổ</label>
                <Input
                  type="date"
                  required
                  value={manualDate}
                  onChange={(e) => setManualDate(e.target.value)}
                  className="mt-1 font-mono"
                />
              </div>
            </div>

            <div>
              <label className="block text-xs font-bold text-foreground">Số tiền (VND)</label>
              <Input
                type="number"
                required
                min={1}
                step={1}
                placeholder="Nhập số tiền (VNĐ)"
                value={manualAmount}
                onChange={(e) => setManualAmount(e.target.value)}
                className="mt-1 font-mono text-base font-bold text-[#2E2396] dark:text-indigo-300"
              />
            </div>

            <div>
              <label className="block text-xs font-bold text-foreground">
                Đối tác / Nội dung diễn giải
              </label>
              <Input
                type="text"
                value={manualCounterparty}
                onChange={(e) => setManualCounterparty(e.target.value)}
                placeholder="Nhập tên khách hàng, nhà cung cấp hoặc nội dung..."
                className="mt-1"
              />
            </div>

              <div>
                <label className="block text-xs font-bold text-foreground">
                  Hình thức thanh toán
                </label>
                <select
                  value={manualPayment}
                  onChange={(e) => setManualPayment(e.target.value as 'cash' | 'transfer')}
                  className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-sm text-foreground"
                >
                  <option value="cash">Tiền mặt</option>
                  <option value="transfer">Chuyển khoản / VietQR</option>
                </select>
              </div>

              {manualType === 'revenue' && (
                <div>
                  <label className="block text-xs font-bold text-foreground">
                    Nhóm ngành tính thuế (TT 152/2025)
                  </label>
                  <select
                    value={manualTaxGroup}
                    onChange={(e) => setManualTaxGroup(e.target.value as TaxGroupType)}
                    className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-xs font-semibold text-foreground"
                  >
                    <option value="phan_phoi_hang_hoa">{vi.taxGroupLabels.phan_phoi_hang_hoa}</option>
                    <option value="san_xuat_van_tai_an_uong">{vi.taxGroupLabels.san_xuat_van_tai_an_uong}</option>
                    <option value="dich_vu_xay_dung">{vi.taxGroupLabels.dich_vu_xay_dung}</option>
                    <option value="cho_thue_tai_san">{vi.taxGroupLabels.cho_thue_tai_san}</option>
                    <option value="kinh_doanh_khac">{vi.taxGroupLabels.kinh_doanh_khac}</option>
                  </select>
                </div>
              )}

            {manualError && (
              <div className="rounded-xl bg-red-50 px-3.5 py-2.5 text-xs font-medium text-[#B91C1C] dark:bg-red-950/50 dark:text-red-300">
                {manualError}
              </div>
            )}

            <DialogFooter className="mt-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => setShowManualModal(false)}
              >
                Hủy
              </Button>
              <Button type="submit" size="sm">
                Lưu &amp; Đóng dấu ghi sổ
              </Button>
            </DialogFooter>
          </form>
        </DialogContent>
      </Dialog>
    </div>
  );
}

import React, { useEffect, useRef, useState } from 'react';
import QRCode from 'qrcode';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Separator } from '@/components/ui/separator';
import { AppIcon } from '@/components/AppIcon';
import { api, downloadAuthorizedFile } from '../api/endpoints';
import type {
  QuotaSummary,
  SettingsStatus,
  TelegramLinkCodeResponse,
  TelegramStatus,
} from '../types/contract';

interface HouseholdProfileModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  household: SettingsStatus['household'] | undefined;
  quota?: QuotaSummary | null;
  onSaved: () => void;
}

const MAX_BACKUP_BYTES = 5 * 1024 * 1024;

function isSafeTelegramUrl(url: string | undefined | null): boolean {
  return Boolean(url && /^https:\/\/(t\.me|telegram\.me)\//i.test(url.trim()));
}

export function HouseholdProfileModal({
  open,
  onOpenChange,
  household,
  quota,
  onSaved,
}: HouseholdProfileModalProps) {
  const [name, setName] = useState('');
  const [owner, setOwner] = useState('');
  const [taxCode, setTaxCode] = useState('');
  const [address, setAddress] = useState('');
  const [phone, setPhone] = useState('');
  const [businessSector, setBusinessSector] = useState('');
  const [revenueTier, setRevenueTier] = useState<'under_500m' | '500m_to_3b' | 'over_3b'>(
    '500m_to_3b',
  );
  const [taxMethod, setTaxMethod] = useState<'percentage_revenue' | 'net_income'>(
    'percentage_revenue',
  );

  const [currentPassword, setCurrentPassword] = useState('');
  const [newPassword, setNewPassword] = useState('');

  const [busy, setBusy] = useState(false);
  const [statusMsg, setStatusMsg] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [tgStatus, setTgStatus] = useState<TelegramStatus | null>(null);
  const [tgLinkCode, setTgLinkCode] = useState<TelegramLinkCodeResponse | null>(null);
  const [tgQrUrl, setTgQrUrl] = useState<string>('');
  const [tgBusy, setTgBusy] = useState(false);
  const [tgCopied, setTgCopied] = useState(false);
  const [backupBusy, setBackupBusy] = useState(false);
  const [pendingRestore, setPendingRestore] = useState<{
    filename: string;
    household: Record<string, unknown> | null;
    transactions: Array<Record<string, unknown>>;
    locked_periods: Record<string, unknown>;
  } | null>(null);
  const restoreInputRef = useRef<HTMLInputElement | null>(null);
  const wasOpenRef = useRef(false);

  const handleDownloadBackup = async () => {
    setBackupBusy(true);
    setErrorMsg(null);
    setStatusMsg(null);
    try {
      await downloadAuthorizedFile(api.getHouseholdBackupUrl(), 'keiki_backup.json');
      setStatusMsg('Đã tải bản sao lưu dữ liệu JSON an toàn.');
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể tải bản sao lưu JSON.');
    } finally {
      setBackupBusy(false);
    }
  };

  const handleRestoreJsonFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    e.target.value = '';
    if (!file) return;
    setErrorMsg(null);
    setStatusMsg(null);
    if (file.size > MAX_BACKUP_BYTES) {
      setErrorMsg('File sao lưu vượt quá giới hạn 5 MB. Vui lòng kiểm tra lại tệp JSON.');
      return;
    }
    try {
      const rawText = await file.text();
      const parsed = JSON.parse(rawText) as {
        household?: Record<string, unknown> | null;
        transactions?: Array<Record<string, unknown>>;
        locked_periods?: Record<string, unknown>;
      };
      if (!parsed || !Array.isArray(parsed.transactions)) {
        throw new Error('File JSON không đúng cấu trúc bản sao lưu Keiki (thiếu danh sách transactions).');
      }
      setPendingRestore({
        filename: file.name,
        household: parsed.household ?? null,
        transactions: parsed.transactions,
        locked_periods: parsed.locked_periods ?? {},
      });
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể đọc tệp sao lưu JSON.');
    }
  };

  const handleConfirmRestore = async () => {
    if (!pendingRestore) return;
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const res = await api.restoreHouseholdBackup({
        household: pendingRestore.household,
        transactions: pendingRestore.transactions,
        locked_periods: pendingRestore.locked_periods,
      });
      setPendingRestore(null);
      setStatusMsg(res.message);
      onSaved();
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể khôi phục bản sao lưu JSON.');
    } finally {
      setBusy(false);
    }
  };

  useEffect(() => {
    const justOpened = open && !wasOpenRef.current;
    wasOpenRef.current = open;
    if (justOpened && household) {
      setName(household.name || '');
      setOwner(household.owner || '');
      setTaxCode(household.tax_code || '');
      setAddress(household.address || '');
      setPhone(household.phone || '');
      setBusinessSector(household.business_sector || 'Thương mại, dịch vụ & ăn uống');
      setRevenueTier(
        (household.revenue_tier as 'under_500m' | '500m_to_3b' | 'over_3b') || '500m_to_3b',
      );
      setTaxMethod(
        (household.tax_method as 'percentage_revenue' | 'net_income') || 'percentage_revenue',
      );
      setStatusMsg(null);
      setErrorMsg(null);
      setPendingRestore(null);
      setTgLinkCode(null);
      setTgQrUrl('');
      api
        .getTelegramStatus()
        .then(setTgStatus)
        .catch(() => setTgStatus(null));
    }
  }, [open, household]);

  useEffect(() => {
    if (!open) return;
    const onRealtimeSync = (e: Event) => {
      const detail = (e as CustomEvent<{ type?: string }>).detail;
      if (detail?.type === 'telegram_link_changed') {
        api
          .getTelegramStatus()
          .then((st) => {
            setTgStatus(st);
            if (st.linked) setTgLinkCode(null);
          })
          .catch(() => {});
      }
    };
    window.addEventListener('keiki:realtime-sync', onRealtimeSync);
    return () => window.removeEventListener('keiki:realtime-sync', onRealtimeSync);
  }, [open]);

  useEffect(() => {
    let active = true;
    if (!tgLinkCode?.deep_link) {
      setTgQrUrl('');
      return;
    }
    QRCode.toDataURL(tgLinkCode.deep_link, {
      width: 200,
      margin: 1,
      errorCorrectionLevel: 'M',
      color: { dark: '#111625', light: '#FFFFFF' },
    })
      .then((url) => {
        if (active) setTgQrUrl(url);
      })
      .catch(() => {
        if (active) setTgQrUrl('');
      });
    return () => {
      active = false;
    };
  }, [tgLinkCode?.deep_link]);

  const handleCreateTelegramCode = async () => {
    setTgBusy(true);
    setErrorMsg(null);
    try {
      const res = await api.createTelegramLinkCode();
      setTgLinkCode(res);
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể tạo mã kết nối Telegram.');
    } finally {
      setTgBusy(false);
    }
  };

  const handleRefreshTelegramStatus = async () => {
    setTgBusy(true);
    try {
      const st = await api.getTelegramStatus();
      setTgStatus(st);
      if (st.linked) {
        setTgLinkCode(null);
        setStatusMsg('Đã kết nối Telegram Bot thành công!');
      }
    } catch {
      // ignore
    } finally {
      setTgBusy(false);
    }
  };

  const handleToggleTelegramSummary = async () => {
    if (!tgStatus) return;
    setTgBusy(true);
    try {
      const res = await api.toggleTelegramDailySummary(!tgStatus.daily_summary_enabled);
      setTgStatus({ ...tgStatus, daily_summary_enabled: res.daily_summary_enabled });
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể cập nhật cài đặt thông báo Telegram.');
    } finally {
      setTgBusy(false);
    }
  };

  const handleUnlinkTelegram = async () => {
    setTgBusy(true);
    setErrorMsg(null);
    try {
      await api.unlinkTelegram();
      const st = await api.getTelegramStatus();
      setTgStatus(st);
      setTgLinkCode(null);
      setStatusMsg('Đã ngắt liên kết Telegram Bot khỏi hộ kinh doanh.');
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể ngắt liên kết Telegram.');
    } finally {
      setTgBusy(false);
    }
  };

  const handleCopyTgCommand = async (cmd: string) => {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(cmd);
      } else {
        const ta = document.createElement('textarea');
        ta.value = cmd;
        ta.style.position = 'fixed';
        ta.style.opacity = '0';
        document.body.appendChild(ta);
        ta.select();
        document.execCommand('copy');
        document.body.removeChild(ta);
      }
      setTgCopied(true);
      setTimeout(() => setTgCopied(false), 2200);
    } catch {
      // ignore clipboard errors
    }
  };

  const handleSaveProfile = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setStatusMsg(null);
    setErrorMsg(null);
    try {
      await api.updateHouseholdProfile({
        name: name.trim(),
        owner: owner.trim(),
        tax_code: taxCode.trim(),
        address: address.trim(),
        phone: phone.trim(),
        business_sector: businessSector.trim() || 'Thương mại & Dịch vụ tổng hợp',
        revenue_tier: revenueTier,
        tax_method: taxMethod,
      });
      setStatusMsg('Đã lưu hồ sơ hộ kinh doanh — tiêu đề sổ kế toán sẽ tự động cập nhật.');
      onSaved();
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể lưu hồ sơ cửa hàng.');
    } finally {
      setBusy(false);
    }
  };

  const handleChangePassword = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!currentPassword || !newPassword) return;
    setBusy(true);
    setStatusMsg(null);
    setErrorMsg(null);
    try {
      const res = await api.changePassword(currentPassword, newPassword);
      setCurrentPassword('');
      setNewPassword('');
      setStatusMsg(res.message || 'Đã đổi mật khẩu thành công.');
    } catch (err) {
      setErrorMsg((err as Error).message || 'Không thể đổi mật khẩu.');
    } finally {
      setBusy(false);
    }
  };

  const isPasswordAccount = household?.auth_method === 'password';

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto p-5 sm:max-w-xl">
        <DialogHeader className="border-b border-border pb-3">
          <DialogTitle className="flex items-center gap-2 text-lg font-bold text-foreground">
            <AppIcon name="tune" className="text-xl text-[#2E2396] dark:text-indigo-400" />
            Hồ sơ Hộ kinh doanh &amp; Chủ quyền Dữ liệu
          </DialogTitle>
          <DialogDescription className="text-xs text-muted-foreground">
            Thông tin này được in tự động lên tiêu đề các mẫu sổ kế toán khi xuất tệp Excel.
          </DialogDescription>
        </DialogHeader>

        <form onSubmit={handleSaveProfile} className="space-y-3 text-sm">
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-bold text-foreground">Tên cửa hàng / HKD</label>
              <Input
                type="text"
                required
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="mt-1"
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-foreground">Chủ hộ kinh doanh</label>
              <Input
                type="text"
                required
                value={owner}
                onChange={(e) => setOwner(e.target.value)}
                className="mt-1"
              />
            </div>
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-bold text-foreground">Mã số thuế (MST)</label>
              <Input
                type="text"
                value={taxCode}
                onChange={(e) => setTaxCode(e.target.value)}
                placeholder="0401999888"
                className="mt-1 font-mono"
              />
            </div>
            <div>
              <label className="block text-xs font-bold text-foreground">Số điện thoại</label>
              <Input
                type="text"
                value={phone}
                onChange={(e) => setPhone(e.target.value)}
                className="mt-1 font-mono"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold text-foreground">Địa chỉ kinh doanh</label>
            <Input
              type="text"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="mt-1"
            />
          </div>

          <div>
            <label className="block text-xs font-bold text-foreground">Ngành nghề chính</label>
            <Input
              type="text"
              value={businessSector}
              onChange={(e) => setBusinessSector(e.target.value)}
              className="mt-1"
            />
          </div>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
            <div>
              <label className="block text-xs font-bold text-foreground">Nhóm doanh thu năm</label>
              <select
                value={revenueTier}
                onChange={(e) =>
                  setRevenueTier(e.target.value as 'under_500m' | '500m_to_3b' | 'over_3b')
                }
                className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-xs font-semibold text-foreground"
              >
                <option value="under_500m">Dưới 500 triệu/năm (Miễn thuế)</option>
                <option value="500m_to_3b">Từ 500 triệu – 3 tỷ/năm</option>
                <option value="over_3b">Trên 3 tỷ/năm (Khấu trừ / Thu nhập ròng)</option>
              </select>
            </div>
            <div>
              <label className="block text-xs font-bold text-foreground">Phương pháp tính thuế</label>
              <select
                value={taxMethod}
                onChange={(e) =>
                  setTaxMethod(e.target.value as 'percentage_revenue' | 'net_income')
                }
                className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-xs font-semibold text-foreground"
              >
                <option value="percentage_revenue">Tỷ lệ % trên doanh thu (S2a-HKD)</option>
                <option value="net_income">Doanh thu trừ chi phí (S2b/S2c-HKD)</option>
              </select>
            </div>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
            <div className="flex flex-wrap items-center gap-2">
              <button
                type="button"
                disabled={backupBusy || busy}
                onClick={() => void handleDownloadBackup()}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-border bg-muted/60 px-3 py-2 text-xs font-bold text-[#2E2396] hover:bg-accent disabled:opacity-50 dark:text-indigo-300"
              >
                <AppIcon name={backupBusy ? 'pending' : 'download'} className="text-sm" />
                {backupBusy ? 'Đang tải...' : 'Tải sao lưu JSON'}
              </button>

              <input
                ref={restoreInputRef}
                type="file"
                accept="application/json,.json"
                onChange={handleRestoreJsonFile}
                className="hidden"
              />
              <button
                type="button"
                disabled={busy}
                onClick={() => restoreInputRef.current?.click()}
                className="inline-flex cursor-pointer items-center gap-1.5 rounded-xl border border-border bg-muted/60 px-3 py-2 text-xs font-bold text-[#0B6E54] hover:bg-accent disabled:opacity-50 dark:text-emerald-400"
              >
                <AppIcon name="upload_file" className="text-sm" />
                Khôi phục từ file JSON
              </button>
            </div>

            <Button type="submit" size="sm" disabled={busy}>
              <AppIcon name="fact_check" className="text-sm" />
              Lưu hồ sơ HKD
            </Button>
          </div>

          {pendingRestore && (
            <div className="space-y-2 rounded-xl border border-amber-300/70 bg-amber-50/90 p-3 text-xs text-[#92400E] dark:border-amber-500/40 dark:bg-amber-950/50 dark:text-amber-200">
              <p className="font-bold">
                Xác nhận khôi phục tệp <span className="font-mono">{pendingRestore.filename}</span>?
              </p>
              <p className="leading-relaxed">
                Tệp chứa <strong>{pendingRestore.transactions.length}</strong> bút toán và{' '}
                <strong>{Object.keys(pendingRestore.locked_periods).length}</strong> kỳ khóa sổ. Các bút toán khớp mã trong hộ sẽ được cập nhật lại.
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  type="button"
                  size="sm"
                  variant="emerald"
                  disabled={busy}
                  onClick={() => void handleConfirmRestore()}
                  className="h-8 text-xs font-bold"
                >
                  Đồng ý khôi phục
                </Button>
                <Button
                  type="button"
                  size="sm"
                  variant="outline"
                  disabled={busy}
                  onClick={() => setPendingRestore(null)}
                  className="h-8 text-xs font-bold"
                >
                  Hủy
                </Button>
              </div>
            </div>
          )}
        </form>

        {quota && (
          <>
            <Separator />
            <div className="space-y-2.5 rounded-xl border border-border bg-muted/45 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
                  <AppIcon name="auto_awesome" className="text-sm text-[#2E2396] dark:text-indigo-400" />
                  Hạn mức AI tháng {quota.month}
                </span>
                <span className="rounded-full bg-[#2E2396]/10 px-2.5 py-0.5 text-[11px] font-bold text-[#2E2396] uppercase dark:bg-indigo-500/20 dark:text-indigo-300">
                  Gói {quota.plan === 'pro' ? 'Pro' : 'Miễn phí'}
                </span>
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between text-muted-foreground">
                  <span>Đọc chứng từ / Giọng nói bằng AI</span>
                  <span className="font-mono font-bold text-foreground">
                    {quota.ai_scans_used} / {quota.ai_scans_limit} lượt
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-border/80">
                  <div
                    className={`h-full rounded-full transition-all ${
                      quota.ai_scans_remaining === 0
                        ? 'bg-[#B91C1C]'
                        : quota.ai_scans_remaining <= 5
                          ? 'bg-[#B45309]'
                          : 'bg-[#2E2396] dark:bg-indigo-400'
                    }`}
                    style={{
                      width: `${Math.min(100, Math.round((quota.ai_scans_used / Math.max(1, quota.ai_scans_limit)) * 100))}%`,
                    }}
                  />
                </div>
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between text-muted-foreground">
                  <span>Hỏi Trợ lý Kế toán AI</span>
                  <span className="font-mono font-bold text-foreground">
                    {quota.ai_chats_used} / {quota.ai_chats_limit} lượt
                  </span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded-full bg-border/80">
                  <div
                    className={`h-full rounded-full transition-all ${
                      quota.ai_chats_remaining === 0
                        ? 'bg-[#B91C1C]'
                        : 'bg-[#0B6E54] dark:bg-emerald-400'
                    }`}
                    style={{
                      width: `${Math.min(100, Math.round((quota.ai_chats_used / Math.max(1, quota.ai_chats_limit)) * 100))}%`,
                    }}
                  />
                </div>
              </div>

              <p className="text-[11px] leading-relaxed text-muted-foreground">
                Ghi sổ thủ công, xuất Excel chuẩn TT 152 và sao lưu JSON luôn{' '}
                <strong className="text-foreground">không giới hạn</strong>. Hạn mức AI tự động làm mới mỗi đầu tháng.
              </p>
            </div>
          </>
        )}

        <Separator />
        <div className="space-y-3 rounded-xl border border-[#0088cc]/25 bg-muted/45 p-3.5 text-xs">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
              <AppIcon name="send" className="text-sm text-[#0088cc]" />
              Kết nối Telegram Bot (@{tgStatus?.bot_username || 'keiki_assistant_bot'})
            </span>
            <span
              className={`rounded-full px-2.5 py-0.5 text-[11px] font-bold ${
                tgStatus?.linked
                  ? 'bg-emerald-500/15 text-[#0B6E54] dark:text-emerald-300'
                  : 'bg-slate-500/15 text-muted-foreground'
              }`}
            >
              {tgStatus?.linked ? 'Đã kết nối' : 'Chưa kết nối'}
            </span>
          </div>

          {tgStatus && !tgStatus.configured ? (
            <p className="text-muted-foreground">
              Tính năng kết nối Telegram Bot hiện chưa được bật trên máy chủ này.
            </p>
          ) : tgStatus?.linked ? (
            <div className="space-y-2.5">
              <p className="leading-relaxed text-muted-foreground">
                Đang đồng bộ trực tiếp với Telegram{' '}
                <strong className="text-foreground">
                  {tgStatus.telegram_first_name || 'Chủ hộ'}
                  {tgStatus.telegram_username ? ` (@${tgStatus.telegram_username})` : ''}
                </strong>
                . Gửi ảnh hóa đơn, VietQR hoặc ghi âm vào bot để ghi sổ ngay!
              </p>
              <div className="flex flex-wrap items-center gap-2">
                {isSafeTelegramUrl(tgStatus.bot_url) && (
                  <a
                    href={tgStatus.bot_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#0088cc] px-3 text-xs font-bold text-white hover:bg-[#0077b5]"
                  >
                    <AppIcon name="open_in_new" className="text-sm" />
                    Mở Telegram Bot
                  </a>
                )}
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={tgBusy}
                  onClick={handleToggleTelegramSummary}
                  className="h-8 text-xs"
                >
                  <AppIcon name="notification_important" className="text-sm" />
                  Tổng kết {tgStatus.daily_summary_hour}:00:{' '}
                  {tgStatus.daily_summary_enabled ? 'BẬT' : 'TẮT'}
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={tgBusy}
                  onClick={handleUnlinkTelegram}
                  className="h-8 border-red-200 text-xs text-[#B91C1C] hover:bg-red-50 dark:border-red-900 dark:text-red-300"
                >
                  Ngắt kết nối
                </Button>
              </div>
            </div>
          ) : (
            <div className="space-y-2.5">
              <p className="leading-relaxed text-muted-foreground">
                Gửi ảnh hóa đơn, VietQR, tin nhắn thoại và nhận báo cáo Excel TT 152 ngay trên Telegram — đồng bộ trực tiếp vào sổ của bạn.
              </p>

              {tgLinkCode ? (
                <div className="flex flex-col gap-3 rounded-xl border border-border bg-card p-3 sm:flex-row sm:items-center">
                  {tgQrUrl && (
                    <img
                      src={tgQrUrl}
                      alt="QR kết nối Telegram Bot Keiki"
                      className="mx-auto h-28 w-28 shrink-0 rounded-lg border border-border bg-white p-1"
                    />
                  )}
                  <div className="min-w-0 flex-1 space-y-2">
                    <div className="text-[11px] text-muted-foreground">
                      Mã kết nối đã tạo (hiệu lực 10 phút) — copy lệnh gửi cho bot hoặc bấm mở Telegram:
                    </div>
                    <div className="flex items-center gap-1.5">
                      <code className="flex-1 rounded-lg bg-muted px-2.5 py-1.5 font-mono text-xs font-bold text-[#2E2396] dark:text-indigo-300">
                        {tgLinkCode.command}
                      </code>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => handleCopyTgCommand(tgLinkCode.command)}
                        className="h-8 shrink-0 px-2.5 text-xs font-bold"
                      >
                        <AppIcon name={tgCopied ? 'check' : 'content_copy'} className="text-sm" />
                        {tgCopied ? 'Đã copy!' : 'Copy mã'}
                      </Button>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      {isSafeTelegramUrl(tgLinkCode.deep_link) && (
                        <a
                          href={tgLinkCode.deep_link}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex h-8 items-center gap-1.5 rounded-lg bg-[#0088cc] px-3 text-xs font-bold text-white shadow-xs hover:bg-[#0077b5]"
                        >
                          <AppIcon name="open_in_new" className="text-sm" />
                          Mở Telegram &amp; Liên kết ngay
                        </a>
                      )}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={tgBusy}
                        onClick={handleCreateTelegramCode}
                        className="h-8 text-xs"
                      >
                        Tạo mã mới
                      </Button>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        disabled={tgBusy}
                        onClick={handleRefreshTelegramStatus}
                        className="h-8 text-xs"
                      >
                        <AppIcon name="replay" className="text-sm" />
                        Kiểm tra
                      </Button>
                    </div>
                  </div>
                </div>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  disabled={tgBusy}
                  onClick={handleCreateTelegramCode}
                  className="h-9 bg-[#0088cc] text-xs font-bold text-white hover:bg-[#0077b5]"
                >
                  <AppIcon name="send" className="text-sm" />
                  {tgBusy ? 'Đang tạo mã...' : 'Tạo mã kết nối Telegram'}
                </Button>
              )}
            </div>
          )}
        </div>

        {isPasswordAccount && (
          <>
            <Separator />
            <form onSubmit={handleChangePassword} className="space-y-2.5 text-sm">
              <div className="flex items-center gap-1.5 text-xs font-bold text-foreground">
                <AppIcon name="key" className="text-sm text-[#0B6E54] dark:text-emerald-400" />
                <span>Đổi mật khẩu tài khoản SĐT</span>
              </div>
              <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                <Input
                  type="password"
                  value={currentPassword}
                  onChange={(e) => setCurrentPassword(e.target.value)}
                  placeholder="Mật khẩu hiện tại"
                  required
                />
                <Input
                  type="password"
                  value={newPassword}
                  onChange={(e) => setNewPassword(e.target.value)}
                  placeholder="Mật khẩu mới (tối thiểu 8 ký tự)"
                  required
                  minLength={8}
                />
              </div>
              <div className="flex justify-end">
                <Button type="submit" variant="outline" size="sm" disabled={busy}>
                  Cập nhật mật khẩu
                </Button>
              </div>
            </form>
          </>
        )}

        {statusMsg && (
          <div className="rounded-xl bg-emerald-50 px-3.5 py-2 text-xs font-semibold text-[#0B6E54] dark:bg-emerald-950/50 dark:text-emerald-300">
            {statusMsg}
          </div>
        )}
        {errorMsg && (
          <div className="rounded-xl bg-red-50 px-3.5 py-2 text-xs font-semibold text-[#B91C1C] dark:bg-red-950/50 dark:text-red-300">
            {errorMsg}
          </div>
        )}

        <DialogFooter className="border-t border-border pt-2">
          <Button type="button" variant="outline" size="sm" onClick={() => onOpenChange(false)}>
            Đóng
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

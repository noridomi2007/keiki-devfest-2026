import React, { useEffect, useId, useRef, useState } from 'react';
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
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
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

interface PendingRestorePayload {
  fileName: string;
  txCount: number;
  lockCount: number;
  payload: {
    household: Record<string, unknown> | null;
    transactions: Array<Record<string, unknown>>;
    locked_periods: Record<string, unknown>;
  };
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
  const [activeModalTab, setActiveModalTab] = useState<'profile' | 'telegram' | 'backup'>('profile');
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
  const [pendingRestore, setPendingRestore] = useState<PendingRestorePayload | null>(null);

  const [tgStatus, setTgStatus] = useState<TelegramStatus | null>(null);
  const [tgLinkCode, setTgLinkCode] = useState<TelegramLinkCodeResponse | null>(null);
  const [tgQrUrl, setTgQrUrl] = useState<string>('');
  const [tgBusy, setTgBusy] = useState(false);
  const [tgCopied, setTgCopied] = useState(false);
  const [backupBusy, setBackupBusy] = useState(false);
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

  const uid = useId();
  const shopNameId = `${uid}-shop-name`;
  const ownerId = `${uid}-owner`;
  const taxCodeId = `${uid}-tax-code`;
  const phoneId = `${uid}-phone`;
  const addressId = `${uid}-address`;
  const sectorId = `${uid}-sector`;
  const revenueTierId = `${uid}-rev-tier`;
  const taxMethodId = `${uid}-tax-method`;
  const curPwdId = `${uid}-cur-pwd`;
  const newPwdId = `${uid}-new-pwd`;

  const handleSelectRestoreFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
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
        throw new Error('Tệp JSON không đúng định dạng bản sao lưu của Keiki.');
      }
      const lockedPeriods = parsed.locked_periods ?? {};
      setPendingRestore({
        fileName: file.name,
        txCount: parsed.transactions.length,
        lockCount: Object.keys(lockedPeriods).length,
        payload: {
          household: parsed.household ?? null,
          transactions: parsed.transactions,
          locked_periods: lockedPeriods,
        },
      });
    } catch (err) {
      setPendingRestore(null);
    }
  };

  const handleConfirmRestore = async () => {
    if (!pendingRestore) return;
    setErrorMsg(null);
    setStatusMsg(null);
    setBusy(true);
    try {
      const res = await api.restoreHouseholdBackup(pendingRestore.payload);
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
        setStatusMsg('Đã kết nối Telegram Bot thành công.');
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
      setStatusMsg('Đã lưu hồ sơ hộ kinh doanh. Tiêu đề các mẫu sổ Excel sẽ tự động cập nhật.');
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
      <DialogContent className="max-h-[92vh] overflow-y-auto p-4 sm:max-w-xl sm:p-5">
        <DialogHeader className="border-b border-border pb-2.5">
          <DialogTitle className="flex items-center gap-2 text-lg font-bold text-foreground">
            <AppIcon name="tune" className="text-xl text-brand-ink" />
            Thông tin cửa hàng &amp; Sao lưu
          </DialogTitle>
          <DialogDescription className="text-xs text-muted-foreground">
            Quản lý thông tin hộ kinh doanh in lên sổ Excel, liên kết Telegram và sao lưu dữ liệu.
          </DialogDescription>
        </DialogHeader>

        <Tabs
          value={activeModalTab}
          onValueChange={(v) => setActiveModalTab(v as 'profile' | 'telegram' | 'backup')}
          className="space-y-2.5"
        >
          <TabsList className="grid h-auto w-full grid-cols-3 rounded-xl bg-muted p-1">
            <TabsTrigger
              value="profile"
              className="min-h-9 cursor-pointer rounded-lg px-2 text-xs font-bold data-active:bg-card data-active:text-brand-ink"
            >
              Thông tin &amp; Thuế
            </TabsTrigger>
            <TabsTrigger
              value="telegram"
              className="min-h-9 cursor-pointer rounded-lg px-2 text-xs font-bold data-active:bg-card data-active:text-brand-ink"
            >
              Telegram
            </TabsTrigger>
            <TabsTrigger
              value="backup"
              className="min-h-9 cursor-pointer rounded-lg px-2 text-xs font-bold data-active:bg-card data-active:text-brand-ink"
            >
              Sao lưu &amp; Bảo mật
            </TabsTrigger>
          </TabsList>

          {/* Tab 1: Store & TT 152 Profile */}
          <TabsContent value="profile" className="space-y-2.5">
            <form onSubmit={handleSaveProfile} className="space-y-2.5 pb-1 text-sm">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor={shopNameId} className="block text-xs font-bold text-foreground">
                    Tên cửa hàng / HKD
                  </label>
                  <Input
                    id={shopNameId}
                    type="text"
                    required
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                    className="mt-1"
                  />
                </div>
                <div>
                  <label htmlFor={ownerId} className="block text-xs font-bold text-foreground">
                    Chủ hộ kinh doanh
                  </label>
                  <Input
                    id={ownerId}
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
                  <label htmlFor={taxCodeId} className="block text-xs font-bold text-foreground">
                    Mã số thuế (MST)
                  </label>
                  <Input
                    id={taxCodeId}
                    type="text"
                    value={taxCode}
                    onChange={(e) => setTaxCode(e.target.value)}
                    placeholder="0401999888"
                    className="mt-1 font-mono"
                  />
                </div>
                <div>
                  <label htmlFor={phoneId} className="block text-xs font-bold text-foreground">
                    Số điện thoại
                  </label>
                  <Input
                    id={phoneId}
                    type="tel"
                    autoComplete="tel"
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    className="mt-1 font-mono"
                  />
                </div>
              </div>

              <div>
                <label htmlFor={addressId} className="block text-xs font-bold text-foreground">
                  Địa chỉ kinh doanh
                </label>
                <Input
                  id={addressId}
                  type="text"
                  autoComplete="street-address"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="mt-1"
                />
              </div>

              <div>
                <label htmlFor={sectorId} className="block text-xs font-bold text-foreground">
                  Ngành nghề chính
                </label>
                <Input
                  id={sectorId}
                  type="text"
                  value={businessSector}
                  onChange={(e) => setBusinessSector(e.target.value)}
                  className="mt-1"
                />
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor={revenueTierId} className="block text-xs font-bold text-foreground">
                    Nhóm doanh thu năm
                  </label>
                  <select
                    id={revenueTierId}
                    value={revenueTier}
                    onChange={(e) =>
                      setRevenueTier(e.target.value as 'under_500m' | '500m_to_3b' | 'over_3b')
                    }
                    className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-base font-semibold text-foreground outline-none focus-visible:border-primary focus-visible:ring-3 focus-visible:ring-primary/15 sm:text-sm"
                  >
                    <option value="under_500m">Dưới 500 triệu/năm (Miễn thuế)</option>
                    <option value="500m_to_3b">Từ 500 triệu đến 3 tỷ/năm</option>
                    <option value="over_3b">Trên 3 tỷ/năm (Khấu trừ / Thu nhập ròng)</option>
                  </select>
                </div>
                <div>
                  <label htmlFor={taxMethodId} className="block text-xs font-bold text-foreground">
                    Phương pháp tính thuế
                  </label>
                  <select
                    id={taxMethodId}
                    value={taxMethod}
                    onChange={(e) =>
                      setTaxMethod(e.target.value as 'percentage_revenue' | 'net_income')
                    }
                    className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 text-base font-semibold text-foreground outline-none focus-visible:border-primary focus-visible:ring-3 focus-visible:ring-primary/15 sm:text-sm"
                  >
                    <option value="percentage_revenue">Tỷ lệ % trên doanh thu (S2a-HKD)</option>
                    <option value="net_income">Doanh thu trừ chi phí (S2b/S2c-HKD)</option>
                  </select>
                </div>
              </div>

              <p className="rounded-lg bg-muted/55 px-3 py-2 text-xs leading-relaxed text-muted-foreground">
                Hộ kinh doanh nộp thuế theo tỷ lệ phần trăm doanh thu chọn S2a-HKD. Hộ kê khai theo
                lợi nhuận thực tế chọn S2b/S2c-HKD.
              </p>

              <div className="flex justify-end pt-1">
                <Button type="submit" size="default" disabled={busy}>
                  <AppIcon name="fact_check" className="text-sm" />
                  Lưu hồ sơ HKD
                </Button>
              </div>
            </form>
          </TabsContent>

          {/* Tab 2: Telegram Bot Pairing */}
          <TabsContent value="telegram" className="space-y-3">
            <div className="space-y-3 rounded-xl border border-[#006699]/25 bg-muted/45 p-3.5 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
                  <AppIcon name="send" className="text-sm text-[#006699] dark:text-sky-300" />
                  Kết nối Telegram Bot (@{tgStatus?.bot_username || 'keiki_assistant_bot'})
                </span>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-xs font-bold ${
                    tgStatus?.linked
                      ? 'bg-emerald-500/15 text-emerald-ink'
                      : 'bg-slate-500/15 text-muted-foreground'
                  }`}
                >
                  {tgStatus?.linked ? 'Đã kết nối' : 'Chưa kết nối'}
                </span>
              </div>

              {tgStatus && !tgStatus.configured ? (
                <p className="text-muted-foreground">
                  Tính năng kết nối Telegram Bot hiện chưa được bật trên máy chủ. Anh/chị vẫn có thể
                  ghi sổ và xuất Excel trực tiếp trên giao diện web này.
                </p>
              ) : tgStatus?.linked ? (
                <div className="space-y-2.5">
                  <p className="leading-relaxed text-muted-foreground">
                    Đang đồng bộ trực tiếp với Telegram{' '}
                    <strong className="text-foreground">
                      {tgStatus.telegram_first_name || 'Chủ hộ'}
                      {tgStatus.telegram_username ? ` (@${tgStatus.telegram_username})` : ''}
                    </strong>
                    . Anh/chị gửi ảnh hóa đơn, VietQR hoặc ghi âm vào bot để ghi sổ ngay.
                  </p>
                  <div className="flex flex-wrap items-center gap-2">
                    {isSafeTelegramUrl(tgStatus.bot_url) && (
                      <a
                        href={tgStatus.bot_url}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#006699] px-3 text-xs font-bold text-white hover:bg-[#005580]"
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
                      className="text-xs"
                    >
                      <AppIcon name="notification_important" className="text-sm" />
                      Tổng kết {tgStatus.daily_summary_hour}:00:{' '}
                      {tgStatus.daily_summary_enabled ? 'BẬT' : 'TẮT'}
                    </Button>
                    <Button
                      type="button"
                      variant="destructive"
                      size="sm"
                      disabled={tgBusy}
                      onClick={handleUnlinkTelegram}
                      className="text-xs"
                    >
                      Ngắt kết nối
                    </Button>
                  </div>
                </div>
              ) : (
                <div className="space-y-2.5">
                  <p className="leading-relaxed text-muted-foreground">
                    Gửi ảnh hóa đơn, VietQR, tin nhắn thoại và nhận báo cáo Excel TT 152 ngay trên
                    Telegram. Mọi dữ liệu tự động đồng bộ vào sổ của anh/chị.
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
                        <div className="text-xs text-muted-foreground">
                          Mã kết nối có hiệu lực 10 phút. Sao chép lệnh gửi cho bot hoặc bấm mở Telegram:
                        </div>
                        <div className="flex items-center gap-1.5">
                          <code className="flex-1 rounded-lg bg-muted px-2.5 py-1.5 font-mono text-xs font-bold text-brand-ink">
                            {tgLinkCode.command}
                          </code>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            onClick={() => handleCopyTgCommand(tgLinkCode.command)}
                            className="shrink-0 text-xs font-bold"
                          >
                            <AppIcon name={tgCopied ? 'check' : 'content_copy'} className="text-sm" />
                            {tgCopied ? 'Đã sao chép' : 'Sao chép'}
                          </Button>
                        </div>
                        <div className="flex flex-wrap items-center gap-2">
                          {isSafeTelegramUrl(tgLinkCode.deep_link) && (
                            <a
                              href={tgLinkCode.deep_link}
                              target="_blank"
                              rel="noopener noreferrer"
                              className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-[#006699] px-3 text-xs font-bold text-white shadow-xs hover:bg-[#005580]"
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
                            className="text-xs"
                          >
                            Tạo mã mới
                          </Button>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            disabled={tgBusy}
                            onClick={handleRefreshTelegramStatus}
                            className="text-xs"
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
                      className="h-9 bg-[#006699] text-xs font-bold text-white hover:bg-[#005580]"
                    >
                      <AppIcon name="send" className="text-sm" />
                      {tgBusy ? 'Đang tạo mã...' : 'Tạo mã kết nối Telegram'}
                    </Button>
                  )}
                </div>
              )}
            </div>
          </TabsContent>

          {/* Tab 3: Backup, Restore Confirmation, Quota & Security */}
          <TabsContent value="backup" className="space-y-3.5">
            {quota && (
              <div className="space-y-2.5 rounded-xl border border-border bg-muted/45 p-3.5 text-xs">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="inline-flex items-center gap-1.5 font-bold text-foreground">
                    <AppIcon name="auto_awesome" className="text-sm text-brand-ink" />
                    Hạn mức AI tháng {quota.month}
                  </span>
                  <span className="rounded-full bg-primary/10 px-2.5 py-0.5 text-xs font-bold text-brand-ink uppercase">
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
                          ? 'bg-destructive'
                          : quota.ai_scans_remaining <= 5
                            ? 'bg-amber-ink'
                            : 'bg-primary'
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
                          ? 'bg-destructive'
                          : 'bg-emerald-fill'
                      }`}
                      style={{
                        width: `${Math.min(100, Math.round((quota.ai_chats_used / Math.max(1, quota.ai_chats_limit)) * 100))}%`,
                      }}
                    />
                  </div>
                </div>

                <p className="text-xs leading-relaxed text-muted-foreground">
                  Ghi sổ thủ công, xuất Excel chuẩn TT 152 và sao lưu JSON luôn{' '}
                  <strong className="text-foreground">không giới hạn</strong>. Hạn mức AI tự động
                  làm mới mỗi đầu tháng.
                </p>
              </div>
            )}

            <div className="space-y-3 rounded-xl border border-border bg-muted/35 p-3.5 text-xs">
              <div className="font-bold text-foreground">Sao lưu &amp; Khôi phục dữ liệu sổ (JSON)</div>
              <p className="leading-relaxed text-muted-foreground">
                Tải về toàn bộ giao dịch và trạng thái khóa kỳ thành một tệp JSON để lưu dự phòng
                trên máy tính của anh/chị.
              </p>

              <div className="flex flex-wrap items-center gap-2">
                <button
                  type="button"
                  disabled={backupBusy || busy}
                  onClick={() => void handleDownloadBackup()}
                  className="inline-flex h-9 cursor-pointer items-center gap-1.5 rounded-xl border border-border bg-card px-3 text-xs font-bold text-brand-ink hover:bg-accent disabled:opacity-50"
                >
                  <AppIcon name={backupBusy ? 'pending' : 'download'} className="text-sm" />
                  {backupBusy ? 'Đang tải...' : 'Tải sao lưu JSON'}
                </button>

                <input
                  ref={restoreInputRef}
                  type="file"
                  accept="application/json,.json"
                  onChange={handleSelectRestoreFile}
                  className="hidden"
                />
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={busy}
                  onClick={() => restoreInputRef.current?.click()}
                  className="font-bold text-emerald-ink"
                >
                  <AppIcon name="upload_file" className="text-sm" />
                  Chọn tệp JSON khôi phục
                </Button>
              </div>

              {pendingRestore && (
                <div
                  role="alert"
                  className="space-y-2.5 rounded-xl border border-crimson-ink/35 bg-red-50/90 p-3 dark:border-red-500/40 dark:bg-red-950/50"
                >
                  <div className="font-bold text-crimson-ink">
                    Xác nhận khôi phục dữ liệu từ tệp {pendingRestore.fileName}?
                  </div>
                  <p className="leading-relaxed text-foreground">
                    Thao tác này sẽ thay thế dữ liệu sổ hiện tại bằng{' '}
                    <strong>{pendingRestore.txCount} bút toán</strong> và{' '}
                    <strong>{pendingRestore.lockCount} kỳ khóa</strong> có trong tệp sao lưu.
                  </p>
                  <div className="flex flex-wrap gap-2">
                    <Button
                      type="button"
                      variant="destructive-solid"
                      size="sm"
                      disabled={busy}
                      onClick={() => void handleConfirmRestore()}
                      className="font-bold"
                    >
                      {busy ? 'Đang khôi phục...' : 'Xác nhận khôi phục'}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      disabled={busy}
                      onClick={() => setPendingRestore(null)}
                    >
                      Hủy bỏ
                    </Button>
                  </div>
                </div>
              )}
            </div>

            {isPasswordAccount && (
              <>
                <Separator />
                <form onSubmit={handleChangePassword} className="space-y-2.5 text-sm">
                  <div className="flex items-center gap-1.5 text-xs font-bold text-foreground">
                    <AppIcon name="key" className="text-sm text-emerald-ink" />
                    <span>Đổi mật khẩu tài khoản số điện thoại</span>
                  </div>
                  <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
                    <div>
                      <label htmlFor={curPwdId} className="block text-xs font-bold text-foreground">
                        Mật khẩu hiện tại
                      </label>
                      <Input
                        id={curPwdId}
                        type="password"
                        autoComplete="current-password"
                        value={currentPassword}
                        onChange={(e) => setCurrentPassword(e.target.value)}
                        placeholder="Nhập mật khẩu hiện tại"
                        required
                        className="mt-1"
                      />
                    </div>
                    <div>
                      <label htmlFor={newPwdId} className="block text-xs font-bold text-foreground">
                        Mật khẩu mới (tối thiểu 8 ký tự)
                      </label>
                      <Input
                        id={newPwdId}
                        type="password"
                        autoComplete="new-password"
                        value={newPassword}
                        onChange={(e) => setNewPassword(e.target.value)}
                        placeholder="Nhập mật khẩu mới"
                        required
                        minLength={8}
                        className="mt-1"
                      />
                    </div>
                  </div>
                  <div className="flex justify-end">
                    <Button type="submit" variant="outline" size="sm" disabled={busy}>
                      Cập nhật mật khẩu
                    </Button>
                  </div>
                </form>
              </>
            )}
          </TabsContent>
        </Tabs>

        {statusMsg && (
          <div role="status" className="rounded-xl bg-emerald-50 px-3.5 py-2 text-xs font-semibold text-emerald-ink dark:bg-emerald-950/50">
            {statusMsg}
          </div>
        )}
        {errorMsg && (
          <div role="alert" className="rounded-xl bg-red-50 px-3.5 py-2 text-xs font-semibold text-crimson-ink dark:bg-red-950/50">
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

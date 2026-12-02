import { useEffect, useState } from 'react';
import QRCode from 'qrcode';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { AppIcon } from '@/components/AppIcon';

interface MobileConnectModalProps {
  open: boolean;
  onClose: () => void;
  lanUrls: string[];
}

export function MobileConnectModal({
  open,
  onClose,
  lanUrls,
}: MobileConnectModalProps) {
  const [selectedUrlIdx, setSelectedUrlIdx] = useState(0);
  const [copied, setCopied] = useState(false);
  const [qrDataUrl, setQrDataUrl] = useState<string>('');

  const activeUrl =
    lanUrls[selectedUrlIdx] ||
    lanUrls[0] ||
    (typeof window !== 'undefined' ? window.location.origin : '');

  const isLoopbackUrl = /https?:\/\/(localhost|127\.0\.0\.1)(:\d+)?/i.test(activeUrl);
  const isPlainHttpLan = /^http:\/\/(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.)/i.test(activeUrl);

  useEffect(() => {
    let active = true;
    if (!open || !activeUrl) return;
    QRCode.toDataURL(activeUrl, {
      width: 240,
      margin: 1,
      errorCorrectionLevel: 'M',
      color: { dark: '#111625', light: '#FFFFFF' },
    })
      .then((url) => {
        if (active) setQrDataUrl(url);
      })
      .catch(() => {
        if (active) setQrDataUrl('');
      });
    return () => {
      active = false;
    };
  }, [open, activeUrl]);

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(activeUrl);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // ignore clipboard errors in restricted contexts
    }
  };

  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto p-0 sm:max-w-lg">
        <DialogHeader className="border-b border-border bg-muted/60 px-5 py-4">
          <div className="flex items-center gap-2.5 pr-6">
            <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-[#2E2396]/10 text-[#2E2396] dark:bg-indigo-500/20 dark:text-indigo-300">
              <AppIcon name="smartphone" className="text-xl" />
            </span>
            <div className="min-w-0">
              <DialogTitle className="text-base font-bold text-foreground">
                Mở Keiki trên Điện thoại (iOS &amp; Android)
              </DialogTitle>
              <DialogDescription className="mt-0.5 text-xs text-muted-foreground">
                Quét mã QR để chụp hóa đơn, dán ảnh chuyển khoản &amp; ghi âm giọng nói ngay trên điện thoại.
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-3 p-5">
          {lanUrls.length > 1 && (
            <div className="flex flex-wrap gap-1.5">
              {lanUrls.map((u, idx) => (
                <Button
                  key={u}
                  type="button"
                  size="sm"
                  variant={idx === selectedUrlIdx ? 'default' : 'outline'}
                  onClick={() => setSelectedUrlIdx(idx)}
                  className="font-mono text-xs"
                >
                  {u}
                </Button>
              ))}
            </div>
          )}

          <div className="flex flex-col items-stretch gap-3 rounded-xl bg-muted/55 p-4 sm:flex-row sm:items-center">
            <div className="flex h-36 w-full shrink-0 flex-col items-center justify-center rounded-xl border border-border bg-white p-2 text-center sm:w-36">
              {qrDataUrl ? (
                <img
                  src={qrDataUrl}
                  alt={`Mã QR mở ${activeUrl}`}
                  className="h-32 w-32 object-contain"
                />
              ) : (
                <div className="flex flex-col items-center justify-center text-[#2E2396]">
                  <AppIcon name="qr_code_2" className="text-4xl" />
                  <span className="mt-1 text-xs font-semibold text-slate-600">Đang tạo QR...</span>
                </div>
              )}
            </div>

            <div className="min-w-0 flex-1 space-y-2.5">
              <div className="rounded-lg border border-border bg-card px-3 py-2 font-mono text-xs font-semibold text-[#2E2396] break-all dark:text-indigo-300">
                {activeUrl}
              </div>
              <div className="flex flex-wrap items-center gap-2">
                <Button type="button" variant="emerald" size="sm" onClick={handleCopy}>
                  <AppIcon name={copied ? 'check' : 'content_copy'} className="text-base" />
                  {copied ? 'Đã sao chép!' : 'Sao chép đường dẫn'}
                </Button>
              </div>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Sau khi mở trên Safari hoặc Chrome điện thoại, chọn{' '}
                <strong className="text-foreground">Thêm vào Màn hình chính</strong> để dùng như ứng dụng độc lập.
              </p>
            </div>
          </div>

          {isLoopbackUrl && (
            <div className="rounded-xl border border-amber-300/60 bg-amber-50/80 px-3.5 py-2.5 text-xs leading-relaxed text-amber-900 dark:border-amber-500/35 dark:bg-amber-950/45 dark:text-amber-200">
              <strong>Lưu ý địa chỉ nội bộ:</strong> Đường dẫn <code>localhost</code> chỉ mở được trên chính
              máy tính này. Khi triển khai tên miền công khai hoặc mạng Wi-Fi chung, mã QR sẽ mở trực tiếp trên điện thoại.
            </div>
          )}

          {isPlainHttpLan && (
            <div className="rounded-xl border border-sky-300/60 bg-sky-50/80 px-3.5 py-2.5 text-xs leading-relaxed text-sky-900 dark:border-sky-500/35 dark:bg-sky-950/45 dark:text-sky-200">
              <strong>Lưu ý khi dùng qua Wi-Fi nội bộ (HTTP):</strong> Điện thoại chụp/chọn ảnh hóa đơn và
              gõ câu nói bình thường; riêng ghi âm Micro trực tiếp trên trình duyệt đòi hỏi kết nối HTTPS.
            </div>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}

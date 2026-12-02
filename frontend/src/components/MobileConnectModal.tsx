import { useEffect, useState } from 'react';
import QRCode from 'qrcode';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import { AppIcon } from '@/components/AppIcon';

interface MobileConnectModalProps {
  open: boolean;
  onClose: () => void;
  lanUrls: string[];
  mobilePreview: boolean;
  onToggleMobilePreview: () => void;
}

export function MobileConnectModal({
  open,
  onClose,
  lanUrls,
  mobilePreview,
  onToggleMobilePreview,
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
                Sử dụng Keiki trên Điện thoại (iOS &amp; Android)
              </DialogTitle>
              <DialogDescription className="mt-0.5 text-xs text-muted-foreground">
                Hỗ trợ PWA, Camera chụp hóa đơn, dán ảnh VietQR &amp; ghi âm giọng nói.
              </DialogDescription>
            </div>
          </div>
        </DialogHeader>

        <div className="space-y-4 p-5">
          {/* Option 1: Toggle Mobile Frame Preview */}
          <div className="rounded-xl bg-[#E8ECF6]/60 p-4 dark:bg-indigo-950/45">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
              <div className="min-w-0">
                <div className="text-sm font-bold text-[#2E2396] dark:text-indigo-300">
                  1. Xem giao diện Điện thoại (390×844px) ngay trên màn hình
                </div>
                <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                  Kiểm thử trực tiếp thanh điều hướng 4 tab và thao tác một tay.
                </p>
              </div>
              <Button
                type="button"
                variant={mobilePreview ? 'destructive-solid' : 'default'}
                size="lg"
                onClick={() => {
                  onToggleMobilePreview();
                  onClose();
                }}
                className="shrink-0"
              >
                {mobilePreview ? 'Thoát khung ĐT' : 'Bật khung ĐT'}
              </Button>
            </div>
          </div>

          <Separator />

          {/* Option 2: Scan Real QR Code / Open over Wi-Fi */}
          <div className="space-y-3">
            <div>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="text-sm font-bold text-foreground">
                  2. Quét mã QR mở trên Điện thoại thật
                </span>
                <Badge variant="emerald">Zero Third-Party Leak</Badge>
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                Mở Camera iPhone hoặc Zalo / Chrome trên Android quét mã QR bên dưới để truy cập trực tiếp:
              </p>
            </div>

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
                <strong>Lưu ý địa chỉ localhost:</strong> Đường dẫn <code>localhost</code> chỉ mở được
                trên chính máy tính này. Hãy đăng nhập tài khoản trên máy tính để hệ thống tự hiển thị địa
                chỉ IP Wi-Fi nội bộ (<code>192.168.x.x</code>) cho điện thoại quét.
              </div>
            )}

            {isPlainHttpLan && (
              <div className="rounded-xl border border-sky-300/60 bg-sky-50/80 px-3.5 py-2.5 text-xs leading-relaxed text-sky-900 dark:border-sky-500/35 dark:bg-sky-950/45 dark:text-sky-200">
                <strong>Mẹo dùng trên Wi-Fi nội bộ (HTTP):</strong> Điện thoại chụp/chọn ảnh hóa đơn và
                gõ câu nói tiếng Việt bình thường. Riêng thao tác thu Micro trực tiếp trên trình duyệt đòi
                hỏi kết nối HTTPS (hoặc chọn sẵn tệp ghi âm từ điện thoại).
              </div>
            )}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

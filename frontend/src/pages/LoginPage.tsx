import { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import type { HouseholdLoginPayload } from '../api/endpoints';
import { AuthPanel } from '../components/AuthPanel';
import { KeikiMark } from '../components/KeikiMark';
import { AppIcon } from '@/components/AppIcon';

const LOGIN_GUIDE_TEXT =
  'Xin chào quý doanh nghiệp và hộ kinh doanh. Bạn có thể đăng nhập bằng Google hoặc đăng ký bằng số điện thoại để mở sổ kế toán Keiki.';

function trySpeakGuideLocally(text: string, onUnsupported: () => void): void {
  if (typeof window === 'undefined' || !('speechSynthesis' in window) || !text.trim()) {
    onUnsupported();
    return;
  }
  const speakWithVoices = (voices: SpeechSynthesisVoice[]): boolean => {
    const viVoice = voices.find((v) => v.lang.toLowerCase().startsWith('vi'));
    if (!viVoice) return false;
    window.speechSynthesis.cancel();
    const u = new SpeechSynthesisUtterance(text);
    u.voice = viVoice;
    u.lang = 'vi-VN';
    window.speechSynthesis.speak(u);
    return true;
  };
  try {
    const initialVoices = window.speechSynthesis.getVoices();
    if (initialVoices.length > 0) {
      if (!speakWithVoices(initialVoices)) {
        onUnsupported();
      }
      return;
    }
    let resolved = false;
    const handleVoicesChanged = () => {
      if (resolved) return;
      resolved = true;
      window.speechSynthesis.removeEventListener?.('voiceschanged', handleVoicesChanged);
      if (!speakWithVoices(window.speechSynthesis.getVoices())) {
        onUnsupported();
      }
    };
    window.speechSynthesis.addEventListener?.('voiceschanged', handleVoicesChanged);
    window.setTimeout(() => {
      if (!resolved) {
        resolved = true;
        window.speechSynthesis.removeEventListener?.('voiceschanged', handleVoicesChanged);
        if (!speakWithVoices(window.speechSynthesis.getVoices())) {
          onUnsupported();
        }
      }
    }, 350);
  } catch {
    onUnsupported();
  }
}

interface LoginPageProps {
  isDark: boolean;
  onToggleTheme: () => void;
  largeText: boolean;
  onToggleLargeText: () => void;
  onOpenMobileModal: () => void;
  onBackToLanding?: () => void;
  initialMode?: 'login' | 'register';
  sessionNotice?: string | null;
  onDismissNotice?: () => void;
  onLoginSuccess: (payload: HouseholdLoginPayload, welcomeMsg: string) => void;
}

export function LoginPage({
  isDark,
  onToggleTheme,
  largeText,
  onToggleLargeText,
  onOpenMobileModal,
  onBackToLanding,
  initialMode = 'login',
  sessionNotice,
  onDismissNotice,
  onLoginSuccess,
}: LoginPageProps) {
  const [guideBannerOpen, setGuideBannerOpen] = useState(false);

  useEffect(() => {
    return () => {
      if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
        window.speechSynthesis.cancel();
      }
    };
  }, []);

  return (
    <div className="flex min-h-screen flex-col justify-between bg-background text-foreground">
      {/* Sticky Minimal Top Bar */}
      <header className="sticky top-0 z-30 border-b border-border bg-card/95 backdrop-blur">
        <div className="mx-auto flex w-full max-w-5xl flex-wrap items-center justify-between gap-3 px-4 py-3 sm:px-6">
          <div className="flex items-center gap-3">
            {onBackToLanding && (
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onBackToLanding}
                aria-label="Quay về trang giới thiệu"
                className="h-10 text-xs font-bold"
              >
                <AppIcon name="arrow_back" className="text-base" />
                <span className="hidden sm:inline">Trang giới thiệu</span>
              </Button>
            )}
            <div className="flex items-center gap-2.5">
              <KeikiMark className="h-9 w-9" />
              <div className="flex items-center gap-2">
                <span className="font-heading text-lg font-extrabold tracking-tight text-foreground">
                  Keiki
                </span>
              </div>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <Button
              type="button"
              variant="outline"
              size="sm"
              onClick={onOpenMobileModal}
              aria-label="Mở trên điện thoại bằng mã QR"
              className="h-10 border-[#2E2396]/30 text-xs font-bold text-[#2E2396] dark:border-indigo-400/35 dark:text-indigo-300"
            >
              <AppIcon name="qr_code_scanner" className="text-base" />
              <span className="hidden sm:inline">Mở trên Điện thoại</span>
            </Button>

            <Button
              type="button"
              variant={guideBannerOpen ? 'default' : 'outline'}
              size="sm"
              onClick={() => {
                setGuideBannerOpen(true);
                trySpeakGuideLocally(LOGIN_GUIDE_TEXT, () => setGuideBannerOpen(true));
              }}
              aria-label="Nghe hoặc xem hướng dẫn đăng nhập"
              className="h-10 text-xs font-bold"
            >
              <AppIcon name="volume_up" className="text-base" />
              <span className="hidden md:inline">Nghe hướng dẫn</span>
            </Button>

            <Button
              type="button"
              variant={isDark ? 'default' : 'outline'}
              size="sm"
              onClick={onToggleTheme}
              aria-pressed={isDark}
              aria-label={isDark ? 'Chuyển sang giao diện Sáng' : 'Chuyển sang giao diện Tối'}
              title={isDark ? 'Chuyển sang chế độ Sáng' : 'Chuyển sang chế độ Tối'}
              className="h-10 text-xs font-bold"
            >
              <AppIcon name={isDark ? 'sun' : 'moon'} className="text-base" />
              <span className="hidden sm:inline">{isDark ? 'Sáng' : 'Tối'}</span>
            </Button>

            <Button
              type="button"
              variant={largeText ? 'default' : 'outline'}
              size="sm"
              onClick={onToggleLargeText}
              aria-pressed={largeText}
              aria-label="Bật hoặc tắt chế độ chữ to"
              className="h-10 text-xs font-bold"
            >
              <AppIcon name="format_size" className="text-base" />
              <span className="hidden sm:inline">Chữ to</span>
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto flex w-full max-w-5xl flex-1 flex-col justify-center px-4 py-4 sm:px-6">
        {sessionNotice && (
          <div
            role="alert"
            className="mb-4 flex items-start justify-between gap-3 rounded-xl border border-amber-300/70 bg-amber-50/90 px-4 py-3 text-xs font-semibold leading-relaxed text-[#92400E] dark:border-amber-500/40 dark:bg-amber-950/55 dark:text-amber-200"
          >
            <div className="flex items-start gap-2">
              <AppIcon name="warning" className="mt-0.5 shrink-0 text-base" />
              <span>{sessionNotice}</span>
            </div>
            {onDismissNotice && (
              <button
                type="button"
                onClick={onDismissNotice}
                className="shrink-0 cursor-pointer font-bold underline"
              >
                Đóng
              </button>
            )}
          </div>
        )}
        {guideBannerOpen && (
          <div className="mb-4 flex items-start justify-between gap-3 rounded-xl border border-[#2E2396]/25 bg-indigo-50/75 px-4 py-3 text-xs leading-relaxed text-[#2E2396] dark:border-indigo-400/35 dark:bg-indigo-950/50 dark:text-indigo-200">
            <div className="flex items-start gap-2">
              <AppIcon name="info" className="mt-0.5 shrink-0 text-base" />
              <span>{LOGIN_GUIDE_TEXT}</span>
            </div>
            <button
              type="button"
              onClick={() => setGuideBannerOpen(false)}
              className="shrink-0 cursor-pointer font-bold underline"
            >
              Đóng
            </button>
          </div>
        )}
        <AuthPanel
          variant="page"
          initialMode={initialMode}
          onLoginSuccess={onLoginSuccess}
        />
      </main>

      <footer className="px-4 py-5 text-center text-xs text-muted-foreground">
        Hỗ trợ Doanh nghiệp Vừa &amp; Nhỏ (SME) và Hộ Kinh Doanh toàn quốc • Google Gemini &amp;
        Google Cloud
      </footer>
    </div>
  );
}

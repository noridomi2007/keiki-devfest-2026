import { lazy, Suspense, useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, MotionConfig, motion } from 'motion/react';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Skeleton } from '@/components/ui/skeleton';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@/components/ui/tooltip';
import { api, type HouseholdLoginPayload } from './api/endpoints';
import { useTheme } from './hooks/useTheme';
import { KeikiMark } from './components/KeikiMark';
import { vi } from './i18n/vi';
import { AddPage } from './pages/AddPage';
import { LedgerPage } from './pages/LedgerPage';
import './styles/editorial.css';
import type { SettingsStatus, Transaction } from './types/contract';
import { formatVnd, getLocalMonthIso } from './utils/money';
import { stopSpeakingVietnamese } from './utils/speech';
import { AppIcon } from '@/components/AppIcon';

const LandingPage = lazy(() =>
  import('./pages/LandingPage').then((m) => ({ default: m.LandingPage }))
);
const LoginPage = lazy(() =>
  import('./pages/LoginPage').then((m) => ({ default: m.LoginPage }))
);
const ReviewPage = lazy(() =>
  import('./pages/ReviewPage').then((m) => ({ default: m.ReviewPage }))
);
const ReportPage = lazy(() =>
  import('./pages/ReportPage').then((m) => ({ default: m.ReportPage }))
);
const AgentCopilotModal = lazy(() =>
  import('./components/AgentCopilotModal').then((m) => ({ default: m.AgentCopilotModal }))
);
const HouseholdProfileModal = lazy(() =>
  import('./components/HouseholdProfileModal').then((m) => ({ default: m.HouseholdProfileModal }))
);
const MobileConnectModal = lazy(() =>
  import('./components/MobileConnectModal').then((m) => ({ default: m.MobileConnectModal }))
);

function ViewFallback() {
  return (
    <div className="mx-auto w-full max-w-4xl space-y-4 p-6">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-36 w-full rounded-2xl" />
      <Skeleton className="h-36 w-full rounded-2xl" />
    </div>
  );
}

type ActiveTab = 'add' | 'ledger' | 'review' | 'report';

function readInitialHash(): {
  unauthView: 'landing' | 'login';
  authInitialMode: 'login' | 'register';
  activeTab: ActiveTab;
} {
  if (typeof window === 'undefined') {
    return { unauthView: 'landing', authInitialMode: 'login', activeTab: 'ledger' };
  }
  const h = window.location.hash.replace(/^#/, '').toLowerCase();
  if (h === 'register') return { unauthView: 'login', authInitialMode: 'register', activeTab: 'ledger' };
  if (h === 'login') return { unauthView: 'login', authInitialMode: 'login', activeTab: 'ledger' };
  if (h === 'add' || h === 'ledger' || h === 'review' || h === 'report') {
    return { unauthView: 'landing', authInitialMode: 'login', activeTab: h as ActiveTab };
  }
  return { unauthView: 'landing', authInitialMode: 'login', activeTab: 'ledger' };
}

export function App() {
  const initialHash = readInitialHash();
  const [authChecked, setAuthChecked] = useState<boolean>(false);
  const [isLoggedIn, setIsLoggedIn] = useState<boolean>(false);
  const [unauthView, setUnauthView] = useState<'landing' | 'login'>(initialHash.unauthView);
  const [authInitialMode, setAuthInitialMode] = useState<'login' | 'register'>(
    initialHash.authInitialMode
  );
  const [activeTab, setActiveTabState] = useState<ActiveTab>(initialHash.activeTab);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [settingsStatus, setSettingsStatus] = useState<SettingsStatus | null>(null);
  const { isDark, toggleTheme, largeText, toggleLargeText } = useTheme();
  const [showMobileModal, setShowMobileModal] = useState(false);
  const [showAgentModal, setShowAgentModal] = useState(false);
  const [showProfileModal, setShowProfileModal] = useState(false);
  const [showMobileMenu, setShowMobileMenu] = useState(false);
  const [confirmLogout, setConfirmLogout] = useState(false);
  const [avatarError, setAvatarError] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [activeMonth, setActiveMonth] = useState(() => getLocalMonthIso());

  const scrollTopRespectingMotion = useCallback(() => {
    if (typeof window === 'undefined') return;
    const reduce = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
    window.scrollTo({ top: 0, behavior: reduce ? 'auto' : 'smooth' });
  }, []);

  const setActiveTab = useCallback((nextTab: ActiveTab) => {
    stopSpeakingVietnamese();
    setActiveTabState(nextTab);
    if (typeof window !== 'undefined' && window.location.hash !== `#${nextTab}`) {
      try {
        window.history.pushState(null, '', `#${nextTab}`);
      } catch {
        // ignore history error
      }
    }
  }, []);

  const navigateUnauthView = useCallback(
    (nextView: 'landing' | 'login', mode?: 'login' | 'register') => {
      setUnauthView(nextView);
      if (mode) setAuthInitialMode(mode);
      if (typeof window !== 'undefined') {
        const targetHash =
          nextView === 'login' ? (mode === 'register' ? '#register' : '#login') : '#landing';
        if (window.location.hash !== targetHash) {
          try {
            window.history.pushState(null, '', targetHash);
          } catch {
            // ignore
          }
        }
      }
    },
    []
  );

  useEffect(() => {
    const onPopState = () => {
      const h = window.location.hash.replace(/^#/, '').toLowerCase();
      if (!isLoggedIn) {
        if (h === 'register') {
          setAuthInitialMode('register');
          setUnauthView('login');
        } else if (h === 'login') {
          setAuthInitialMode('login');
          setUnauthView('login');
        } else {
          setUnauthView('landing');
        }
      } else if (h === 'add' || h === 'ledger' || h === 'review' || h === 'report') {
        stopSpeakingVietnamese();
        setActiveTabState(h as ActiveTab);
      }
    };
    window.addEventListener('popstate', onPopState);
    return () => window.removeEventListener('popstate', onPopState);
  }, [isLoggedIn]);

  const loadData = useCallback(async (forceFetchTransactions = false) => {
    try {
      const stRes = await api.getSettingsStatus();
      setSettingsStatus(stRes);
      setAvatarError(false);
      if (stRes.authenticated || forceFetchTransactions) {
        setIsLoggedIn(true);
        const txRes = await api.listTransactions();
        setTransactions(txRes.items);
        return txRes.items;
      }
    } catch {
      // ignore initial fetch error
    } finally {
      setAuthChecked(true);
    }
    return null;
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      if (!isLoggedIn) return;
      stopSpeakingVietnamese();
      if (bannerTimerRef.current) {
        window.clearTimeout(bannerTimerRef.current);
        bannerTimerRef.current = null;
      }
      setIsLoggedIn(false);
      setSettingsStatus(null);
      setTransactions([]);
      setShowAgentModal(false);
      setShowProfileModal(false);
      navigateUnauthView('login');
      setStatusBanner('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
    };
    window.addEventListener('keiki:unauthorized', onUnauthorized);
    return () => window.removeEventListener('keiki:unauthorized', onUnauthorized);
  }, [isLoggedIn, navigateUnauthView]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const bannerTimerRef = useRef<number | null>(null);
  const syncDebounceRef = useRef<number | null>(null);

  useEffect(() => {
    if (!isLoggedIn || typeof window === 'undefined' || typeof EventSource === 'undefined') {
      return;
    }

    let es: EventSource | null = null;
    let reconnectTimer: number | null = null;
    let retryDelayMs = 2000;
    let disposed = false;

    const handleMessage = (msg: MessageEvent) => {
      retryDelayMs = 2000;
      try {
        const ev = JSON.parse(msg.data) as {
          type?: string;
          source?: string;
          action?: string;
          counterparty?: string;
          amount_vnd?: number;
          status?: string;
          linked?: boolean;
        };
        if (!ev.type || ev.type === 'connected') return;

        window.dispatchEvent(new CustomEvent('keiki:realtime-sync', { detail: ev }));

        if (ev.type === 'transaction_created' || ev.type === 'transaction_updated') {
          if (syncDebounceRef.current) window.clearTimeout(syncDebounceRef.current);
          syncDebounceRef.current = window.setTimeout(() => {
            void loadData();
          }, 150);

          if (ev.source === 'telegram') {
            const cp = ev.counterparty || 'Giao dịch mới';
            const amt = typeof ev.amount_vnd === 'number' ? ` (${formatVnd(ev.amount_vnd)})` : '';
            const statusText =
              ev.type === 'transaction_created'
                ? ev.status === 'recorded'
                  ? 'Đã ghi sổ'
                  : 'Cần hỏi lại'
                : 'Đã cập nhật';
            setStatusBanner(`Telegram vừa đồng bộ: ${cp}${amt} (${statusText})`);
            if (bannerTimerRef.current) window.clearTimeout(bannerTimerRef.current);
            bannerTimerRef.current = window.setTimeout(() => setStatusBanner(null), 5000);
          }
        } else if (ev.type === 'telegram_link_changed') {
          setStatusBanner(
            ev.linked
              ? 'Đã liên kết Telegram Bot thành công. Dữ liệu sẽ tự động đồng bộ.'
              : 'Đã ngắt liên kết Telegram Bot khỏi hộ kinh doanh.'
          );
          if (bannerTimerRef.current) window.clearTimeout(bannerTimerRef.current);
          bannerTimerRef.current = window.setTimeout(() => setStatusBanner(null), 4500);
        }
      } catch {
        // ignore malformed SSE payloads
      }
    };

    const disconnectStream = () => {
      if (reconnectTimer) {
        window.clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
      if (es) {
        es.close();
        es = null;
      }
    };

    const connectStream = () => {
      if (disposed || es || document.visibilityState === 'hidden') return;
      const stream = new EventSource('/api/household/events');
      es = stream;
      stream.onopen = () => {
        retryDelayMs = 2000;
      };
      stream.onmessage = handleMessage;
      stream.onerror = () => {
        stream.close();
        if (es === stream) es = null;
        if (disposed || document.visibilityState === 'hidden') return;
        // Probe session health before scheduling exponential backoff reconnect
        api
          .getSettingsStatus()
          .then((st) => {
            if (disposed) return;
            if (!st.authenticated) {
              window.dispatchEvent(new CustomEvent('keiki:unauthorized'));
              return;
            }
            const delay = retryDelayMs;
            retryDelayMs = Math.min(30_000, retryDelayMs * 2);
            reconnectTimer = window.setTimeout(() => {
              reconnectTimer = null;
              connectStream();
            }, delay);
          })
          .catch(() => {
            if (disposed || document.visibilityState === 'hidden') return;
            const delay = retryDelayMs;
            retryDelayMs = Math.min(30_000, retryDelayMs * 2);
            reconnectTimer = window.setTimeout(() => {
              reconnectTimer = null;
              connectStream();
            }, delay);
          });
      };
    };

    const onVisibilityChange = () => {
      if (document.visibilityState === 'hidden') {
        // Close idle background SSE stream so Cloud Run can scale down to 0 cleanly
        disconnectStream();
      } else {
        retryDelayMs = 2000;
        connectStream();
        if (syncDebounceRef.current) window.clearTimeout(syncDebounceRef.current);
        syncDebounceRef.current = window.setTimeout(() => {
          void loadData();
        }, 120);
      }
    };

    connectStream();
    document.addEventListener('visibilitychange', onVisibilityChange);

    return () => {
      disposed = true;
      document.removeEventListener('visibilitychange', onVisibilityChange);
      disconnectStream();
      if (syncDebounceRef.current) window.clearTimeout(syncDebounceRef.current);
      if (bannerTimerRef.current) window.clearTimeout(bannerTimerRef.current);
    };
  }, [isLoggedIn, loadData]);

  const pendingCount = transactions.filter((t) => t.status === 'needs_review').length;
  const lanUrls = settingsStatus?.lan_urls || [];

  const handleLoginSuccess = async (_payload: HouseholdLoginPayload, welcomeMsg: string) => {
    setSettingsStatus(null);
    setTransactions([]);
    setAvatarError(false);
    setIsLoggedIn(true);
    setStatusBanner(welcomeMsg);
    const items = await loadData(true);
    if (items && items.length === 0 && typeof window !== 'undefined' && window.innerWidth < 1024) {
      setActiveTab('add');
    } else if (typeof window !== 'undefined') {
      setActiveTab(activeTab);
    }
    if (bannerTimerRef.current) window.clearTimeout(bannerTimerRef.current);
    bannerTimerRef.current = window.setTimeout(() => setStatusBanner(null), 4000);
  };

  const handleLogout = async () => {
    stopSpeakingVietnamese();
    setConfirmLogout(false);
    setShowMobileMenu(false);
    if (bannerTimerRef.current) {
      window.clearTimeout(bannerTimerRef.current);
      bannerTimerRef.current = null;
    }
    setStatusBanner(null);
    try {
      await api.logout();
    } catch {
      // ignore logout error
    }
    setIsLoggedIn(false);
    navigateUnauthView('landing');
    setSettingsStatus(null);
    setTransactions([]);
    setShowAgentModal(false);
    setShowProfileModal(false);
  };

  const hh = settingsStatus?.household;

  const content = !authChecked ? (
    <div className="flex min-h-screen items-center justify-center bg-background text-foreground">
      <ViewFallback />
    </div>
  ) : !isLoggedIn ? (
    <Suspense fallback={<ViewFallback />}>
      {unauthView === 'landing' ? (
        <LandingPage
          isDark={isDark}
          onToggleTheme={toggleTheme}
          largeText={largeText}
          onToggleLargeText={toggleLargeText}
          onOpenMobileModal={() => setShowMobileModal(true)}
          onNavigateLogin={(mode = 'login') => {
            navigateUnauthView('login', mode);
            scrollTopRespectingMotion();
          }}
          onLoginSuccess={handleLoginSuccess}
        />
      ) : (
        <LoginPage
          isDark={isDark}
          onToggleTheme={toggleTheme}
          largeText={largeText}
          onToggleLargeText={toggleLargeText}
          onOpenMobileModal={() => setShowMobileModal(true)}
          onBackToLanding={() => {
            navigateUnauthView('landing');
            scrollTopRespectingMotion();
          }}
          initialMode={authInitialMode}
          sessionNotice={statusBanner}
          onDismissNotice={() => setStatusBanner(null)}
          onLoginSuccess={handleLoginSuccess}
        />
      )}
    </Suspense>
  ) : (
    <TooltipProvider>
      <div className="flex min-h-screen flex-col overflow-x-hidden bg-background pb-24 text-foreground lg:pb-8">
        {/* Top Header */}
        <header className="sticky top-0 z-30 border-b border-border bg-card/95 backdrop-blur">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-3 py-2.5 sm:px-4 sm:py-3">
            <div className="flex w-full min-w-0 items-center gap-2.5 sm:w-auto sm:flex-1">
              {hh?.picture && !avatarError ? (
                <img
                  src={hh.picture}
                  alt={hh.owner || 'Ảnh đại diện'}
                  referrerPolicy="no-referrer"
                  onError={() => setAvatarError(true)}
                  className="h-10 w-10 shrink-0 rounded-xl border border-brand-ink object-cover shadow-xs sm:h-11 sm:w-11"
                />
              ) : (
                <KeikiMark className="h-10 w-10 shrink-0 sm:h-11 sm:w-11" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h1 className="font-heading truncate text-base font-extrabold tracking-tight text-brand-ink sm:text-xl">
                    {vi.appName}
                  </h1>
                  <Badge variant="secondary" className="max-w-[140px] truncate text-brand-ink sm:max-w-none">
                    {hh?.owner || 'Chủ hộ kinh doanh'}
                  </Badge>
                  {hh?.email && (
                    <Badge
                      variant="outline"
                      className="hidden max-w-[180px] truncate text-[#1D4ED8] xl:inline-flex dark:text-sky-300"
                    >
                      Google: {hh.email}
                    </Badge>
                  )}
                </div>
                <p className="flex flex-wrap items-center gap-x-1.5 text-xs font-medium text-muted-foreground">
                  <span className="truncate">{hh?.name || 'Hộ kinh doanh cá thể'}</span>
                  {hh?.tax_code && (
                    <>
                      <span aria-hidden="true">•</span>
                      <span className="whitespace-nowrap">
                        MST:{' '}
                        <strong className="font-mono text-foreground">{hh.tax_code}</strong>
                      </span>
                    </>
                  )}
                </p>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-1.5 sm:gap-2">
              <Button
                type="button"
                size="sm"
                variant="secondary"
                onClick={() => setShowAgentModal(true)}
                aria-label="Hỏi trợ lý kế toán Keiki AI"
                title="Hỏi trợ lý kế toán Keiki AI"
                className="h-9 px-2.5 text-xs font-bold text-brand-ink"
              >
                <AppIcon name="psychology" className="text-base" />
                <span>Hỏi AI</span>
              </Button>

              <Button
                type="button"
                size="sm"
                variant={largeText ? 'default' : 'outline'}
                onClick={toggleLargeText}
                aria-pressed={largeText}
                aria-label="Bật hoặc tắt chữ to dễ đọc"
                title={vi.actions.largeText}
                className="h-9 px-2.5 text-xs font-bold"
              >
                <AppIcon name="format_size" className="text-base" />
                <span>{vi.actions.largeText}</span>
              </Button>

              {/* Mobile consolidated menu button to avoid cramped unlabeled icons and accidental logout */}
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setShowMobileMenu(true)}
                aria-label="Mở menu tài khoản, giao diện và QR"
                className="h-9 px-2.5 text-xs font-bold sm:hidden"
              >
                <AppIcon name="tune" className="text-base" />
                <span>Tùy chọn</span>
              </Button>

              {/* Desktop & tablet secondary controls */}
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setShowProfileModal(true)}
                title="Hồ sơ Hộ kinh doanh & Sao lưu"
                className="hidden h-9 px-2.5 text-xs font-bold text-foreground sm:inline-flex"
              >
                <AppIcon name="tune" className="text-base" />
                <span className="hidden md:inline">Hồ sơ HKD</span>
              </Button>

              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => setShowMobileModal(true)}
                      className="hidden h-9 px-2.5 text-xs font-bold sm:inline-flex"
                    />
                  }
                >
                  <AppIcon name="smartphone" className="text-base" />
                  <span>Điện thoại / QR</span>
                </TooltipTrigger>
                <TooltipContent>Quét mã QR để mở Keiki trên điện thoại</TooltipContent>
              </Tooltip>

              <Button
                type="button"
                size="sm"
                variant={isDark ? 'default' : 'outline'}
                onClick={toggleTheme}
                aria-pressed={isDark}
                aria-label={isDark ? 'Chuyển sang giao diện Sáng' : 'Chuyển sang giao diện Tối'}
                title={isDark ? 'Chuyển sang chế độ Sáng' : 'Chuyển sang chế độ Tối'}
                className="hidden h-9 px-2.5 text-xs font-bold sm:inline-flex"
              >
                <AppIcon name={isDark ? 'sun' : 'moon'} className="text-base" />
                <span>{isDark ? 'Sáng' : 'Tối'}</span>
              </Button>

              {confirmLogout ? (
                <div className="hidden items-center gap-1 sm:inline-flex">
                  <Button
                    type="button"
                    size="sm"
                    variant="destructive-solid"
                    onClick={handleLogout}
                    className="h-9 px-2.5 text-xs font-bold"
                  >
                    Xác nhận thoát
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => setConfirmLogout(false)}
                    className="h-9 px-2 text-xs font-bold"
                  >
                    Hủy
                  </Button>
                </div>
              ) : (
                <Button
                  type="button"
                  size="sm"
                  variant="destructive"
                  onClick={() => setConfirmLogout(true)}
                  title="Đổi tài khoản / Đăng xuất"
                  className="hidden h-9 px-2.5 text-xs font-bold sm:inline-flex"
                >
                  <AppIcon name="logout" className="text-base" />
                  <span>Đăng xuất</span>
                </Button>
              )}
            </div>
          </div>

          {/* Desktop Navigation Bar with Sliding Spring Pill */}
          <nav
            aria-label="Điều hướng chính"
            className="mx-auto hidden max-w-7xl items-center justify-between border-t border-border px-4 lg:flex lg:py-2"
          >
            <div className="flex items-center gap-2">
              {(
                [
                  ['ledger', vi.tabs.ledger, 'menu_book', 0],
                  ['review', vi.tabs.review, 'fact_check', pendingCount],
                  ['report', vi.tabs.report, 'monitoring', 0],
                ] as const
              ).map(([key, label, icon, badge]) => {
                const isActive = activeTab === key || (activeTab === 'add' && key === 'ledger');
                return (
                  <button
                    key={key}
                    type="button"
                    aria-current={isActive ? 'page' : undefined}
                    onClick={() => setActiveTab(key as ActiveTab)}
                    className={`relative inline-flex h-10 cursor-pointer items-center gap-2 rounded-xl px-4 text-sm font-bold transition-colors ${
                      isActive
                        ? 'text-white'
                        : 'text-muted-foreground hover:bg-muted hover:text-foreground'
                    }`}
                  >
                    {isActive && (
                      <motion.span
                        layoutId="desktop-nav-active"
                        transition={{ type: 'spring', stiffness: 420, damping: 32 }}
                        className="absolute inset-0 rounded-xl bg-primary shadow-sm shadow-[#2E2396]/25"
                      />
                    )}
                    <span className="relative z-10 inline-flex items-center gap-2">
                      <AppIcon name={icon} className="text-lg" />
                      <span>{label}</span>
                      {badge > 0 && (
                        <Badge
                          variant="destructive"
                          className="ml-0.5 bg-destructive text-white"
                        >
                          {badge}
                        </Badge>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>

            {(activeTab === 'review' || activeTab === 'report') && (
              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setActiveTab('ledger')}
                className="font-bold text-brand-ink"
              >
                <AppIcon name="add_a_photo" className="text-base" />
                Thêm chứng từ mới
              </Button>
            )}
          </nav>
        </header>

        <AnimatePresence>
          {statusBanner && (
            <motion.div
              role="status"
              aria-live="polite"
              initial={{ opacity: 0, y: -12, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -10, scale: 0.98 }}
              transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              className="mx-auto mt-3 w-full max-w-7xl px-3 sm:px-4"
            >
              <div className="flex items-center gap-2 rounded-xl border border-emerald-ink/30 bg-emerald-50/95 px-3.5 py-2.5 text-xs font-bold text-emerald-ink shadow-xs backdrop-blur dark:bg-emerald-950/75">
                <AppIcon name="check_circle" className="text-base" />
                <span>{statusBanner}</span>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Main Content: 2-column live capture + ledger on Sổ kế toán; full 12-column on Review & Report */}
        <main className="mx-auto w-full max-w-7xl flex-1 px-3 py-4 sm:px-4 sm:py-5">
          <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
            <div
              className={`min-w-0 ${
                activeTab === 'add'
                  ? 'block lg:col-span-5'
                  : activeTab === 'ledger'
                    ? 'hidden lg:col-span-5 lg:block'
                    : 'hidden'
              }`}
            >
              <AddPage
                quota={settingsStatus?.quota}
                geminiConfigured={settingsStatus?.gemini_configured}
                onTransactionCreated={() => loadData()}
                onOpenReviewTab={() => setActiveTab('review')}
                onOpenLedgerTab={() => setActiveTab('ledger')}
              />
            </div>

            <div
              className={`min-w-0 ${
                activeTab === 'add'
                  ? 'hidden lg:col-span-7 lg:block'
                  : activeTab === 'ledger'
                    ? 'block lg:col-span-7'
                    : 'block lg:col-span-12'
              }`}
            >
              <AnimatePresence mode="wait">
                <motion.div
                  key={activeTab === 'add' ? 'ledger' : activeTab}
                  initial={{ opacity: 0, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  exit={{ opacity: 0, y: -8 }}
                  transition={{ duration: 0.2, ease: [0.16, 1, 0.3, 1] }}
                >
                  {(activeTab === 'ledger' || activeTab === 'add') && (
                    <LedgerPage
                      transactions={transactions}
                      month={activeMonth}
                      onMonthChange={setActiveMonth}
                      onRefresh={loadData}
                      onSelectReviewItem={() => setActiveTab('review')}
                    />
                  )}
                  {activeTab === 'review' && (
                    <Suspense fallback={<ViewFallback />}>
                      <ReviewPage allTransactions={transactions} onUpdated={loadData} />
                    </Suspense>
                  )}
                  {activeTab === 'report' && (
                    <Suspense fallback={<ViewFallback />}>
                      <ReportPage month={activeMonth} onMonthChange={setActiveMonth} />
                    </Suspense>
                  )}
                </motion.div>
              </AnimatePresence>
            </div>
          </div>
        </main>

        {/* Legal Footer */}
        <footer className="mx-auto max-w-7xl px-4 py-4 text-center text-xs text-muted-foreground">
          {vi.legalFooter}
        </footer>

        {/* Mobile Bottom Tab Bar */}
        <nav
          aria-label="Điều hướng chính trên điện thoại"
          className="fixed right-0 bottom-0 left-0 z-40 grid w-full grid-cols-4 border-t border-border bg-card pb-safe lg:hidden"
        >
          {(
            [
              ['add', 'Thêm mới', 'add_a_photo', 0],
              ['ledger', 'Sổ kế toán', 'menu_book', 0],
              ['review', 'Cần hỏi', 'fact_check', pendingCount],
              ['report', 'Báo cáo', 'monitoring', 0],
            ] as const
          ).map(([key, label, icon, badge]) => {
            const isMobileActive = activeTab === key;
            return (
              <button
                key={key}
                type="button"
                aria-current={isMobileActive ? 'page' : undefined}
                onClick={() => setActiveTab(key as ActiveTab)}
                className={`relative flex min-h-12 min-w-0 cursor-pointer flex-col items-center justify-center overflow-hidden px-1 py-2 text-xs font-bold transition ${
                  isMobileActive
                    ? 'bg-accent/70 text-brand-ink'
                    : 'text-muted-foreground hover:text-foreground'
                }`}
              >
                <AppIcon name={icon} className="text-xl" />
                <span className="mt-0.5 max-w-full truncate text-[11px] leading-tight">{label}</span>
                {isMobileActive && (
                  <motion.span
                    layoutId="mobile-nav-indicator"
                    transition={{ type: 'spring', stiffness: 450, damping: 32 }}
                    className="absolute top-0 right-3 left-3 h-[3px] rounded-b-full bg-primary"
                  />
                )}
                {badge > 0 && (
                  <span className="absolute top-1 right-1.5 min-w-4 rounded-full bg-destructive px-1 py-0 text-center text-[10px] leading-4 font-extrabold text-white">
                    {badge}
                  </span>
                )}
              </button>
            );
          })}
        </nav>

        {/* Mobile Quick Options Sheet */}
        <Dialog open={showMobileMenu} onOpenChange={setShowMobileMenu}>
          <DialogContent className="p-5 sm:max-w-sm">
            <DialogHeader className="border-b border-border pb-3">
              <DialogTitle className="text-base font-bold text-foreground">
                Cài đặt &amp; Tài khoản
              </DialogTitle>
              <DialogDescription className="text-xs text-muted-foreground">
                {hh?.name || 'Hộ kinh doanh cá thể'}
              </DialogDescription>
            </DialogHeader>
            <div className="space-y-2.5">
              <Button
                type="button"
                variant="outline"
                className="h-11 w-full justify-start gap-2.5 text-sm font-semibold"
                onClick={() => {
                  setShowMobileMenu(false);
                  setShowProfileModal(true);
                }}
              >
                <AppIcon name="tune" className="text-lg text-brand-ink" />
                Hồ sơ HKD, Telegram &amp; Sao lưu JSON
              </Button>
              <Button
                type="button"
                variant="outline"
                className="h-11 w-full justify-start gap-2.5 text-sm font-semibold"
                onClick={() => {
                  setShowMobileMenu(false);
                  setShowMobileModal(true);
                }}
              >
                <AppIcon name="smartphone" className="text-lg text-brand-ink" />
                Mở trên Điện thoại khác (Mã QR)
              </Button>
              <Button
                type="button"
                variant="outline"
                aria-pressed={isDark}
                className="h-11 w-full justify-start gap-2.5 text-sm font-semibold"
                onClick={toggleTheme}
              >
                <AppIcon name={isDark ? 'sun' : 'moon'} className="text-lg text-brand-ink" />
                {isDark ? 'Đang bật chế độ Tối (Đổi sang Sáng)' : 'Đang bật chế độ Sáng (Đổi sang Tối)'}
              </Button>
              {confirmLogout ? (
                <div className="flex gap-2 pt-2">
                  <Button
                    type="button"
                    variant="destructive-solid"
                    className="h-11 flex-1 font-bold"
                    onClick={handleLogout}
                  >
                    Xác nhận đăng xuất
                  </Button>
                  <Button
                    type="button"
                    variant="outline"
                    className="h-11 px-4 font-semibold"
                    onClick={() => setConfirmLogout(false)}
                  >
                    Hủy
                  </Button>
                </div>
              ) : (
                <Button
                  type="button"
                  variant="destructive"
                  className="mt-2 h-11 w-full justify-start gap-2.5 font-bold"
                  onClick={() => setConfirmLogout(true)}
                >
                  <AppIcon name="logout" className="text-lg" />
                  Đăng xuất khỏi tài khoản
                </Button>
              )}
            </div>
          </DialogContent>
        </Dialog>
      </div>
    </TooltipProvider>
  );

  return (
    <MotionConfig reducedMotion="user">
      {content}

      {/* Mobile Connect & QR Code Modal */}
      {showMobileModal && (
        <Suspense fallback={null}>
          <MobileConnectModal
            open={showMobileModal}
            onClose={() => setShowMobileModal(false)}
            lanUrls={lanUrls}
          />
        </Suspense>
      )}

      {/* AI Accounting Copilot Modal — mounted only while authenticated and keyed per household */}
      {isLoggedIn && (
        <Suspense fallback={null}>
          <AgentCopilotModal
            key={hh?.id || 'anon'}
            open={showAgentModal}
            onOpenChange={setShowAgentModal}
            month={activeMonth}
            onDataChanged={() => void loadData()}
          />
        </Suspense>
      )}

      {/* Household Profile & Data Portability Modal */}
      {isLoggedIn && (
        <Suspense fallback={null}>
          <HouseholdProfileModal
            key={hh?.id || 'anon'}
            open={showProfileModal}
            onOpenChange={setShowProfileModal}
            household={hh}
            quota={settingsStatus?.quota}
            onSaved={() => void loadData()}
          />
        </Suspense>
      )}
    </MotionConfig>
  );
}

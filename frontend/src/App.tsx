import { lazy, Suspense, useCallback, useEffect, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { Badge } from '@/components/ui/badge';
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
import { getLocalMonthIso } from './utils/money';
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

function readInitialHash(): { unauthView: 'landing' | 'login'; activeTab: ActiveTab } {
  if (typeof window === 'undefined') return { unauthView: 'landing', activeTab: 'ledger' };
  const h = window.location.hash.replace(/^#/, '').toLowerCase();
  if (h === 'login' || h === 'register') return { unauthView: 'login', activeTab: 'ledger' };
  if (h === 'add' || h === 'ledger' || h === 'review' || h === 'report') {
    return { unauthView: 'landing', activeTab: h as ActiveTab };
  }
  return { unauthView: 'landing', activeTab: 'ledger' };
}

export function App() {
  const initialHash = readInitialHash();
  const [isLoggedIn, setIsLoggedIn] = useState<boolean>(false);
  const [unauthView, setUnauthView] = useState<'landing' | 'login'>(initialHash.unauthView);
  const [authInitialMode, setAuthInitialMode] = useState<'login' | 'register'>('login');
  const [activeTab, setActiveTabState] = useState<ActiveTab>(initialHash.activeTab);
  const [transactions, setTransactions] = useState<Transaction[]>([]);
  const [settingsStatus, setSettingsStatus] = useState<SettingsStatus | null>(null);
  const { isDark, toggleTheme, largeText, toggleLargeText } = useTheme();
  const [showApiModal, setShowApiModal] = useState(false);
  const [showMobileModal, setShowMobileModal] = useState(false);
  const [showAgentModal, setShowAgentModal] = useState(false);
  const [showProfileModal, setShowProfileModal] = useState(false);
  const [mobilePreview, setMobilePreview] = useState(false);
  const [avatarError, setAvatarError] = useState(false);
  const [statusBanner, setStatusBanner] = useState<string | null>(null);
  const [activeMonth, setActiveMonth] = useState(() => getLocalMonthIso());
  const [apiKeyInput, setApiKeyInput] = useState('');
  const [apiModelInput, setApiModelInput] = useState('gemini-3.1-flash-lite');
  const [apiBusy, setApiBusy] = useState(false);
  const [apiError, setApiError] = useState<string | null>(null);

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

  const navigateUnauthView = useCallback((nextView: 'landing' | 'login') => {
    setUnauthView(nextView);
    if (typeof window !== 'undefined') {
      const targetHash = nextView === 'login' ? '#login' : '#landing';
      if (window.location.hash !== targetHash) {
        try {
          window.history.pushState(null, '', targetHash);
        } catch {
          // ignore
        }
      }
    }
  }, []);

  useEffect(() => {
    const onPopState = () => {
      const h = window.location.hash.replace(/^#/, '').toLowerCase();
      if (!isLoggedIn) {
        setUnauthView(h === 'login' || h === 'register' ? 'login' : 'landing');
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
      if (stRes.gemini_model) {
        setApiModelInput(stRes.gemini_model);
      }
      if (stRes.authenticated || forceFetchTransactions) {
        setIsLoggedIn(true);
        const txRes = await api.listTransactions();
        setTransactions(txRes.items);
        return txRes.items;
      }
    } catch {
      // ignore initial fetch error
    }
    return null;
  }, []);

  useEffect(() => {
    const onUnauthorized = () => {
      if (!isLoggedIn) return;
      stopSpeakingVietnamese();
      setIsLoggedIn(false);
      setSettingsStatus(null);
      setTransactions([]);
      setApiKeyInput('');
      setShowAgentModal(false);
      setShowProfileModal(false);
      setShowApiModal(false);
      navigateUnauthView('login');
      setStatusBanner('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
    };
    window.addEventListener('keiki:unauthorized', onUnauthorized);
    return () => window.removeEventListener('keiki:unauthorized', onUnauthorized);
  }, [isLoggedIn, navigateUnauthView]);

  const handleSaveApiKey = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!apiKeyInput.trim()) return;
    setApiBusy(true);
    setApiError(null);
    try {
      const res = await api.updateApiKey(apiKeyInput.trim(), apiModelInput);
      setApiKeyInput('');
      setShowApiModal(false);
      setStatusBanner(res.message || 'Đã lưu khóa Google Gemini API thành công!');
      await loadData();
      setTimeout(() => setStatusBanner(null), 4000);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : 'Không thể lưu khóa Gemini API.');
    } finally {
      setApiBusy(false);
    }
  };

  const handleClearApiKey = async () => {
    setApiBusy(true);
    setApiError(null);
    try {
      const res = await api.clearApiKey();
      setShowApiModal(false);
      setStatusBanner(res.message || 'Đã xóa khóa Gemini API khỏi bộ nhớ phiên.');
      await loadData();
      setTimeout(() => setStatusBanner(null), 4000);
    } catch (err) {
      setApiError(err instanceof Error ? err.message : 'Không thể xóa khóa Gemini API.');
    } finally {
      setApiBusy(false);
    }
  };

  useEffect(() => {
    loadData();
  }, [loadData]);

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
    setTimeout(() => setStatusBanner(null), 4000);
  };

  const handleLogout = async () => {
    stopSpeakingVietnamese();
    try {
      await api.logout();
    } catch {
      // ignore logout error
    }
    setIsLoggedIn(false);
    navigateUnauthView('landing');
    setSettingsStatus(null);
    setTransactions([]);
    setApiKeyInput('');
    setShowAgentModal(false);
    setShowProfileModal(false);
    setShowApiModal(false);
  };

  const hh = settingsStatus?.household;

  const content = !isLoggedIn ? (
    <Suspense fallback={<ViewFallback />}>
      {unauthView === 'landing' ? (
        <LandingPage
          isDark={isDark}
          onToggleTheme={toggleTheme}
          largeText={largeText}
          onToggleLargeText={toggleLargeText}
          onOpenMobileModal={() => setShowMobileModal(true)}
          onNavigateLogin={(mode = 'login') => {
            setAuthInitialMode(mode);
            navigateUnauthView('login');
            window.scrollTo({ top: 0, behavior: 'smooth' });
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
            window.scrollTo({ top: 0, behavior: 'smooth' });
          }}
          initialMode={authInitialMode}
          onLoginSuccess={handleLoginSuccess}
        />
      )}
    </Suspense>
  ) : (
    <TooltipProvider>
      <div
        className={`flex min-h-screen flex-col overflow-x-hidden bg-background text-foreground ${
          mobilePreview ? 'pb-24' : 'pb-24 lg:pb-8'
        }`}
      >
        {/* Top Header */}
        <header className="sticky top-0 z-30 border-b border-border bg-card/95 backdrop-blur">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2 px-3 py-2.5 sm:px-4 sm:py-3">
            <div className="flex w-full min-w-0 items-center gap-2.5 sm:w-auto sm:flex-1">
              {hh?.picture && !avatarError ? (
                <img
                  src={hh.picture}
                  alt={hh.owner || 'Avatar'}
                  referrerPolicy="no-referrer"
                  onError={() => setAvatarError(true)}
                  className="h-10 w-10 shrink-0 rounded-xl border border-[#2E2396] object-cover shadow-xs sm:h-11 sm:w-11 dark:border-indigo-400"
                />
              ) : (
                <KeikiMark className="h-10 w-10 shrink-0 sm:h-11 sm:w-11" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-1.5">
                  <h1 className="font-heading truncate text-base font-extrabold tracking-tight text-[#2E2396] sm:text-xl dark:text-indigo-300">
                    {vi.appName}
                  </h1>
                  <Badge variant="secondary" className="max-w-[140px] truncate text-[#2E2396] sm:max-w-none dark:text-indigo-300">
                    {hh?.owner || 'Chủ hộ kinh doanh'}
                  </Badge>
                  {hh?.email && !mobilePreview && (
                    <Badge
                      variant="outline"
                      className="hidden max-w-[180px] truncate text-[#1D4ED8] xl:inline-flex dark:text-sky-300"
                    >
                      G {hh.email}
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
                title="Hỏi Keiki AI Agent (Function Calling)"
                className="h-9 px-2.5 text-xs font-bold text-[#2E2396] dark:text-indigo-300"
              >
                <AppIcon name="psychology" className="text-base" />
                <span className={mobilePreview ? 'hidden' : 'hidden sm:inline'}>Hỏi AI</span>
              </Button>

              <Button
                type="button"
                size="sm"
                variant="outline"
                onClick={() => setShowProfileModal(true)}
                title="Hồ sơ Hộ kinh doanh & Sao lưu"
                className="h-9 px-2.5 text-xs font-bold text-foreground"
              >
                <AppIcon name="tune" className="text-base" />
                <span className={mobilePreview ? 'hidden' : 'hidden md:inline'}>Hồ sơ HKD</span>
              </Button>

              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      type="button"
                      size="sm"
                      onClick={() => setShowMobileModal(true)}
                      className="h-9 px-2.5 text-xs font-bold"
                    />
                  }
                >
                  <AppIcon name="smartphone" className="text-base" />
                  <span className={mobilePreview ? 'hidden' : 'hidden sm:inline'}>
                    Điện thoại / QR
                  </span>
                </TooltipTrigger>
                <TooltipContent>Mở trên Điện thoại (Mã QR &amp; Khung di động 390px)</TooltipContent>
              </Tooltip>

              <Tooltip>
                <TooltipTrigger
                  render={
                    <Button
                      type="button"
                      size="sm"
                      variant={settingsStatus?.gemini_configured ? 'outline' : 'secondary'}
                      onClick={() => setShowApiModal(true)}
                      className={`h-9 px-2.5 text-xs font-bold ${
                        settingsStatus?.gemini_configured
                          ? 'border-[#0B6E54]/35 bg-emerald-50 text-[#0B6E54] dark:border-emerald-500/35 dark:bg-emerald-950/60 dark:text-emerald-300'
                          : 'text-[#2E2396] dark:text-indigo-300'
                      }`}
                    />
                  }
                >
                  <AppIcon name="key" className="text-base" />
                  <span className={mobilePreview ? 'hidden' : 'hidden md:inline'}>
                    {settingsStatus?.gemini_configured
                      ? `Gemini (${settingsStatus.gemini_model})`
                      : 'Gemini API'}
                  </span>
                </TooltipTrigger>
                <TooltipContent>Cấu hình khóa Google Gemini API</TooltipContent>
              </Tooltip>

              <Button
                type="button"
                size="sm"
                variant={isDark ? 'default' : 'outline'}
                onClick={toggleTheme}
                aria-pressed={isDark}
                aria-label={isDark ? 'Chuyển sang giao diện Sáng' : 'Chuyển sang giao diện Tối'}
                title={isDark ? 'Chuyển sang chế độ Sáng' : 'Chuyển sang chế độ Tối'}
                className="h-9 px-2.5 text-xs font-bold"
              >
                <AppIcon name={isDark ? 'sun' : 'moon'} className="text-base" />
                <span className={mobilePreview ? 'hidden' : 'hidden sm:inline'}>
                  {isDark ? 'Sáng' : 'Tối'}
                </span>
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
                <span className={mobilePreview ? 'hidden' : 'hidden sm:inline'}>
                  {vi.actions.largeText}
                </span>
              </Button>

              <Button
                type="button"
                size="sm"
                variant="destructive"
                onClick={handleLogout}
                title="Đổi tài khoản / Đăng xuất"
                className="h-9 px-2.5 text-xs font-bold"
              >
                <AppIcon name="logout" className="text-base" />
                <span className={mobilePreview ? 'hidden' : 'hidden sm:inline'}>Đăng xuất</span>
              </Button>
            </div>
          </div>

          {/* Desktop Navigation Bar with Sliding Spring Pill */}
          {!mobilePreview && (
            <div className="mx-auto hidden max-w-7xl border-t border-border px-4 lg:flex lg:gap-2 lg:py-2">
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
                        className="absolute inset-0 rounded-xl bg-[#2E2396] shadow-sm shadow-[#2E2396]/25 dark:bg-indigo-600"
                      />
                    )}
                    <span className="relative z-10 inline-flex items-center gap-2">
                      <AppIcon name={icon} className="text-lg" />
                      <span>{label}</span>
                      {badge > 0 && (
                        <Badge
                          variant="destructive"
                          className="ml-0.5 bg-[#B91C1C] text-white dark:bg-red-600 dark:text-white"
                        >
                          {badge}
                        </Badge>
                      )}
                    </span>
                  </button>
                );
              })}
            </div>
          )}
        </header>

        <AnimatePresence>
          {statusBanner && (
            <motion.div
              initial={{ opacity: 0, y: -12, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -10, scale: 0.98 }}
              transition={{ type: 'spring', stiffness: 400, damping: 30 }}
              className="mx-auto mt-3 w-full max-w-7xl px-3 sm:px-4"
            >
              <div className="flex items-center gap-2 rounded-xl border border-[#0B6E54]/30 bg-emerald-50/95 px-3.5 py-2.5 text-xs font-bold text-[#0B6E54] shadow-xs backdrop-blur dark:border-emerald-500/35 dark:bg-emerald-950/75 dark:text-emerald-300">
                <AppIcon name="check_circle" className="text-base" />
                <span>{statusBanner}</span>
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Main Content */}
        <main className="mx-auto w-full max-w-7xl flex-1 px-3 py-4 sm:px-4 sm:py-5">
          {mobilePreview ? (
            <AnimatePresence mode="wait">
              <motion.div
                key={`mobile-${activeTab}`}
                initial={{ opacity: 0, y: 10 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -8 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                className="space-y-4"
              >
                {activeTab === 'add' && (
                  <AddPage
                    onTransactionCreated={() => loadData()}
                    onOpenReviewTab={() => setActiveTab('review')}
                    onOpenLedgerTab={() => setActiveTab('ledger')}
                  />
                )}
                {activeTab === 'ledger' && (
                  <LedgerPage
                    transactions={transactions}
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
          ) : (
            <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
              <div
                className={`min-w-0 lg:col-span-5 ${
                  activeTab === 'add' ? 'block' : 'hidden lg:block'
                }`}
              >
                <AddPage
                  onTransactionCreated={() => loadData()}
                  onOpenReviewTab={() => setActiveTab('review')}
                  onOpenLedgerTab={() => setActiveTab('ledger')}
                />
              </div>

              <div
                className={`min-w-0 lg:col-span-7 ${
                  activeTab === 'add' ? 'hidden lg:block' : 'block'
                }`}
              >
                <AnimatePresence mode="wait">
                  <motion.div
                    key={activeTab === 'add' ? 'ledger' : activeTab}
                    initial={{ opacity: 0, y: 10 }}
                    animate={{ opacity: 1, y: 0 }}
                    exit={{ opacity: 0, y: -8 }}
                    transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
                  >
                    {(activeTab === 'ledger' || activeTab === 'add') && (
                      <LedgerPage
                        transactions={transactions}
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
          )}
        </main>

        {/* Legal Footer */}
        <footer className="mx-auto max-w-7xl px-4 py-4 text-center text-xs text-muted-foreground">
          {vi.legalFooter}
        </footer>

        {/* Mobile Bottom Tab Bar */}
        <nav
          aria-label="Điều hướng chính trên điện thoại"
          className={`${
            mobilePreview
              ? 'sticky right-0 bottom-0 left-0 z-40 grid w-full grid-cols-4 border-t border-border bg-card pb-safe'
              : 'fixed right-0 bottom-0 left-0 z-40 grid w-full grid-cols-4 border-t border-border bg-card pb-safe lg:hidden'
          }`}
        >
          {(
            [
              ['add', 'Thêm mới', 'add_a_photo', 0],
              ['ledger', 'Sổ kế toán', 'menu_book', 0],
              ['review', 'Cần hỏi lại', 'fact_check', pendingCount],
              ['report', 'Báo cáo', 'monitoring', 0],
            ] as const
          ).map(([key, label, icon, badge]) => (
            <button
              key={key}
              type="button"
              onClick={() => setActiveTab(key as ActiveTab)}
              className={`relative flex min-w-0 cursor-pointer flex-col items-center justify-center overflow-hidden px-1 py-2.5 text-xs font-bold transition ${
                activeTab === key
                  ? 'bg-[#E8ECF6]/60 text-[#2E2396] dark:bg-indigo-950/60 dark:text-indigo-300'
                  : 'text-muted-foreground hover:text-foreground'
              }`}
            >
              <AppIcon name={icon} className="text-xl" />
              <span className="mt-1 max-w-full truncate text-xs">{label}</span>
              {activeTab === key && (
                <motion.span
                  layoutId="mobile-nav-indicator"
                  transition={{ type: 'spring', stiffness: 450, damping: 32 }}
                  className="absolute top-0 right-3 left-3 h-[3px] rounded-b-full bg-[#2E2396] dark:bg-indigo-400"
                />
              )}
              {badge > 0 && (
                <span className="absolute top-1.5 right-3 rounded-full bg-[#B91C1C] px-1.5 py-0.5 text-xs font-extrabold text-white">
                  {badge}
                </span>
              )}
            </button>
          ))}
        </nav>
      </div>
    </TooltipProvider>
  );

  return (
    <>
      {mobilePreview ? (
        <div className="flex min-h-screen flex-col items-center bg-slate-900 px-2 py-4">
          <div className="mb-3 flex w-full max-w-[420px] flex-wrap items-center justify-between gap-3 rounded-2xl bg-slate-800 px-4 py-2.5 text-xs text-white shadow">
            <span className="flex items-center gap-1.5 font-bold">
              <AppIcon name="smartphone" className="text-base text-emerald-400" />
              Chế độ Khung Điện thoại (390px)
            </span>
            <div className="flex items-center gap-2">
              <Button
                type="button"
                size="sm"
                onClick={() => setShowMobileModal(true)}
                className="h-7 px-2.5 text-xs"
              >
                Mã QR
              </Button>
              <Button
                type="button"
                size="sm"
                variant="destructive-solid"
                onClick={() => setMobilePreview(false)}
                className="h-7 px-2.5 text-xs"
              >
                Thoát khung ĐT
              </Button>
            </div>
          </div>

          <div className="mobile-preview-frame w-full max-w-[412px] overflow-hidden rounded-[38px] border-[8px] border-slate-800 bg-background shadow-2xl">
            <div className="flex items-center justify-center bg-slate-800 py-1.5">
              <div className="h-1.5 w-16 rounded-full bg-slate-600" />
            </div>
            <div className="max-h-[820px] overflow-y-auto">{content}</div>
          </div>
        </div>
      ) : (
        content
      )}

      {/* Mobile Connect & QR Code Modal */}
      {showMobileModal && (
        <Suspense fallback={null}>
          <MobileConnectModal
            open={showMobileModal}
            onClose={() => setShowMobileModal(false)}
            lanUrls={lanUrls}
            mobilePreview={mobilePreview}
            onToggleMobilePreview={() => {
              setMobilePreview((v) => {
                const next = !v;
                if (next) setActiveTab('add');
                return next;
              });
            }}
          />
        </Suspense>
      )}

      {/* AI Agent Copilot (Function Calling) Modal — mounted only while authenticated and keyed per household */}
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
            onSaved={() => void loadData()}
          />
        </Suspense>
      )}

      {/* Google Gemini API Key Configuration Modal */}
      <Dialog open={showApiModal} onOpenChange={setShowApiModal}>
        <DialogContent className="p-0 sm:max-w-md">
          <DialogHeader className="border-b border-border bg-muted/60 px-5 py-4">
            <div className="flex items-center gap-2 pr-6">
              <AppIcon name="auto_awesome" className="text-[#2E2396] dark:text-indigo-400" />
              <div>
                <DialogTitle className="font-bold text-foreground">
                  Kết nối Google Gemini API
                </DialogTitle>
                <DialogDescription className="mt-0.5 text-xs text-muted-foreground">
                  Chạy mô hình đa phương thức <code>google-genai</code>.
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>

          {settingsStatus &&
          settingsStatus.gemini_configured &&
          typeof window !== 'undefined' &&
          window.location.hostname !== 'localhost' &&
          window.location.hostname !== '127.0.0.1' ? (
            <div className="space-y-4 p-5">
              <div className="rounded-xl border border-[#0B6E54]/30 bg-emerald-50/80 p-3.5 text-xs leading-relaxed text-[#0B6E54] dark:border-emerald-500/35 dark:bg-emerald-950/50 dark:text-emerald-300">
                <strong>Đã kết nối bảo mật:</strong> Hệ thống đang sử dụng mô hình{' '}
                <code>{settingsStatus.gemini_model}</code> được cấu hình an toàn từ máy chủ
                (Google Cloud Secret Manager / biến môi trường).
              </div>
              <DialogFooter>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => setShowApiModal(false)}
                >
                  Đóng
                </Button>
              </DialogFooter>
            </div>
          ) : (
            <form onSubmit={handleSaveApiKey} className="space-y-4 p-5">
              {settingsStatus?.gemini_configured && (
                <div className="rounded-xl border border-[#0B6E54]/30 bg-emerald-50/80 p-3 text-xs leading-relaxed text-[#0B6E54] dark:border-emerald-500/35 dark:bg-emerald-950/50 dark:text-emerald-300">
                  <strong>Đang hoạt động:</strong> Đã cấu hình khóa Google Gemini API với mô hình{' '}
                  <code>{settingsStatus.gemini_model}</code>.
                </div>
              )}

              <div>
                <label className="block text-xs font-bold text-foreground">
                  Khóa GEMINI_API_KEY (từ Google AI Studio / Google Cloud)
                </label>
                <Input
                  type="password"
                  value={apiKeyInput}
                  onChange={(e) => setApiKeyInput(e.target.value)}
                  placeholder="AIzaSy... hoặc AQ..."
                  required
                  className="mt-1 font-mono text-xs"
                />
              </div>

              <div>
                <label className="block text-xs font-bold text-foreground">
                  Mô hình Gemini sử dụng
                </label>
                <select
                  value={apiModelInput}
                  onChange={(e) => setApiModelInput(e.target.value)}
                  className="mt-1 h-10 w-full rounded-xl border border-border bg-background px-3 font-mono text-xs font-semibold text-foreground"
                >
                  <option value="gemini-3.1-flash-lite">gemini-3.1-flash-lite (Nhanh &amp; Tối ưu)</option>
                  <option value="gemini-2.5-flash">gemini-2.5-flash</option>
                  <option value="gemini-2.0-flash">gemini-2.0-flash</option>
                </select>
              </div>

              {apiError && (
                <div className="rounded-xl bg-red-50 px-3.5 py-2.5 text-xs font-medium text-[#B91C1C] dark:bg-red-950/50 dark:text-red-300">
                  {apiError}
                </div>
              )}

              <DialogFooter className="flex flex-wrap justify-between gap-2">
                {settingsStatus?.gemini_configured && (
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    disabled={apiBusy}
                    onClick={handleClearApiKey}
                    className="border-red-200 text-xs font-bold text-[#B91C1C] hover:bg-red-50 dark:border-red-500/35 dark:text-red-300 dark:hover:bg-red-950/60"
                  >
                    Xóa khóa khỏi phiên
                  </Button>
                )}
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setShowApiModal(false)}
                  >
                    Đóng
                  </Button>
                  <Button type="submit" size="sm" disabled={apiBusy || !apiKeyInput.trim()}>
                    Lưu cấu hình Gemini
                  </Button>
                </div>
              </DialogFooter>
            </form>
          )}
        </DialogContent>
      </Dialog>
    </>
  );
}

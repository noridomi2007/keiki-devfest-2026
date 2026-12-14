import { useRef, useState, useEffect, type PointerEvent as ReactPointerEvent } from 'react';
import {
  AnimatePresence,
  MotionConfig,
  motion,
  useMotionValue,
  useReducedMotion,
  useScroll,
  useSpring,
  useTransform,
} from 'motion/react';
import { AppIcon, type IconName } from '@/components/AppIcon';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from '@/components/ui/table';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import type { HouseholdLoginPayload } from '../api/endpoints';
import { AuditWorkbench } from '../components/AuditWorkbench';
import { AuthPanel } from '../components/AuthPanel';
import { FloatingNavPill } from '../components/FloatingNavPill';
import { HeroShaderCanvas } from '../components/HeroShaderCanvas';
import { KeikiMark } from '../components/KeikiMark';
import { OdometerNumber } from '../components/OdometerNumber';
import {
  MaskedLine,
  ScrollProgressBar,
  ScrollReveal,
} from '../components/ScrollChoreography';
import { Stamp } from '../components/Stamp';
import { StepwiseTransform } from '../components/StepwiseTransform';
import { useAnimatedNumber, useReveal } from '../hooks/useRevealAndCounter';
import { vi } from '../i18n/vi';

interface LandingPageProps {
  isDark: boolean;
  onToggleTheme: () => void;
  largeText: boolean;
  onToggleLargeText: () => void;
  onOpenMobileModal: () => void;
  onNavigateLogin: (mode?: 'login' | 'register') => void;
  onLoginSuccess: (payload: HouseholdLoginPayload, welcomeMsg: string) => void;
}

type SheetKey = 'S2a-HKD' | 'S2d-HKD' | 'S2c-HKD' | 'VAY-VON';

interface SheetSpec {
  code: SheetKey;
  title: string;
  subtitle: string;
  columns: string[];
  rows: string[][];
  summary: string;
}

const SHEET_SPECS: SheetSpec[] = [
  {
    code: 'S2a-HKD',
    title: 'Sổ chi tiết Doanh thu bán hàng hóa, dịch vụ',
    subtitle: 'Chia sẵn tiền bán hàng theo đúng 5 nhóm ngành thuế suất GTGT + TNCN (1,5% – 10%).',
    columns: ['Ngày chứng từ', 'Diễn giải giao dịch', 'Nhóm ngành', 'Thuế suất', 'Thành tiền VND'],
    rows: [
      ['12/11/2026', 'Bán lẻ tại quầy (20 tô mì Quảng + 12 trà đá)', 'Nhóm 2: Dịch vụ ăn uống', '4.5%', '+820.000 đ'],
      ['11/11/2026', 'Hợp đồng thiết kế in ấn (Chuyển khoản)', 'Nhóm 2: Dịch vụ không bao thầu NVL', '7.0%', '+4.200.000 đ'],
      ['10/11/2026', 'Xuất bán sỉ cà phê hạt đóng gói', 'Nhóm 1: Phân phối cung cấp hàng hóa', '1.5%', '+3.650.000 đ'],
    ],
    summary: 'Cộng doanh thu kỳ này: 8.670.000 đ • Thuế tạm tính khớp từng nhóm hàng',
  },
  {
    code: 'S2d-HKD',
    title: 'Sổ chi tiết Vật liệu, dụng cụ, sản phẩm, hàng hóa',
    subtitle: 'Theo dõi nhập-xuất-tồn từng món hàng và nhắc ngay khi giá bỗng cao hơn 30% so với những lần trước.',
    columns: ['Ngày nhập', 'Nhà cung cấp & Mặt hàng', 'Số lượng', 'Đơn giá', 'Kiểm tra giá'],
    rows: [
      ['12/11/2026', 'Cà phê rang xay Minh Phát', '5 kg', '180.000 đ', 'Bằng giá tháng trước (0%)'],
      ['09/11/2026', 'Bao bì giấy kraft 250g', '500 cái', '2.100 đ', 'Khớp giá cũ (-2%)'],
      ['08/11/2026', 'Sữa đặc nguyên kem thùng 48', '2 thùng', '960.000 đ', 'Đã đính kèm ảnh gốc'],
    ],
    summary: 'Đối chiếu hóa đơn giấy với ảnh chuyển khoản VietQR để không ghi trùng tiền nhập hàng',
  },
  {
    code: 'S2c-HKD',
    title: 'Sổ chi tiết Doanh thu & Chi phí sản xuất, kinh doanh',
    subtitle: 'Ghi gọn tiền điện nước, thuê mặt bằng, giao hàng và chi phí vận hành quán mỗi tháng.',
    columns: ['Ngày chi', 'Nội dung chi phí', 'Thanh toán', 'Chứng từ gốc', 'Số tiền VND'],
    rows: [
      ['10/11/2026', 'Tiền điện, nước & Internet cửa hàng T11', 'Chuyển khoản', 'Ảnh hóa đơn EVN', '-1.250.000 đ'],
      ['05/11/2026', 'Thuê mặt bằng kinh doanh tháng 11/2026', 'Chuyển khoản', 'Biên lai VietQR', '-8.500.000 đ'],
      ['03/11/2026', 'Phí giao hàng nội thành đơn sỉ', 'Tiền mặt', 'Ghi âm + Phiếu thu', '-185.000 đ'],
    ],
    summary: 'Tất cả nội dung xuất Excel đều được làm sạch để bảng tính không bị lỗi định dạng',
  },
  {
    code: 'VAY-VON',
    title: 'Bảng tổng hợp chứng từ minh bạch vay vốn ngân hàng',
    subtitle: 'Tổng hợp tỷ lệ khoản thu chi có ảnh hóa đơn hoặc sao kê đi kèm để ngân hàng dễ thẩm định hạn mức.',
    columns: ['Chỉ tiêu đánh giá', 'Giá trị ghi nhận', 'Tỷ lệ xác thực', 'Ý nghĩa với ngân hàng'],
    rows: [
      ['Khoản thu chi có ảnh / ghi âm gốc', '42 / 44 khoản', '95%', 'Chứng minh quán bán thật, thu thật'],
      ['Khoản đã ghép hóa đơn + VietQR', '18 khoản', '100% khớp mã FT', 'Không khai trùng chi phí'],
      ['Tiền lời thực sau chi phí & thuế', 'Vận hành ổn định', 'Khớp sao kê', 'Căn cứ xét hạn mức vay ưu đãi'],
    ],
    summary: 'Tải về trọn bộ file sổ kế toán .xlsx kèm gói .zip lưu ảnh gốc từng hóa đơn',
  },
];

const HERO_PARSE_FEED = [
  { raw: '"Sáng ni bán 20 tô mì Quảng tiền mặt"', sheet: 'S2a-HKD', result: '+700.000 đ' },
  { raw: '"Nhập 5kg cà phê hạt Minh Phát 180k/kg"', sheet: 'S2d-HKD', result: '-900.000 đ' },
  { raw: '"Chuyển khoản tiền điện EVN tháng 11"', sheet: 'S2c-HKD', result: '-1.250.000 đ' },
];

const FLOATING_NAV_ITEMS = [
  { id: 'hanh-trinh', label: 'Hành trình' },
  { id: 'thu-nghiem', label: 'Thử bắt lỗi' },
  { id: 'quy-trinh', label: 'Cách hoạt động' },
  { id: 'bo-so-ke-toan', label: 'Bộ sổ TT 152' },
];

function HeroParseTicker() {
  const [feedIdx, setFeedIdx] = useState<number>(0);
  const prefersReduced = useReducedMotion();

  useEffect(() => {
    if (prefersReduced) return;
    const timer = window.setInterval(() => {
      setFeedIdx((prev) => (prev + 1) % HERO_PARSE_FEED.length);
    }, 3200);
    return () => window.clearInterval(timer);
  }, [prefersReduced]);

  const currentFeed = HERO_PARSE_FEED[feedIdx];

  return (
    <motion.div
      initial={{ opacity: 0.96, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ duration: 0.48, delay: 0.2, ease: [0.16, 1, 0.3, 1] }}
      className="glass-surface mt-6 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-brand-ink/15 px-3.5 py-2.5 text-xs shadow-sm"
    >
      <span className="inline-flex min-w-0 items-center gap-2 font-medium text-muted-foreground">
        <span className="audit-live-dot inline-block h-2 w-2 shrink-0 rounded-full bg-emerald-ink" />
        <AnimatePresence mode="wait">
          <motion.span
            key={currentFeed.raw}
            initial={{ opacity: 0, y: 5 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: -5 }}
            transition={{ duration: 0.24 }}
            className="truncate font-medium text-foreground"
          >
            {currentFeed.raw}
          </motion.span>
        </AnimatePresence>
      </span>
      <AnimatePresence mode="wait">
        <motion.span
          key={`${currentFeed.sheet}-${currentFeed.result}`}
          initial={{ opacity: 0, scale: 0.94 }}
          animate={{ opacity: 1, scale: 1 }}
          exit={{ opacity: 0, scale: 0.94 }}
          transition={{ duration: 0.22 }}
          className="shrink-0 rounded-md bg-primary/10 px-2 py-0.5 font-mono text-xs font-bold text-brand-ink tabular-nums"
        >
          → {currentFeed.sheet} • {currentFeed.result}
        </motion.span>
      </AnimatePresence>
    </motion.div>
  );
}

function MetricItem({
  value,
  suffix = '',
  label,
  detail,
  icon,
  accent,
  delay = 0,
  active,
}: {
  value: number;
  suffix?: string;
  label: string;
  detail: string;
  icon: IconName;
  accent: 'indigo' | 'emerald' | 'amber' | 'slate';
  delay?: number;
  active: boolean;
}) {
  const animated = useAnimatedNumber(value, active, 850);
  const formatted = `${value < 10 && value > 0 ? `0${animated}` : animated}${suffix}`;
  const accentStyles = {
    indigo: 'from-[#2E2396] to-[#4F46E5] bg-primary/10 text-brand-ink',
    emerald: 'from-[#0B6E54] to-emerald-500 bg-emerald-50 text-emerald-ink dark:bg-emerald-500/20',
    amber: 'from-amber-500 to-orange-500 bg-amber-50 text-amber-ink dark:bg-amber-500/20',
    slate: 'from-slate-700 to-slate-900 dark:from-slate-400 dark:to-slate-200 bg-secondary text-foreground',
  }[accent];

  return (
    <motion.div
      initial={{ opacity: 0, y: 18 }}
      whileInView={{ opacity: 1, y: 0 }}
      viewport={{ once: true, amount: 0.2 }}
      transition={{ duration: 0.5, delay, ease: [0.16, 1, 0.3, 1] }}
      className="group relative overflow-hidden p-5 transition-colors hover:bg-muted/50 sm:p-6"
    >
      <div className={`absolute top-0 right-0 left-0 h-[3px] bg-gradient-to-r opacity-75 transition-opacity group-hover:opacity-100 ${accentStyles.split(' ').slice(0, 2).join(' ')}`} />
      <div className="flex items-start justify-between gap-3">
        <div className="font-heading text-3xl font-extrabold tracking-tight text-foreground tabular-nums sm:text-4xl">
          <OdometerNumber value={formatted} />
        </div>
        <span className={`flex h-9 w-9 shrink-0 items-center justify-center rounded-xl transition-transform duration-300 group-hover:scale-110 group-hover:-rotate-6 ${accentStyles.split(' ').slice(2).join(' ')}`}>
          <AppIcon name={icon} className="text-lg" />
        </span>
      </div>
      <div className="mt-2 text-sm font-bold text-brand-ink">{label}</div>
      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">{detail}</p>
    </motion.div>
  );
}

export function LandingPage({
  isDark,
  onToggleTheme,
  largeText,
  onToggleLargeText,
  onOpenMobileModal,
  onNavigateLogin,
  onLoginSuccess,
}: LandingPageProps) {
  const [heroScenario, setHeroScenario] = useState<'clean' | 'duplicate'>('duplicate');
  const [activeSheet, setActiveSheet] = useState<SheetKey>('S2a-HKD');
  const prefersReduced = useReducedMotion();

  const [metricsRef, metricsVisible] = useReveal<HTMLDivElement>(0.15);
  const heroRef = useRef<HTMLElement>(null);

  const { scrollYProgress: heroScroll } = useScroll({
    target: heroRef,
    offset: ['start start', 'end start'],
  });
  const heroLeftY = useTransform(heroScroll, [0, 1], [0, -10]);
  const heroCardY = useTransform(heroScroll, [0, 1], [0, -24]);

  const cardTiltX = useMotionValue(0);
  const cardTiltY = useMotionValue(0);
  const smoothTiltX = useSpring(cardTiltX, { stiffness: 220, damping: 24 });
  const smoothTiltY = useSpring(cardTiltY, { stiffness: 220, damping: 24 });

  const handleHeroCardMove = (e: ReactPointerEvent<HTMLDivElement>) => {
    if (e.pointerType !== 'mouse' || prefersReduced) return;
    const rect = e.currentTarget.getBoundingClientRect();
    const px = (e.clientX - rect.left) / rect.width - 0.5;
    const py = (e.clientY - rect.top) / rect.height - 0.5;
    cardTiltX.set(-py * 8);
    cardTiltY.set(px * 8);
  };

  const resetHeroCardTilt = () => {
    cardTiltX.set(0);
    cardTiltY.set(0);
  };

  const selectedSheet = SHEET_SPECS.find((s) => s.code === activeSheet) || SHEET_SPECS[0];

  const scrollToSection = (id: string) => {
    const el = document.getElementById(id);
    if (el) {
      el.scrollIntoView({ behavior: prefersReduced ? 'auto' : 'smooth', block: 'start' });
    }
  };

  return (
    <MotionConfig reducedMotion="user">
      <div className="min-h-screen overflow-x-clip bg-background text-foreground">
        <ScrollProgressBar />

        {/* Sticky Top Navbar */}
        <header className="sticky top-0 z-40 border-b border-border bg-card/95 backdrop-blur">
          <div className="mx-auto flex max-w-6xl items-center justify-between gap-2 px-3 py-2.5 sm:gap-3 sm:px-6 sm:py-3">
            <div className="flex shrink-0 items-center gap-2 whitespace-nowrap sm:gap-2.5">
              <KeikiMark className="h-8 w-8 shrink-0 sm:h-9 sm:w-9" />
              <div className="flex items-baseline gap-2">
                <span className="font-heading text-base font-extrabold tracking-tight text-foreground sm:text-lg">
                  Keiki
                </span>
              </div>
            </div>

            <nav aria-label="Điều hướng giới thiệu" className="hidden shrink-0 items-center gap-6 whitespace-nowrap text-xs font-semibold text-muted-foreground lg:flex">
              <a href="#hanh-trinh" className="transition hover:text-brand-ink">
                Xem cách biến đổi
              </a>
              <a href="#thu-nghiem" className="transition hover:text-brand-ink">
                Thử bắt lỗi
              </a>
              <a href="#quy-trinh" className="transition hover:text-brand-ink">
                Cách hoạt động
              </a>
              <a href="#bo-so-ke-toan" className="transition hover:text-brand-ink">
                Bộ sổ kế toán
              </a>
            </nav>

            <div className="flex shrink-0 items-center gap-1 sm:gap-2">
              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={onOpenMobileModal}
                aria-label="Mở trên Điện thoại bằng mã QR"
                title="Mở trên Điện thoại (Mã QR)"
                className="hidden h-9 w-9 px-0 text-xs sm:inline-flex sm:w-auto sm:px-2.5"
              >
                <AppIcon name="qr_code_2" className="text-base" />
                <span className="hidden md:inline">QR</span>
              </Button>

              <Button
                type="button"
                variant={isDark ? 'default' : 'outline'}
                size="sm"
                onClick={onToggleTheme}
                aria-pressed={isDark}
                aria-label={isDark ? 'Chuyển sang giao diện Sáng' : 'Chuyển sang giao diện Tối'}
                title={isDark ? 'Chuyển sang chế độ Sáng' : 'Chuyển sang chế độ Tối'}
                className="h-8 w-8 px-0 text-xs sm:h-9 sm:w-auto sm:px-2.5"
              >
                <AppIcon name={isDark ? 'sun' : 'moon'} className="text-base" />
                <span className="hidden xl:inline">{isDark ? 'Sáng' : 'Tối'}</span>
              </Button>

              <Button
                type="button"
                variant={largeText ? 'default' : 'outline'}
                size="sm"
                onClick={onToggleLargeText}
                aria-pressed={largeText}
                aria-label="Bật hoặc tắt chế độ Chữ to dễ đọc"
                title="Bật chế độ Chữ to dễ đọc"
                className="h-8 w-8 px-0 text-xs sm:h-9 sm:w-auto sm:px-2.5"
              >
                <AppIcon name="format_size" className="text-base" />
                <span className="hidden xl:inline">Chữ to</span>
              </Button>

              <Button
                type="button"
                variant="outline"
                size="sm"
                onClick={() => onNavigateLogin('login')}
                className="inline-flex h-8 whitespace-nowrap px-2 text-xs sm:h-9 sm:px-3"
              >
                Đăng nhập
              </Button>

              <Button
                type="button"
                size="sm"
                onClick={() => onNavigateLogin('register')}
                className="hidden h-8 whitespace-nowrap px-2 text-xs sm:inline-flex sm:h-9 sm:px-3"
              >
                <span>Mở sổ</span>
                <AppIcon name="arrow_forward" className="text-sm" />
              </Button>
            </div>
          </div>
        </header>

        {/* Editorial Asymmetric Hero with Luminous Contour Shader & Ambient Aurora */}
        <section
          id="hero-top"
          ref={heroRef}
          className="relative overflow-hidden border-b border-border/60 bg-background"
        >
          <HeroShaderCanvas isDark={isDark} />
          <div className="relative z-10 mx-auto max-w-6xl px-4 pt-10 pb-12 sm:px-6 lg:pt-16 lg:pb-16">
            <div className="grid grid-cols-1 items-center gap-10 lg:grid-cols-12">
              {/* Hero Left: Masked Kinetic Typography Entrance */}
              <motion.div style={{ y: heroLeftY }} className="min-w-0 lg:col-span-6">
                <h1 className="font-heading text-4xl font-extrabold leading-[1.08] tracking-tight text-foreground sm:text-5xl lg:text-[3.25rem]">
                  <MaskedLine delay={0.05}>Chụp hóa đơn.</MaskedLine>
                  <MaskedLine delay={0.16}>Nói một câu.</MaskedLine>
                  <MaskedLine delay={0.27}>
                    <span className="text-brand-ink">Sổ sách tự vào đúng dòng.</span>
                  </MaskedLine>
                </h1>

                <motion.p
                  initial={{ opacity: 0.96, y: 12 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.5, delay: 0.2, ease: [0.16, 1, 0.3, 1] }}
                  className="mt-5 max-w-[58ch] text-base leading-relaxed text-muted-foreground"
                >
                  Bán hàng cả ngày mệt nhoài, tối về khỏi phải lật từng tờ bill cộng tay hay đau đầu
                  chia cột sổ sách. Cứ chụp lại hóa đơn, ảnh chuyển khoản hoặc đọc miệng vài chữ,
                  Keiki sẽ tự nhặt số, kiểm lại để tránh nhầm lẫn rồi xếp gọn vào đúng bộ sổ thuế.
                </motion.p>

                <motion.div
                  initial={{ opacity: 0.96, y: 10 }}
                  animate={{ opacity: 1, y: 0 }}
                  transition={{ duration: 0.48, delay: 0.16, ease: [0.16, 1, 0.3, 1] }}
                  className="mt-7 flex flex-wrap items-center gap-3"
                >
                  <Button
                    type="button"
                    size="lg"
                    onClick={() => scrollToSection('thu-nghiem')}
                    className="btn-shimmer group h-12 rounded-xl px-6 text-sm font-bold shadow-lg shadow-[#2E2396]/25 transition-[transform,box-shadow,background-color] hover:-translate-y-0.5 hover:shadow-xl hover:shadow-[#2E2396]/35 active:translate-y-px"
                  >
                    <span>Thử bắt lỗi ngay</span>
                    <AppIcon name="play_arrow" className="text-lg transition-transform group-hover:translate-x-0.5" />
                  </Button>

                  <Button
                    type="button"
                    variant="outline"
                    size="lg"
                    onClick={() => onNavigateLogin('login')}
                    className="glass-surface h-12 rounded-xl border-brand-ink/20 px-6 text-sm font-bold transition-[transform,border-color,background-color] hover:-translate-y-0.5 hover:border-brand-ink/45 active:translate-y-px"
                  >
                    <AppIcon name="menu_book" className="text-lg text-brand-ink" />
                    <span>Vào sổ của quán</span>
                  </Button>
                </motion.div>

                <HeroParseTicker />

                <div className="mt-5 flex flex-wrap items-center gap-2">
                  <Badge variant="outline" className="border-brand-ink/25 bg-card/90 text-brand-ink shadow-2xs">
                    Gemini Vision + Kiểm toán Python
                  </Badge>
                  <Badge variant="secondary">
                    <AppIcon name="send" className="text-xs text-brand-ink" />
                    Ghi sổ nhanh qua Telegram Bot
                  </Badge>
                  <Badge variant="secondary">
                    Không cần biết nghiệp vụ kế toán
                  </Badge>
                </div>

                <div className="mt-6 grid grid-cols-1 gap-3 border-t border-border pt-5 text-xs sm:grid-cols-3 sm:gap-4">
                  <div className="rounded-xl p-2 transition-colors hover:bg-card/70">
                    <div className="font-bold text-foreground">Chặn ghi trùng</div>
                    <div className="mt-0.5 text-muted-foreground">Thấy bill trùng QR là hỏi ngay</div>
                  </div>
                  <div className="rounded-xl p-2 transition-colors hover:bg-card/70">
                    <div className="font-bold text-foreground">Đủ bộ 5 biểu mẫu Excel</div>
                    <div className="mt-0.5 text-muted-foreground">Kèm luôn gói ảnh hóa đơn gốc</div>
                  </div>
                  <div className="rounded-xl p-2 transition-colors hover:bg-card/70">
                    <div className="font-bold text-foreground">Sổ ai nấy giữ</div>
                    <div className="mt-0.5 text-muted-foreground">Riêng tư theo từng tài khoản</div>
                  </div>
                </div>
              </motion.div>

              {/* Hero Right: 3D Interactive Ledger Specimen Card with OCR Scan Beam */}
              <motion.div
                initial={{ opacity: 0.96, y: 14, scale: 0.985 }}
                animate={{ opacity: 1, y: 0, scale: 1 }}
                transition={{ duration: 0.62, delay: 0.08, ease: [0.16, 1, 0.3, 1] }}
                style={{
                  y: heroCardY,
                  rotateX: smoothTiltX,
                  rotateY: smoothTiltY,
                  transformPerspective: 1100,
                }}
                onPointerMove={handleHeroCardMove}
                onPointerLeave={resetHeroCardTilt}
                className="relative min-w-0 lg:col-span-6"
              >
                <Card className="card-interactive relative gap-0 overflow-hidden border-brand-ink/20 bg-card/95 py-0 shadow-xl shadow-[#2E2396]/10">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-gradient-to-r from-background via-card to-background px-4 py-3">
                    <div className="flex items-center gap-2 text-xs font-bold text-foreground">
                      <span className="flex h-6 w-6 items-center justify-center rounded-md bg-primary/10 text-brand-ink">
                        <AppIcon name="fact_check" className="text-sm" />
                      </span>
                      <span>Kiểm chứng sổ thực tế</span>
                    </div>
                    <Tabs
                      value={heroScenario}
                      onValueChange={(val) => setHeroScenario(val as 'clean' | 'duplicate')}
                    >
                      <TabsList className="h-8 bg-secondary p-0.5">
                        <TabsTrigger
                          value="clean"
                          className="h-7 cursor-pointer px-2.5 text-xs font-bold transition-colors data-active:bg-emerald-fill data-active:text-white data-active:shadow-xs"
                        >
                          Hợp lệ
                        </TabsTrigger>
                        <TabsTrigger
                          value="duplicate"
                          className="h-7 cursor-pointer px-2.5 text-xs font-bold transition-colors data-active:bg-destructive data-active:text-white data-active:shadow-xs"
                        >
                          Trùng chéo VietQR
                        </TabsTrigger>
                      </TabsList>
                    </Tabs>
                  </div>

                  {/* Ruled Paper Specimen Body with Live OCR Scan Beam */}
                  <div className="notebook-ledger relative overflow-hidden p-4 pl-6 sm:p-6 sm:pl-20">
                    <div aria-hidden="true" className="scan-beam" />
                    <div className="relative z-10 space-y-4">
                      {/* Source 1 */}
                      <div className="flex flex-col gap-2 border-b border-border pb-3.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
                        <div className="min-w-0">
                          <div className="font-mono text-xs font-semibold text-muted-foreground">
                            Chứng từ #01 • Ảnh hóa đơn giấy
                          </div>
                          <div className="mt-1 text-sm font-bold text-foreground">
                            Cà phê rang xay Minh Phát
                          </div>
                          <div className="text-xs text-muted-foreground">
                            5 kg × 180.000 đ • Tiền mặt • 12/11/2026
                          </div>
                        </div>
                        <div className="flex items-center justify-between pt-1 sm:block sm:shrink-0 sm:pt-0 sm:text-right">
                          <div className="font-mono text-sm font-extrabold text-foreground tabular-nums">
                            -900.000 đ
                          </div>
                          <div className="sm:mt-1.5">
                            <Stamp animate={false} />
                          </div>
                        </div>
                      </div>

                      {/* Dynamic Comparison State (AnimatePresence swap) */}
                      <AnimatePresence mode="wait">
                        {heroScenario === 'clean' ? (
                          <motion.div
                            key="clean"
                            initial={{ opacity: 0, y: 10, scale: 0.98 }}
                            animate={{ opacity: 1, y: 0, scale: 1 }}
                            exit={{ opacity: 0, y: -8, scale: 0.98 }}
                            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
                            className="rounded-xl bg-emerald-50/90 p-3.5 dark:border dark:border-emerald-500/25 dark:bg-emerald-950/50"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <span className="inline-flex items-center gap-1.5 text-xs font-bold text-[#0B6E54] dark:text-emerald-300">
                                <AppIcon name="calculate" className="text-base" />
                                Đã kiểm tra xong: Hợp lệ
                              </span>
                              <Badge variant="emerald" className="font-mono">
                                S2d-HKD
                              </Badge>
                            </div>
                            <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                              Số tiền <code className="font-mono text-foreground">5 × 180.000 = 900.000 đ</code> khớp
                              đúng trên tờ hóa đơn. Giá nhập vẫn bằng tháng trước.
                            </p>
                          </motion.div>
                        ) : (
                          <motion.div
                            key="duplicate"
                            initial={{ opacity: 0, y: 10, scale: 0.98 }}
                            animate={{ opacity: 1, y: 0, scale: 1 }}
                            exit={{ opacity: 0, y: -8, scale: 0.98 }}
                            transition={{ duration: 0.24, ease: [0.16, 1, 0.3, 1] }}
                            className="space-y-3"
                          >
                            <div className="flex flex-col gap-1.5 border-b border-[#B91C1C]/20 pb-3.5 sm:flex-row sm:items-start sm:justify-between sm:gap-3">
                              <div className="min-w-0">
                                <div className="font-mono text-xs font-bold text-[#B91C1C] dark:text-red-400">
                                  Chứng từ #02 • Ảnh chụp VietQR (14:22)
                                </div>
                                <div className="mt-0.5 text-xs font-bold text-foreground">
                                  CK: PHAM VAN MINH — "TT ca phe Minh Phat"
                                </div>
                              </div>
                              <div className="shrink-0 font-mono text-xs font-extrabold text-[#B91C1C] tabular-nums sm:text-right dark:text-red-400">
                                -900.000 đ
                              </div>
                            </div>

                            <div className="rounded-xl bg-red-50/95 p-3.5 dark:border dark:border-red-500/25 dark:bg-red-950/50">
                              <div className="flex flex-col items-start gap-2 sm:flex-row sm:items-center sm:justify-between">
                                <span className="inline-flex items-center gap-1.5 text-xs font-bold text-crimson-ink">
                                  <AppIcon name="compare_arrows" className="text-base" />
                                  Nghi trùng bill chuyển khoản (CROSS_DUPLICATE)
                                </span>
                                <Badge variant="destructive" className="self-start font-bold sm:self-center">
                                  CẦN HỎI LẠI
                                </Badge>
                              </div>
                              <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                                Keiki dừng lại hỏi anh/chị trước khi gộp hai giấy tờ làm một để không
                                bị ghi nhầm thành hai khoản chi giống nhau.
                              </p>
                            </div>
                          </motion.div>
                        )}
                      </AnimatePresence>
                    </div>
                  </div>
                </Card>
              </motion.div>
            </div>

            {/* Lusion-Inspired Technical Crosshair Registration Rule */}
            <div className="mt-10 flex items-center justify-between gap-2 border-t border-border/70 pt-4 font-mono text-xs text-muted-foreground">
              <span aria-hidden="true" className="font-bold text-foreground">+</span>
              <span className="hidden sm:inline">CHỤP HÓA ĐƠN • ĐỌC THOẠI • DÒ NHẦM LẪN • LÊN SỔ S1a–S2e</span>
              <span className="sm:hidden">CHỤP BILL • DÒ NHẦM LẪN</span>
              <button
                type="button"
                onClick={() => scrollToSection('hanh-trinh')}
                className="min-h-9 shrink-0 cursor-pointer font-semibold text-brand-ink transition hover:underline"
              >
                <span className="hidden sm:inline">CUỘN XUỐNG XEM CHI TIẾT ↓</span>
                <span className="sm:hidden">XEM CHI TIẾT ↓</span>
              </button>
              <span aria-hidden="true" className="hidden font-bold text-foreground md:inline">+</span>
            </div>
          </div>
        </section>

        {/* Precision Metrics Strip */}
        <section className="mx-auto max-w-6xl px-4 pt-12 sm:px-6">
          <ScrollReveal y={22}>
            <div
              ref={metricsRef}
              className="grid grid-cols-1 divide-y divide-border overflow-hidden rounded-2xl border border-border bg-card shadow-md shadow-slate-900/5 sm:grid-cols-2 sm:divide-y-0 lg:grid-cols-4 lg:divide-x"
            >
              <MetricItem
                value={5}
                label="Biểu mẫu sổ & vay vốn"
                detail="Tự chia sẵn S2a, S2c, S2d, S2e chuẩn TT 152 và hồ sơ vay vốn ngân hàng."
                icon="menu_book"
                accent="indigo"
                delay={0.04}
                active={metricsVisible}
              />
              <MetricItem
                value={6}
                label="Lượt dò số trước khi lưu"
                detail="AI lo đọc chữ khó, còn cộng trừ nhân chia do máy tính tự kiểm lại."
                icon="shield"
                accent="emerald"
                delay={0.1}
                active={metricsVisible}
              />
              <MetricItem
                value={100}
                suffix="%"
                label="Lưu kèm ảnh hóa đơn gốc"
                detail="Mỗi dòng thu chi đều gắn lại ảnh chụp, biên lai hoặc file ghi âm ban đầu."
                icon="photo_library"
                accent="amber"
                delay={0.16}
                active={metricsVisible}
              />
              <MetricItem
                value={0}
                label="Lần tự ghi bừa khi thấy lạ"
                detail="Thấy giá đắt bất thường hay trùng bill là dừng lại hỏi chủ quán trước."
                icon="rule"
                accent="slate"
                delay={0.22}
                active={metricsVisible}
              />
            </div>
          </ScrollReveal>
        </section>

        {/* Section 1: Stepwise Before -> After Transformation Showcase */}
        <section id="hanh-trinh" className="mx-auto max-w-6xl px-4 pt-20 sm:px-6">
          <ScrollReveal y={24} className="mb-6 max-w-2xl">
            <h2 className="font-heading text-2xl font-extrabold tracking-tight text-foreground sm:text-3xl">
              Từ tờ bill nhàu đến dòng sổ thuế gọn gàng
            </h2>
            <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-muted-foreground">
              Chọn từng bước bên dưới để xem một hóa đơn viết tay hay câu nói vội tại quầy đi qua
              những khâu kiểm tra nào trước khi vào sổ.
            </p>
          </ScrollReveal>

          <StepwiseTransform />
        </section>

        {/* Section 2: Interactive AI & Python Sandbox Workbench */}
        <section id="thu-nghiem" className="mx-auto max-w-6xl px-4 pt-20 sm:px-6">
          <ScrollReveal y={24} className="mb-6 flex flex-wrap items-end justify-between gap-4">
            <div className="max-w-2xl">
              <h2 className="font-heading text-2xl font-extrabold tracking-tight text-foreground sm:text-3xl">
                Tự tay thử bắt lỗi hóa đơn ngay tại đây
              </h2>
              <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-muted-foreground">
                Bấm thử một tình huống mẫu bên dưới hoặc kéo chỉnh đơn giá xem Keiki tự nhân lại tiền,
                phát hiện giá nhảy vọt hay chặn bill chuyển khoản trùng như thế nào.
              </p>
            </div>
            <Button
              type="button"
              variant="link"
              onClick={() => onNavigateLogin('login')}
              className="h-auto min-h-9 px-0 text-xs font-bold text-brand-ink"
            >
              <span>Thử bằng ảnh hóa đơn thật của anh/chị</span>
              <AppIcon name="arrow_forward" className="text-base" />
            </Button>
          </ScrollReveal>

          <ScrollReveal delay={0.08} y={24}>
            <AuditWorkbench />
          </ScrollReveal>
        </section>

        {/* Section 3: Dual-Engine Architecture + Live Signal Flow Diagram */}
        <section id="quy-trinh" className="mx-auto max-w-6xl px-4 pt-20 sm:px-6">
          <ScrollReveal y={24} className="mb-6 max-w-2xl">
            <h2 className="font-heading text-2xl font-extrabold tracking-tight text-foreground sm:text-3xl">
              AI chỉ đọc chữ, máy tính kiểm tiền để không tính nhầm
            </h2>
            <p className="mt-2.5 max-w-lg text-sm leading-relaxed text-muted-foreground">
              Nhiều chủ quán ngại dùng AI làm sổ vì sợ cộng sai tiền. Keiki chia làm 2 khâu riêng:
              Gemini đọc ảnh và giọng nói, còn mọi phép tính, so giá và tìm bill trùng đều chạy bằng
              công thức cố định trên Python.
            </p>
          </ScrollReveal>

          <Card className="card-interactive min-w-0 gap-0 overflow-hidden border-brand-ink/15 py-0 shadow-md shadow-slate-900/5">
            {/* Top Animated Signal Pipeline Strip */}
            <div className="border-b border-border bg-gradient-to-r from-background via-card to-background px-4 py-5 sm:px-8">
              <div className="flex flex-col gap-3.5 md:flex-row md:items-center md:justify-between md:gap-4">
                <ScrollReveal y={14} delay={0.05} className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-card text-brand-ink shadow-xs ring-1 ring-border">
                    <AppIcon name="photo_camera" className="text-base" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-foreground">1. Ảnh / Ghi âm gốc</div>
                    <div className="text-xs text-muted-foreground">Hóa đơn, VietQR, Thoại &amp; Telegram</div>
                  </div>
                </ScrollReveal>

                <div className="relative hidden min-w-[56px] flex-1 items-center justify-center overflow-hidden md:flex">
                  <svg className="h-3 w-full" viewBox="0 0 80 12" fill="none" aria-hidden="true">
                    <line
                      x1="2"
                      y1="6"
                      x2="78"
                      y2="6"
                      stroke="currentColor"
                      strokeWidth="2"
                      className="signal-flow-line text-brand-ink"
                    />
                  </svg>
                  {!prefersReduced && (
                    <motion.span
                      aria-hidden="true"
                      animate={{ transform: ['translateX(-32px)', 'translateX(32px)'], opacity: [0, 1, 1, 0] }}
                      transition={{ duration: 1.8, repeat: Infinity, ease: 'easeInOut' }}
                      className="absolute h-2 w-2 rounded-full bg-primary"
                    />
                  )}
                </div>

                <ScrollReveal y={14} delay={0.14} className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-primary text-primary-foreground shadow-sm">
                    <AppIcon name="psychology" className="text-base" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-foreground">2. Gemini đọc &amp; hiểu ý</div>
                    <div className="text-xs text-muted-foreground">Nhặt tên hàng, ngày, số</div>
                  </div>
                </ScrollReveal>

                <div className="relative hidden min-w-[56px] flex-1 items-center justify-center overflow-hidden md:flex">
                  <svg className="h-3 w-full" viewBox="0 0 80 12" fill="none" aria-hidden="true">
                    <line
                      x1="2"
                      y1="6"
                      x2="78"
                      y2="6"
                      stroke="currentColor"
                      strokeWidth="2"
                      className="signal-flow-line text-emerald-ink"
                    />
                  </svg>
                  {!prefersReduced && (
                    <motion.span
                      aria-hidden="true"
                      animate={{ transform: ['translateX(-32px)', 'translateX(32px)'], opacity: [0, 1, 1, 0] }}
                      transition={{ duration: 1.8, delay: 0.7, repeat: Infinity, ease: 'easeInOut' }}
                      className="absolute h-2 w-2 rounded-full bg-emerald-ink"
                    />
                  )}
                </div>

                <ScrollReveal y={14} delay={0.23} className="flex items-center gap-3">
                  <div className="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-emerald-fill text-white shadow-sm">
                    <AppIcon name="shield" className="text-base" />
                  </div>
                  <div className="min-w-0">
                    <div className="text-xs font-bold text-foreground">3. Máy tính kiểm số</div>
                    <div className="text-xs text-muted-foreground">Đủ sổ S1a–S2e</div>
                  </div>
                </ScrollReveal>
              </div>
            </div>

            <div className="grid grid-cols-1 lg:grid-cols-12">
              {/* Column 1: AI Comprehension (5 columns) */}
              <div className="min-w-0 border-b border-border p-5 sm:p-8 lg:col-span-5 lg:border-r lg:border-b-0">
                <h3 className="font-heading text-lg font-bold text-foreground">
                  Nghe hiểu giọng nói 3 miền và hóa đơn chụp vội
                </h3>
                <div className="mt-2.5">
                  <Badge variant="outline" className="border-brand-ink/30 text-brand-ink">
                    <AppIcon name="psychology" className="text-sm" />
                    Khâu đọc hiểu bằng Google Gemini
                  </Badge>
                </div>

                <ul className="mt-6 divide-y divide-border text-xs leading-relaxed text-muted-foreground">
                  <motion.li
                    initial={{ opacity: 0, x: -12 }}
                    whileInView={{ opacity: 1, x: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.45, delay: 0.06, ease: [0.16, 1, 0.3, 1] }}
                    className="flex items-start gap-3 py-3.5 first:pt-0"
                  >
                    <AppIcon name="document_scanner" className="mt-0.5 shrink-0 text-base text-brand-ink" />
                    <span>
                      Đọc được cả phiếu viết tay nghệch ngoạc, giấy in nhiệt mờ và ảnh chụp chuyển
                      khoản ngân hàng VietQR.
                    </span>
                  </motion.li>
                  <motion.li
                    initial={{ opacity: 0, x: -12 }}
                    whileInView={{ opacity: 1, x: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.45, delay: 0.14, ease: [0.16, 1, 0.3, 1] }}
                    className="flex items-start gap-3 py-3.5"
                  >
                    <AppIcon name="graphic_eq" className="mt-0.5 shrink-0 text-base text-brand-ink" />
                    <span>
                      Hiểu cách nói bình dân thường ngày ("tá lốc", "trăm rưỡi", "mới bán thiếu") để
                      xếp đúng cột doanh thu hay chi phí.
                    </span>
                  </motion.li>
                  <motion.li
                    initial={{ opacity: 0, x: -12 }}
                    whileInView={{ opacity: 1, x: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.45, delay: 0.22, ease: [0.16, 1, 0.3, 1] }}
                    className="flex items-start gap-3 py-3.5 last:pb-0"
                  >
                    <AppIcon name="verified" className="mt-0.5 shrink-0 text-base text-brand-ink" />
                    <span>
                      Gặp chỗ nào mực nhòe hoặc nghe chưa chắc là bôi vàng hỏi lại ngay, tuyệt đối
                      không tự đoán mò.
                    </span>
                  </motion.li>
                </ul>
              </div>

              {/* Column 2: Deterministic Python Audit (7 columns) */}
              <div className="min-w-0 bg-muted/35 p-5 sm:p-8 lg:col-span-7">
                <h3 className="font-heading text-lg font-bold text-foreground">
                  Bắt gọn 3 lỗi sai sổ hay gặp nhất ngoài quầy
                </h3>
                <div className="mt-2.5">
                  <Badge variant="emerald">
                    <AppIcon name="shield" className="text-sm" />
                    Khâu kiểm tra công thức trên Python
                  </Badge>
                </div>

                <div className="mt-6 divide-y divide-border">
                  <motion.div
                    initial={{ opacity: 0, y: 16 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.48, delay: 0.08, ease: [0.16, 1, 0.3, 1] }}
                    className="flex flex-col items-start gap-2.5 py-4 first:pt-0 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-bold text-foreground">
                        Tránh ghi 2 lần hóa đơn giấy + VietQR (<code className="font-mono text-xs">CROSS_DUPLICATE</code>)
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                        Nếu vừa chụp tờ bill sáng nay, chiều lại dán thêm ảnh chuyển khoản cùng số
                        tiền trong vòng 3 ngày, Keiki hỏi anh/chị gộp làm một.
                      </p>
                    </div>
                    <Badge variant="destructive" className="self-start shrink-0 font-mono sm:self-center">
                      Khỏi tính thuế 2 lần
                    </Badge>
                  </motion.div>

                  <motion.div
                    initial={{ opacity: 0, y: 16 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.48, delay: 0.16, ease: [0.16, 1, 0.3, 1] }}
                    className="flex flex-col items-start gap-2.5 py-4 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-bold text-foreground">
                        Nhắc ngay khi lỡ bấm dư số 0 (<code className="font-mono text-xs">PRICE_ANOMALY</code>)
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                        So giá từng mặt hàng với các lần nhập cũ; nếu bỗng cao hơn 30%, hệ thống tô
                        vàng và đọc tiếng Việt nhắc kiểm tra lại.
                      </p>
                    </div>
                    <Badge variant="amber" className="self-start shrink-0 font-mono sm:self-center">
                      Chặn nhầm giá nhập
                    </Badge>
                  </motion.div>

                  <motion.div
                    initial={{ opacity: 0, y: 16 }}
                    whileInView={{ opacity: 1, y: 0 }}
                    viewport={{ once: true, amount: 0.25 }}
                    transition={{ duration: 0.48, delay: 0.24, ease: [0.16, 1, 0.3, 1] }}
                    className="flex flex-col items-start gap-2.5 py-4 last:pb-0 sm:flex-row sm:items-center sm:justify-between sm:gap-4"
                  >
                    <div className="min-w-0">
                      <div className="text-sm font-bold text-foreground">
                        Khóa riêng dữ liệu &amp; Xuất Excel sạch
                      </div>
                      <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
                        Mỗi cửa hàng giữ sổ riêng biệt sau khi đăng nhập; tệp Excel xuất ra làm sạch
                        hoàn toàn ký tự dễ gây lỗi công thức.
                      </p>
                    </div>
                    <Badge variant="emerald" className="self-start shrink-0 font-mono sm:self-center">
                      Sẵn sàng dùng thật
                    </Badge>
                  </motion.div>
                </div>
              </div>
            </div>
          </Card>
        </section>

        {/* Section 4: Interactive Ledger Sheet Preview */}
        <section id="bo-so-ke-toan" className="mx-auto max-w-6xl px-4 pt-20 sm:px-6">
          <ScrollReveal y={24} className="mb-6 flex flex-wrap items-end justify-between gap-4">
            <div className="max-w-2xl">
              <h2 className="font-heading text-2xl font-extrabold tracking-tight text-foreground sm:text-3xl">
                Trọn bộ sổ kế toán &amp; Hồ sơ vay vốn
              </h2>
            </div>

            <Tabs
              value={activeSheet}
              onValueChange={(val) => setActiveSheet(val as SheetKey)}
            >
              <TabsList className="flex h-auto flex-wrap gap-1 bg-secondary p-1">
                {SHEET_SPECS.map((spec) => {
                  const isActive = activeSheet === spec.code;
                  return (
                    <TabsTrigger
                      key={spec.code}
                      value={spec.code}
                      className={`relative h-8 cursor-pointer font-mono text-xs font-bold transition-colors data-active:bg-transparent data-active:shadow-none ${
                        isActive ? 'text-white' : 'text-muted-foreground hover:text-foreground'
                      }`}
                    >
                      {isActive && (
                        <motion.span
                          layoutId="tt152-sheet-pill"
                          transition={{ type: 'spring', stiffness: 450, damping: 34 }}
                          className="absolute inset-0 rounded-md bg-primary"
                        />
                      )}
                      <span className="relative z-10">{spec.code}</span>
                    </TabsTrigger>
                  );
                })}
              </TabsList>
            </Tabs>
          </ScrollReveal>

          <ScrollReveal delay={0.08} y={24}>
            <Card className="card-interactive min-w-0 gap-0 overflow-hidden border-brand-ink/15 py-0 shadow-md shadow-slate-900/5">
            <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border bg-gradient-to-r from-background via-card to-background px-5 py-4">
              <div>
                <h3 className="font-heading text-base font-bold text-foreground">
                  {selectedSheet.title}
                </h3>
                <p className="mt-0.5 text-xs text-muted-foreground">{selectedSheet.subtitle}</p>
              </div>
              <Badge variant="outline" className="border-brand-ink/30 bg-card font-mono font-bold text-brand-ink">
                {selectedSheet.code}
              </Badge>
            </div>

            <div className="flex items-center justify-end border-b border-border/60 bg-muted/25 px-4 py-1.5 text-[11px] font-medium text-muted-foreground sm:hidden">
              <span>Vuốt ngang để xem hết các cột sổ →</span>
            </div>

            <AnimatePresence mode="wait">
              <motion.div
                key={selectedSheet.code}
                initial={{ opacity: 0, y: 8 }}
                animate={{ opacity: 1, y: 0 }}
                exit={{ opacity: 0, y: -6 }}
                transition={{ duration: 0.22, ease: [0.16, 1, 0.3, 1] }}
              >
                <Table>
                  <TableHeader>
                    <TableRow className="bg-muted/50 hover:bg-muted/50">
                      {selectedSheet.columns.map((col, idx) => (
                        <TableHead
                          key={col}
                          className={`px-5 py-3 text-xs font-bold tracking-wider text-muted-foreground uppercase ${
                            idx === selectedSheet.columns.length - 1 ? 'text-right' : ''
                          }`}
                        >
                          {col}
                        </TableHead>
                      ))}
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {selectedSheet.rows.map((row, rIdx) => (
                      <motion.tr
                        key={`${selectedSheet.code}-${rIdx}`}
                        initial={{ opacity: 0, x: -10 }}
                        animate={{ opacity: 1, x: 0 }}
                        transition={{ duration: 0.28, delay: rIdx * 0.06, ease: [0.16, 1, 0.3, 1] }}
                        className="border-b border-border/70 transition-colors hover:bg-primary/[0.04]"
                      >
                        {row.map((cell, cIdx) => {
                          const isLast = cIdx === row.length - 1;
                          const isPositive = cell.startsWith('+');
                          return (
                            <TableCell
                              key={cIdx}
                              className={`px-5 py-3.5 text-xs ${
                                isLast ? 'text-right font-mono font-extrabold tabular-nums' : ''
                              } ${
                                cIdx === 0 ? 'font-mono text-muted-foreground' : 'text-foreground'
                              } ${isPositive ? 'text-emerald-ink' : ''}`}
                            >
                              {cell}
                            </TableCell>
                          );
                        })}
                      </motion.tr>
                    ))}
                  </TableBody>
                </Table>
              </motion.div>
            </AnimatePresence>

            <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border bg-muted/40 px-5 py-3 text-xs text-muted-foreground">
              <span>{selectedSheet.summary}</span>
              <span className="font-mono text-xs font-bold text-emerald-ink">
                Định dạng .XLSX &amp; .ZIP chứng từ
              </span>
            </div>
            </Card>
          </ScrollReveal>
        </section>

        {/* Section: Integrated Auth Gate */}
        <section id="dang-nhap" className="mx-auto max-w-6xl px-4 pt-20 pb-16 sm:px-6">
          <div className="grid grid-cols-1 gap-8 lg:grid-cols-12 lg:items-center">
            <ScrollReveal y={24} className="min-w-0 space-y-4 lg:col-span-5">
              <h2 className="font-heading text-2xl font-extrabold tracking-tight text-foreground sm:text-3xl">
                Mở sổ kế toán riêng cho cửa hàng của anh/chị
              </h2>
              <p className="text-sm leading-relaxed text-muted-foreground">
                Đăng nhập nhanh bằng Google hoặc Số điện thoại. Sổ sách, ảnh hóa đơn và thuế của
                mỗi cửa hàng được giữ riêng biệt theo tài khoản.
              </p>

              <div className="space-y-2.5 pt-2 text-xs text-foreground">
                <div className="flex items-center gap-2">
                  <AppIcon name="qr_code_scanner" className="text-lg text-emerald-ink" />
                  <span>Cài đặt nhanh trên điện thoại bằng mã QR để chụp hóa đơn tại quầy</span>
                </div>
                <div className="flex items-center gap-2">
                  <AppIcon name="key" className="text-lg text-emerald-ink" />
                  <span>Tùy chọn kết nối Google Gemini API cá nhân hoặc dùng chế độ tích hợp</span>
                </div>
                <div className="flex items-center gap-2">
                  <AppIcon name="send" className="text-lg text-emerald-ink" />
                  <span>Liên kết Telegram Bot để gửi ảnh bill, nhắn thoại và nhận báo cáo thu chi mỗi tối</span>
                </div>
              </div>

              <div className="flex flex-wrap gap-2.5 pt-2">
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={onOpenMobileModal}
                  className="h-9 text-xs font-bold"
                >
                  <AppIcon name="smartphone" className="text-base text-brand-ink" />
                  Mở trên Điện thoại (QR)
                </Button>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => onNavigateLogin('login')}
                  className="h-9 text-xs font-bold text-brand-ink"
                >
                  <span>Mở màn hình Đăng nhập riêng</span>
                  <AppIcon name="open_in_new" className="text-base" />
                </Button>
              </div>
            </ScrollReveal>

            <ScrollReveal delay={0.1} y={26} className="relative min-w-0 lg:col-span-7">
              <AuthPanel variant="embedded" onLoginSuccess={onLoginSuccess} />
            </ScrollReveal>
          </div>
        </section>

        {/* Clean Minimal Footer with Desktop Dock Safe Clearance */}
        <footer className="border-t border-border bg-card py-6 lg:pb-24">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 text-xs text-muted-foreground sm:px-6">
            <div className="flex items-center gap-2 font-semibold text-foreground">
              <KeikiMark className="h-6 w-6" />
              <span>Keiki. Sổ kế toán cho Hộ kinh doanh &amp; SME</span>
            </div>
            <p className="text-xs">{vi.legalFooter}</p>
          </div>
        </footer>

        {/* Awwwards-Style Desktop Sticky Navigation Dock */}
        <FloatingNavPill
          items={FLOATING_NAV_ITEMS}
          onNavigate={scrollToSection}
          onOpenAuth={() => scrollToSection('dang-nhap')}
        />
      </div>
    </MotionConfig>
  );
}

import React, { useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Separator } from '@/components/ui/separator';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { api, type HouseholdLoginPayload } from '../api/endpoints';
import { AppIcon } from '@/components/AppIcon';

declare global {
  interface Window {
    google?: {
      accounts?: {
        oauth2?: {
          initTokenClient: (config: {
            client_id: string;
            scope: string;
            callback: (resp: { access_token?: string; error?: string }) => void;
          }) => { requestAccessToken: (overrideConfig?: { prompt?: string }) => void };
        };
      };
    };
  }
}

export const DEFAULT_GOOGLE_CLIENT_ID =
  '407438910099-fbr88s4baevcju84kqumkt9mkks9v60h.apps.googleusercontent.com';

interface AuthPanelProps {
  onLoginSuccess: (payload: HouseholdLoginPayload, welcomeMsg: string) => void;
  variant?: 'page' | 'embedded';
  initialMode?: 'login' | 'register';
}

/**
 * Shared authentication workspace supporting Google OAuth 2.0 and Phone+scrypt Register/Login.
 */
export function AuthPanel({
  onLoginSuccess,
  variant = 'page',
  initialMode = 'login',
}: AuthPanelProps) {
  const [authMode, setAuthMode] = useState<'login' | 'register'>(initialMode);
  const [phone, setPhone] = useState('');
  const [password, setPassword] = useState('');
  const [taxCode, setTaxCode] = useState('');
  const [shopName, setShopName] = useState('');
  const [ownerName, setOwnerName] = useState('');
  const [address, setAddress] = useState('');
  const [loading, setLoading] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [googleClientId, setGoogleClientId] = useState(DEFAULT_GOOGLE_CLIENT_ID);
  const [showGoogleModal, setShowGoogleModal] = useState(false);
  const [clientIdInput, setClientIdInput] = useState(DEFAULT_GOOGLE_CLIENT_ID);

  useEffect(() => {
    setAuthMode(initialMode);
  }, [initialMode]);

  useEffect(() => {
    ensureGoogleScriptLoaded();
    api
      .getSettingsStatus()
      .then((st) => {
        const cid = (st.google_client_id || '').trim();
        if (cid) {
          setGoogleClientId(cid);
          setClientIdInput(cid);
        }
      })
      .catch(() => {});
  }, []);

  const handleLogin = async (payload: HouseholdLoginPayload) => {
    setLoading(true);
    setErrorMsg(null);
    try {
      const res = await api.loginHousehold(payload);
      onLoginSuccess(
        {
          owner: res.household?.owner || payload.owner,
          name: res.household?.name || payload.name,
          phone: res.household?.phone || payload.phone,
          tax_code: res.household?.tax_code || payload.tax_code,
          address: res.household?.address || payload.address,
          email: res.household?.email || payload.email,
          picture: res.household?.picture || payload.picture,
          auth_method: payload.auth_method,
        },
        res.message
      );
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Lỗi đăng nhập.');
    } finally {
      setLoading(false);
    }
  };

  const handleFormSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    if (authMode === 'register') {
      setLoading(true);
      try {
        const res = await api.registerHousehold({
          phone,
          password,
          owner: ownerName,
          name: shopName,
          tax_code: taxCode,
          address,
        });
        onLoginSuccess(
          {
            owner: res.household?.owner || ownerName,
            name: res.household?.name || shopName,
            phone: res.household?.phone || phone,
            tax_code: res.household?.tax_code || taxCode,
            address: res.household?.address || address,
            auth_method: 'phone',
          },
          res.message
        );
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Lỗi đăng ký tài khoản.');
      } finally {
        setLoading(false);
      }
      return;
    }

    await handleLogin({
      phone,
      password,
      owner: ownerName,
      name: shopName,
      tax_code: taxCode,
      address,
      auth_method: 'phone',
    });
  };

  const ensureGoogleScriptLoaded = (): Promise<boolean> => {
    return new Promise((resolve) => {
      if (window.google?.accounts?.oauth2) {
        resolve(true);
        return;
      }
      const existing = document.querySelector<HTMLScriptElement>(
        'script[src*="accounts.google.com/gsi/client"]'
      );
      if (existing) {
        let checks = 0;
        const timer = setInterval(() => {
          checks += 1;
          if (window.google?.accounts?.oauth2) {
            clearInterval(timer);
            resolve(true);
          } else if (checks > 25) {
            clearInterval(timer);
            resolve(false);
          }
        }, 150);
        return;
      }
      const script = document.createElement('script');
      script.src = 'https://accounts.google.com/gsi/client';
      script.async = true;
      script.defer = true;
      script.onload = () => resolve(Boolean(window.google?.accounts?.oauth2));
      script.onerror = () => resolve(false);
      document.head.appendChild(script);
    });
  };

  const launchRealGooglePopup = (activeClientId: string) => {
    setErrorMsg(null);
    const trimmedId = (activeClientId || DEFAULT_GOOGLE_CLIENT_ID).trim();

    if (!trimmedId.endsWith('.apps.googleusercontent.com')) {
      setErrorMsg(
        'Mã Client ID chưa đúng định dạng chuẩn của Google (phải kết thúc bằng .apps.googleusercontent.com).'
      );
      setShowGoogleModal(true);
      return;
    }

    const triggerTokenRequest = (
      oauth2: NonNullable<NonNullable<NonNullable<Window['google']>['accounts']>['oauth2']>
    ) => {
      try {
        const tokenClient = oauth2.initTokenClient({
          client_id: trimmedId,
          scope: 'openid email profile',
          callback: async (tokenResponse) => {
            if (tokenResponse.error || !tokenResponse.access_token) {
              if (tokenResponse.error === 'popup_closed_by_user') {
                return;
              }
              if (tokenResponse.error === 'popup_failed_to_open') {
                setErrorMsg(
                  'Cửa sổ Google đăng nhập bị trình duyệt chặn (Popup blocked). Vui lòng cho phép popup để tiếp tục.'
                );
                return;
              }
              setErrorMsg(`Google OAuth báo lỗi: ${tokenResponse.error || 'Đã hủy đăng nhập'}`);
              return;
            }
            setLoading(true);
            try {
              const res = await api.loginWithGoogle({
                access_token: tokenResponse.access_token,
                shop_name: shopName || 'Hộ kinh doanh (Google)',
                tax_code: taxCode || '',
                address: address || 'TP. Hồ Chí Minh, Việt Nam',
              });
              setShowGoogleModal(false);
              onLoginSuccess(
                {
                  owner: res.household?.owner || ownerName,
                  name: res.household?.name || shopName,
                  phone,
                  tax_code: res.household?.tax_code || taxCode,
                  address: res.household?.address || address,
                  email: res.household?.email,
                  picture: res.household?.picture,
                  auth_method: 'google',
                },
                res.message
              );
            } catch (err) {
              setErrorMsg(err instanceof Error ? err.message : 'Xác thực Google thất bại.');
            } finally {
              setLoading(false);
            }
          },
        });

        tokenClient.requestAccessToken({ prompt: 'select_account' });
      } catch (err) {
        console.error('Lỗi khi mở Google popup:', err);
        setErrorMsg('Không thể khởi tạo cửa sổ Google. Vui lòng thử lại.');
      }
    };

    const oauth2 = window.google?.accounts?.oauth2;
    if (oauth2) {
      // Synchronous execution in direct user event loop tick — bypasses popup blocker!
      triggerTokenRequest(oauth2);
      return;
    }

    setLoading(true);
    ensureGoogleScriptLoaded()
      .then((ready) => {
        setLoading(false);
        const lazyOauth2 = window.google?.accounts?.oauth2;
        if (!ready || !lazyOauth2) {
          setErrorMsg(
            'Trình duyệt đang chặn hoặc chưa tải được Google Identity Services. Bạn có thể kiểm tra cài đặt Google OAuth bên dưới.'
          );
          setShowGoogleModal(true);
          return;
        }
        triggerTokenRequest(lazyOauth2);
      })
      .catch(() => {
        setLoading(false);
        setShowGoogleModal(true);
      });
  };

  const handleGoogleButtonClick = () => {
    const activeId = (googleClientId || DEFAULT_GOOGLE_CLIENT_ID).trim();
    launchRealGooglePopup(activeId);
  };

  const handleSaveClientIdAndPopup = (e: React.FormEvent) => {
    e.preventDefault();
    const cleaned = (clientIdInput.trim() || DEFAULT_GOOGLE_CLIENT_ID).trim();
    setErrorMsg(null);
    setGoogleClientId(cleaned);
    launchRealGooglePopup(cleaned);
    api.updateGoogleClientId(cleaned).catch(() => {});
  };

  const formColumn = (
    <div
      className={
        variant === 'embedded'
          ? 'p-6 sm:p-8'
          : 'flex flex-col justify-center p-6 sm:p-8 lg:col-span-6'
      }
    >
      <div className="flex items-start justify-between gap-2">
        <div>
          <h2 className="font-heading text-xl font-bold tracking-tight text-foreground">
            {authMode === 'register' ? 'Mở sổ Hộ kinh doanh mới' : 'Đăng nhập vào sổ Keiki'}
          </h2>
          <p className="mt-1 text-xs leading-relaxed text-muted-foreground">
            Sử dụng tài khoản Google xác minh hoặc Số điện thoại đã đăng ký.
          </p>
        </div>
      </div>

      {/* Primary Google Sign-In */}
      <div className="mt-5 space-y-2">
        <Button
          type="button"
          variant="outline"
          disabled={loading}
          onClick={handleGoogleButtonClick}
          className="h-11 w-full justify-center gap-3 rounded-xl text-sm font-bold text-foreground hover:border-[#4285F4]"
        >
          <svg className="h-5 w-5 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="#4285F4"
              d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17z"
            />
            <path
              fill="#34A853"
              d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24z"
            />
            <path
              fill="#FBBC05"
              d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14z"
            />
            <path
              fill="#EA4335"
              d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96z"
            />
          </svg>
          <span>Tiếp tục với tài khoản Google</span>
        </Button>
        <div className="flex justify-end pt-0.5">
          <button
            type="button"
            onClick={() => {
              setClientIdInput(googleClientId || DEFAULT_GOOGLE_CLIENT_ID);
              setShowGoogleModal(true);
            }}
            className="cursor-pointer text-[11px] text-muted-foreground hover:text-[#2E2396] hover:underline dark:hover:text-indigo-300"
          >
            Tùy chỉnh Google Client ID
          </button>
        </div>
      </div>

      {errorMsg && (
        <div className="mt-3.5 flex items-start gap-2 rounded-xl border border-[#B91C1C]/35 bg-red-50 p-3 text-xs font-medium text-[#B91C1C] dark:border-red-500/35 dark:bg-red-950/50 dark:text-red-300">
          <AppIcon name="warning" className="shrink-0 text-base" />
          <span>{errorMsg}</span>
        </div>
      )}

      <div className="my-5 flex items-center gap-3">
        <Separator className="flex-1" />
        <span className="text-xs font-bold tracking-wider text-muted-foreground uppercase">
          Hoặc dùng Số điện thoại
        </span>
        <Separator className="flex-1" />
      </div>

      <Tabs
        value={authMode}
        onValueChange={(val) => {
          setAuthMode(val as 'login' | 'register');
          setErrorMsg(null);
        }}
        className="mb-4"
      >
        <TabsList className="grid h-10 w-full grid-cols-2 rounded-xl bg-muted p-1">
          <TabsTrigger
            value="login"
            className="cursor-pointer rounded-lg text-xs font-bold data-active:bg-card data-active:text-[#2E2396] dark:data-active:text-indigo-300"
          >
            Đăng nhập
          </TabsTrigger>
          <TabsTrigger
            value="register"
            className="cursor-pointer rounded-lg text-xs font-bold data-active:bg-card data-active:text-[#2E2396] dark:data-active:text-indigo-300"
          >
            Đăng ký HKD mới
          </TabsTrigger>
        </TabsList>
      </Tabs>

      <form onSubmit={handleFormSubmit} className="space-y-3.5">
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
          <div>
            <label className="block text-xs font-bold text-foreground">Số điện thoại</label>
            <Input
              type="tel"
              required
              placeholder="0909 123 456"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              className="mt-1 font-semibold"
            />
          </div>
          <div>
            <label className="block text-xs font-bold text-foreground">
              {authMode === 'register' ? 'Mật khẩu mới (tối thiểu 8 ký tự)' : 'Mật khẩu'}
            </label>
            <Input
              type="password"
              required
              minLength={authMode === 'register' ? 8 : undefined}
              placeholder="Tối thiểu 8 ký tự"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="mt-1 font-semibold"
            />
          </div>
        </div>

        {authMode === 'register' && (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-bold text-foreground">
                  Người đại diện / Chủ hộ
                </label>
                <Input
                  type="text"
                  required
                  placeholder="Nguyễn Minh Tâm"
                  value={ownerName}
                  onChange={(e) => setOwnerName(e.target.value)}
                  className="mt-1"
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-foreground">
                  Tên Doanh nghiệp / Hộ KD
                </label>
                <Input
                  type="text"
                  required
                  placeholder="Cửa hàng Minh Tâm"
                  value={shopName}
                  onChange={(e) => setShopName(e.target.value)}
                  className="mt-1"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label className="block text-xs font-bold text-foreground">
                  Mã số thuế DN / HKD
                </label>
                <Input
                  type="text"
                  placeholder="0318899123"
                  value={taxCode}
                  onChange={(e) => setTaxCode(e.target.value)}
                  className="mt-1 font-mono font-semibold"
                />
              </div>
              <div>
                <label className="block text-xs font-bold text-foreground">
                  Địa chỉ trụ sở / cửa hàng
                </label>
                <Input
                  type="text"
                  placeholder="TP. Hồ Chí Minh"
                  value={address}
                  onChange={(e) => setAddress(e.target.value)}
                  className="mt-1"
                />
              </div>
            </div>
          </>
        )}

        <Button
          type="submit"
          disabled={loading}
          className="mt-2 h-11 w-full rounded-xl text-sm font-bold"
        >
          <AppIcon name={authMode === 'register' ? 'person_add' : 'login'} className="text-lg" />
          {authMode === 'register' ? 'Tạo tài khoản & Mở sổ' : 'Đăng nhập & Mở sổ'}
        </Button>
      </form>
    </div>
  );

  return (
    <>
      {variant === 'embedded' ? (
        <Card className="gap-0 py-0 shadow-xs">{formColumn}</Card>
      ) : (
        <Card className="mx-auto my-6 grid w-full max-w-5xl grid-cols-1 gap-0 py-0 shadow-sm lg:grid-cols-12">
          <div className="notebook-ledger flex flex-col justify-between border-b border-border p-5 pl-6 sm:p-8 lg:col-span-6 lg:border-r lg:border-b-0">
            <div className="sm:pl-10">
              <h1 className="font-heading text-2xl font-extrabold leading-tight tracking-tight text-foreground sm:text-3xl">
                Sổ kế toán tự nhiên dành cho Hộ kinh doanh và SME Việt Nam
              </h1>
              <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
                Chụp hóa đơn giấy, dán biên lai VietQR hoặc đọc giao dịch bằng giọng nói. Keiki
                bóc tách chi tiết, đối chiếu chéo chống trùng lặp và tự động lên sổ thu chi – tồn kho rõ ràng.
              </p>

              <div className="mt-6 space-y-2.5 rounded-xl border border-border/60 bg-card/95 p-4">
                <div className="flex items-center gap-1.5 text-xs font-bold text-[#2E2396] dark:text-indigo-300">
                  <AppIcon name="lock" className="text-base" />
                  Chuẩn bảo mật sổ sách hộ kinh doanh
                </div>
                <ul className="space-y-2 text-xs leading-relaxed text-muted-foreground">
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-[#0B6E54] dark:text-emerald-400" />
                    <span>
                      <strong className="text-foreground">Cô lập dữ liệu từng hộ:</strong> Chứng từ
                      và sổ sách tách biệt hoàn toàn theo mã hộ / tài khoản đăng nhập.
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-[#0B6E54] dark:text-emerald-400" />
                    <span>
                      <strong className="text-foreground">Xác thực chặt chẽ:</strong> Google OAuth
                      2.0 đã xác minh email hoặc SĐT + mật khẩu băm <code>scrypt</code> + Cookie{' '}
                      <code>HttpOnly</code>.
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-[#0B6E54] dark:text-emerald-400" />
                    <span>
                      <strong className="text-foreground">Xuất Excel sạch công thức:</strong> Đầy
                      đủ trọn bộ sổ thu chi, hàng hóa, dòng tiền và gói ZIP chứng từ phục vụ vay vốn ngân hàng.
                    </span>
                  </li>
                </ul>
              </div>
            </div>

            <div className="mt-6 flex items-center gap-2 border-t border-border pt-4 text-xs text-muted-foreground sm:ml-10">
              <AppIcon name="verified_user" className="text-lg text-[#0B6E54] dark:text-emerald-400" />
              <span>
                Vận hành trên hạ tầng <strong className="text-foreground">Google Cloud</strong> &amp;{' '}
                <strong className="text-foreground">Gemini API</strong>.
              </span>
            </div>
          </div>

          {formColumn}
        </Card>
      )}

      {/* Google OAuth 2.0 Client ID Modal */}
      <Dialog open={showGoogleModal} onOpenChange={setShowGoogleModal}>
        <DialogContent className="max-h-[90vh] overflow-y-auto p-0 sm:max-w-lg">
          <DialogHeader className="border-b border-border bg-muted/60 px-6 py-4">
            <div className="flex items-center gap-2.5 pr-6">
              <svg className="h-5 w-5 shrink-0" viewBox="0 0 24 24" aria-hidden="true">
                <path
                  fill="#4285F4"
                  d="M23.745 12.27c0-.7-.06-1.4-.19-2.07H12v4.51h6.6c-.29 1.52-1.14 2.82-2.4 3.68v3.05h3.88c2.27-2.09 3.665-5.17 3.665-9.17z"
                />
                <path
                  fill="#34A853"
                  d="M12 24c3.24 0 5.95-1.08 7.93-2.91l-3.88-3.05c-1.08.72-2.45 1.16-4.05 1.16-3.12 0-5.77-2.11-6.72-4.96H1.29v3.14C3.26 21.3 7.31 24 12 24z"
                />
                <path
                  fill="#FBBC05"
                  d="M5.28 14.24c-.24-.72-.38-1.49-.38-2.24s.14-1.52.38-2.24V6.62H1.29C.47 8.24 0 10.06 0 12s.47 3.76 1.29 5.38l3.99-3.14z"
                />
                <path
                  fill="#EA4335"
                  d="M12 4.75c1.77 0 3.35.61 4.6 1.8l3.42-3.42C17.95 1.19 15.24 0 12 0 7.31 0 3.26 2.7 1.29 6.62l3.99 3.14c.95-2.85 3.6-4.96 6.72-4.96z"
                />
              </svg>
              <div>
                <DialogTitle className="font-bold text-foreground">
                  Đăng nhập bằng Google vào Keiki
                </DialogTitle>
                <DialogDescription className="mt-0.5 text-xs text-muted-foreground">
                  Kết nối tài khoản Google Workspace / Gmail hộ kinh doanh.
                </DialogDescription>
              </div>
            </div>
          </DialogHeader>

          <div className="space-y-5 p-6">
            <form onSubmit={handleSaveClientIdAndPopup} className="space-y-2">
              <p className="text-xs font-bold text-[#2E2396] dark:text-indigo-300">
                Đăng nhập với Google OAuth 2.0 Client ID
              </p>
              <p className="text-xs leading-relaxed text-muted-foreground">
                Nhập Client ID dạng <code>*.apps.googleusercontent.com</code> để mở cửa sổ đăng nhập
                chính thức của Google.
              </p>
              <div className="mt-2 flex flex-col gap-2 sm:flex-row">
                <Input
                  type="text"
                  value={clientIdInput}
                  onChange={(e) => setClientIdInput(e.target.value)}
                  placeholder={DEFAULT_GOOGLE_CLIENT_ID}
                  className="h-9 flex-1 bg-card font-mono text-xs"
                />
                <Button type="submit" size="sm" className="h-9 shrink-0 px-4 text-xs font-bold">
                  Mở Popup Google
                </Button>
              </div>
            </form>
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

import React, { useEffect, useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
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
            error_callback?: (err: { type?: string; message?: string }) => void;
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

  // Forgot-password 2-step OTP flow
  const [forgotStep, setForgotStep] = useState<'none' | 'request' | 'confirm'>('none');
  const [resetOtp, setResetOtp] = useState('');
  const [resetPassword, setResetPassword] = useState('');
  const [resetPasswordConfirm, setResetPasswordConfirm] = useState('');
  const [infoMsg, setInfoMsg] = useState<string | null>(null);

  const [googleClientId, setGoogleClientId] = useState(DEFAULT_GOOGLE_CLIENT_ID);
  const uid = useId();
  const otpPhoneId = `${uid}-otp-phone`;
  const confirmPhoneId = `${uid}-confirm-phone`;
  const confirmOtpId = `${uid}-confirm-otp`;
  const resetPwdId = `${uid}-reset-pwd`;
  const resetPwdConfirmId = `${uid}-reset-pwd-confirm`;
  const authPhoneId = `${uid}-auth-phone`;
  const authPwdId = `${uid}-auth-pwd`;
  const ownerId = `${uid}-owner`;
  const shopId = `${uid}-shop`;
  const taxCodeId = `${uid}-tax-code`;
  const addressId = `${uid}-address`;
  const [googleEnabled, setGoogleEnabled] = useState(true);
  const [requireRegisterOtp, setRequireRegisterOtp] = useState(false);
  const [otpProviderConfigured, setOtpProviderConfigured] = useState(false);
  const [registerOtp, setRegisterOtp] = useState('');
  const [otpSending, setOtpSending] = useState(false);
  const gsiPollTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setAuthMode(initialMode);
  }, [initialMode]);

  useEffect(() => {
    let active = true;
    if (variant === 'page') {
      void ensureGoogleScriptLoaded();
    }
    api
      .getSettingsStatus()
      .then((st) => {
        if (!active) return;
        const cid = (st.google_client_id ?? '').trim();
        if (typeof st.google_client_id === 'string') {
          setGoogleClientId(cid);
          setGoogleEnabled(cid.endsWith('.apps.googleusercontent.com'));
        }
        setRequireRegisterOtp(Boolean(st.require_register_otp));
        const otpReady =
          typeof st.otp_available === 'boolean'
            ? st.otp_available
            : Boolean(st.otp_provider_configured);
        setOtpProviderConfigured(otpReady);
      })
      .catch(() => {});
    return () => {
      active = false;
      if (gsiPollTimerRef.current) {
        window.clearInterval(gsiPollTimerRef.current);
        gsiPollTimerRef.current = null;
      }
    };
  }, [variant]);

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
      if (requireRegisterOtp && registerOtp.trim().length !== 6) {
        setErrorMsg('Vui lòng bấm "Nhận mã OTP" và nhập đủ 6 chữ số xác thực SĐT.');
        return;
      }
      setLoading(true);
      try {
        const res = await api.registerHousehold({
          phone,
          password,
          owner: ownerName,
          name: shopName,
          tax_code: taxCode,
          address,
          otp_code: requireRegisterOtp ? registerOtp.trim() : undefined,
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

  const handleSendRegisterOtp = async () => {
    setErrorMsg(null);
    setInfoMsg(null);
    if (phone.replace(/\D/g, '').length < 8) {
      setErrorMsg('Vui lòng nhập số điện thoại hợp lệ trước khi nhận mã OTP.');
      return;
    }
    setOtpSending(true);
    try {
      const res = await api.sendPhoneOtp(phone, 'register');
      setInfoMsg(res.message);
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Không thể gửi mã OTP lúc này.');
    } finally {
      setOtpSending(false);
    }
  };

  const handleRequestOtp = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    setLoading(true);
    try {
      const res = await api.requestForgotPasswordOtp(phone);
      setInfoMsg(res.message);
      setForgotStep('confirm');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Không thể gửi mã OTP lúc này.');
    } finally {
      setLoading(false);
    }
  };

  const handleConfirmPasswordReset = async (e: React.FormEvent) => {
    e.preventDefault();
    setErrorMsg(null);
    setInfoMsg(null);
    if (resetPassword.length < 8) {
      setErrorMsg('Mật khẩu mới phải có ít nhất 8 ký tự.');
      return;
    }
    if (resetPassword !== resetPasswordConfirm) {
      setErrorMsg('Mật khẩu xác nhận chưa trùng khớp.');
      return;
    }
    setLoading(true);
    try {
      const res = await api.confirmForgotPasswordReset({
        phone,
        otp_code: resetOtp.trim(),
        new_password: resetPassword,
      });
      setForgotStep('none');
      setResetOtp('');
      setResetPassword('');
      setResetPasswordConfirm('');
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
      setErrorMsg(err instanceof Error ? err.message : 'Đặt lại mật khẩu thất bại.');
    } finally {
      setLoading(false);
    }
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
        if (gsiPollTimerRef.current) window.clearInterval(gsiPollTimerRef.current);
        gsiPollTimerRef.current = window.setInterval(() => {
          checks += 1;
          if (window.google?.accounts?.oauth2) {
            if (gsiPollTimerRef.current) {
              window.clearInterval(gsiPollTimerRef.current);
              gsiPollTimerRef.current = null;
            }
            resolve(true);
          } else if (checks > 25) {
            if (gsiPollTimerRef.current) {
              window.clearInterval(gsiPollTimerRef.current);
              gsiPollTimerRef.current = null;
            }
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
    setInfoMsg(null);
    const trimmedId = (activeClientId || '').trim();

    if (!googleEnabled || !trimmedId.endsWith('.apps.googleusercontent.com')) {
      setErrorMsg(
        'Tính năng đăng nhập Google hiện chưa sẵn sàng trên máy chủ. Vui lòng đăng nhập bằng số điện thoại hoặc thử lại sau.'
      );
      return;
    }

    const triggerTokenRequest = (
      oauth2: NonNullable<NonNullable<NonNullable<Window['google']>['accounts']>['oauth2']>
    ) => {
      try {
        const tokenClient = oauth2.initTokenClient({
          client_id: trimmedId,
          scope: 'openid email profile',
          error_callback: (err) => {
            if (err?.type === 'popup_closed') return;
            if (err?.type === 'popup_failed_to_open') {
              setErrorMsg(
                'Cửa sổ Google đăng nhập bị trình duyệt chặn (Popup blocked). Vui lòng cho phép popup hoặc bấm lại nút Google.'
              );
              return;
            }
            setErrorMsg('Không thể mở cửa sổ đăng nhập Google. Vui lòng thử lại.');
          },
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
                address: address || 'Việt Nam',
              });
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
            'Không thể kết nối dịch vụ đăng nhập Google lúc này. Vui lòng kiểm tra kết nối mạng hoặc đăng nhập bằng số điện thoại.'
          );
          return;
        }
        setInfoMsg('Đã tải xong cổng Google — vui lòng bấm lại nút Google một lần nữa để mở cửa sổ đăng nhập.');
      })
      .catch(() => {
        setLoading(false);
        setErrorMsg(
          'Không thể mở cửa sổ đăng nhập Google. Vui lòng thử lại hoặc đăng nhập bằng số điện thoại.'
        );
      });
  };

  const handleGoogleButtonClick = () => {
    launchRealGooglePopup(googleClientId);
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
      {googleEnabled && (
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
        </div>
      )}

      {errorMsg && (
        <div
          role="alert"
          className="mt-3.5 flex items-start gap-2 rounded-xl border border-crimson-ink/35 bg-red-50 p-3 text-xs font-medium text-crimson-ink dark:border-red-500/35 dark:bg-red-950/50"
        >
          <AppIcon name="warning" className="shrink-0 text-base" />
          <span>{errorMsg}</span>
        </div>
      )}

      {infoMsg && (
        <div
          role="status"
          className="mt-3.5 flex items-start gap-2 rounded-xl border border-emerald-ink/35 bg-emerald-50 p-3 text-xs font-medium text-emerald-ink dark:border-emerald-500/35 dark:bg-emerald-950/50"
        >
          <AppIcon name="check_circle" className="shrink-0 text-base" />
          <span>{infoMsg}</span>
        </div>
      )}

      <div className="my-5 flex items-center gap-3">
        <Separator className="flex-1" />
        <span className="text-xs font-bold tracking-wider text-muted-foreground uppercase">
          {forgotStep === 'none' ? 'Hoặc dùng Số điện thoại' : 'Khôi phục mật khẩu qua OTP'}
        </span>
        <Separator className="flex-1" />
      </div>

      {forgotStep !== 'none' ? (
        <div className="space-y-3.5">
          {forgotStep === 'request' ? (
            <form onSubmit={handleRequestOtp} className="space-y-3.5">
              <div>
                <label htmlFor={otpPhoneId} className="block text-xs font-bold text-foreground">
                  Số điện thoại đã đăng ký
                </label>
                <Input
                  id={otpPhoneId}
                  type="tel"
                  autoComplete="tel"
                  required
                  placeholder="Nhập số điện thoại của anh/chị"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="mt-1 font-semibold"
                />
                <p className="mt-1.5 text-xs leading-relaxed text-muted-foreground">
                  Keiki sẽ gửi mã xác thực OTP gồm 6 chữ số (hiệu lực 5 phút) để anh/chị đặt lại mật khẩu mới.
                </p>
              </div>
              <Button
                type="submit"
                disabled={loading}
                className="h-11 w-full rounded-xl text-sm font-bold"
              >
                <AppIcon name="send" className="text-base" />
                {loading ? 'Đang gửi mã OTP...' : 'Gửi mã xác thực OTP'}
              </Button>
            </form>
          ) : (
            <form onSubmit={handleConfirmPasswordReset} className="space-y-3.5">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor={confirmPhoneId} className="block text-xs font-bold text-foreground">
                    Số điện thoại
                  </label>
                  <Input
                    id={confirmPhoneId}
                    type="tel"
                    autoComplete="tel"
                    required
                    value={phone}
                    onChange={(e) => setPhone(e.target.value)}
                    className="mt-1 font-semibold"
                  />
                </div>
                <div>
                  <label htmlFor={confirmOtpId} className="block text-xs font-bold text-foreground">
                    Mã OTP (6 chữ số)
                  </label>
                  <Input
                    id={confirmOtpId}
                    type="text"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                    required
                    maxLength={6}
                    placeholder="Nhập 6 số OTP"
                    value={resetOtp}
                    onChange={(e) => setResetOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    className="mt-1 font-mono text-base font-bold tracking-widest"
                  />
                </div>
              </div>
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <div>
                  <label htmlFor={resetPwdId} className="block text-xs font-bold text-foreground">
                    Mật khẩu mới (tối thiểu 8 ký tự)
                  </label>
                  <Input
                    id={resetPwdId}
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    placeholder="Nhập mật khẩu mới"
                    value={resetPassword}
                    onChange={(e) => setResetPassword(e.target.value)}
                    className="mt-1 font-semibold"
                  />
                </div>
                <div>
                  <label htmlFor={resetPwdConfirmId} className="block text-xs font-bold text-foreground">
                    Nhập lại mật khẩu mới
                  </label>
                  <Input
                    id={resetPwdConfirmId}
                    type="password"
                    autoComplete="new-password"
                    required
                    minLength={8}
                    placeholder="Xác nhận mật khẩu mới"
                    value={resetPasswordConfirm}
                    onChange={(e) => setResetPasswordConfirm(e.target.value)}
                    className="mt-1 font-semibold"
                  />
                </div>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-2 pt-1">
                <button
                  type="button"
                  disabled={loading}
                  onClick={() => {
                    setForgotStep('request');
                    setErrorMsg(null);
                  }}
                  className="min-h-8 cursor-pointer text-xs font-bold text-brand-ink hover:underline"
                >
                  Gửi lại mã OTP khác
                </button>
              </div>
              <Button
                type="submit"
                disabled={loading}
                className="h-11 w-full rounded-xl text-sm font-bold"
              >
                <AppIcon name="lock" className="text-base" />
                {loading ? 'Đang cập nhật mật khẩu...' : 'Đặt lại mật khẩu & Đăng nhập'}
              </Button>
            </form>
          )}
          <div className="text-center">
            <button
              type="button"
              onClick={() => {
                setForgotStep('none');
                setErrorMsg(null);
                setInfoMsg(null);
              }}
              className="min-h-9 cursor-pointer px-3 text-xs font-semibold text-muted-foreground hover:text-foreground hover:underline"
            >
              ← Quay lại đăng nhập
            </button>
          </div>
        </div>
      ) : (
        <>
          <Tabs
            value={authMode}
            onValueChange={(val) => {
              setAuthMode(val as 'login' | 'register');
              setErrorMsg(null);
              setInfoMsg(null);
            }}
            className="mb-4"
          >
            <TabsList className="grid h-10 w-full grid-cols-2 rounded-xl bg-muted p-1">
              <TabsTrigger
                value="login"
                className="cursor-pointer rounded-lg text-xs font-bold data-active:bg-card data-active:text-brand-ink"
              >
                Đăng nhập
              </TabsTrigger>
              <TabsTrigger
                value="register"
                className="cursor-pointer rounded-lg text-xs font-bold data-active:bg-card data-active:text-brand-ink"
              >
                Đăng ký HKD mới
              </TabsTrigger>
            </TabsList>
          </Tabs>

          <form onSubmit={handleFormSubmit} className="space-y-3.5">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div>
                <label htmlFor={authPhoneId} className="block text-xs font-bold text-foreground">
                  Số điện thoại
                </label>
                <Input
                  id={authPhoneId}
                  type="tel"
                  autoComplete="tel"
                  required
                  placeholder="Nhập số điện thoại"
                  value={phone}
                  onChange={(e) => setPhone(e.target.value)}
                  className="mt-1 font-semibold"
                />
              </div>
              <div>
                <div className="flex items-center justify-between gap-2">
                  <label htmlFor={authPwdId} className="block text-xs font-bold text-foreground">
                    {authMode === 'register' ? 'Mật khẩu mới (tối thiểu 8 ký tự)' : 'Mật khẩu'}
                  </label>
                  {authMode === 'login' && (
                    <button
                      type="button"
                      onClick={() => {
                        if (!otpProviderConfigured) {
                          setErrorMsg(
                            'Máy chủ hiện chưa bật cổng gửi SMS/Zalo OTP tự động. Vui lòng đăng nhập bằng Google hoặc liên hệ quản trị viên để cấp lại mật khẩu.'
                          );
                          return;
                        }
                        setForgotStep('request');
                        setErrorMsg(null);
                        setInfoMsg(null);
                      }}
                      className="min-h-7 cursor-pointer px-1 text-xs font-bold text-brand-ink hover:underline"
                    >
                      Quên mật khẩu?
                    </button>
                  )}
                </div>
                <Input
                  id={authPwdId}
                  type="password"
                  autoComplete={authMode === 'register' ? 'new-password' : 'current-password'}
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
                    <label htmlFor={ownerId} className="block text-xs font-bold text-foreground">
                      Người đại diện / Chủ hộ
                    </label>
                    <Input
                      id={ownerId}
                      type="text"
                      autoComplete="name"
                      required
                      placeholder="Nhập họ và tên chủ hộ"
                      value={ownerName}
                      onChange={(e) => setOwnerName(e.target.value)}
                      className="mt-1"
                    />
                  </div>
                  <div>
                    <label htmlFor={shopId} className="block text-xs font-bold text-foreground">
                      Tên Doanh nghiệp / Hộ KD
                    </label>
                    <Input
                      id={shopId}
                      type="text"
                      autoComplete="organization"
                      required
                      placeholder="Nhập tên cửa hàng / hộ kinh doanh"
                      value={shopName}
                      onChange={(e) => setShopName(e.target.value)}
                      className="mt-1"
                    />
                  </div>
                </div>

                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div>
                    <label htmlFor={taxCodeId} className="block text-xs font-bold text-foreground">
                      Mã số thuế DN / HKD
                    </label>
                    <Input
                      id={taxCodeId}
                      type="text"
                      placeholder="Mã số thuế (không bắt buộc)"
                      value={taxCode}
                      onChange={(e) => setTaxCode(e.target.value)}
                      className="mt-1 font-mono font-semibold"
                    />
                  </div>
                  <div>
                    <label htmlFor={addressId} className="block text-xs font-bold text-foreground">
                      Địa chỉ trụ sở / cửa hàng
                    </label>
                    <Input
                      id={addressId}
                      type="text"
                      autoComplete="street-address"
                      placeholder="Nhập địa chỉ kinh doanh"
                      value={address}
                      onChange={(e) => setAddress(e.target.value)}
                      className="mt-1"
                    />
                  </div>
                </div>

                {requireRegisterOtp && (
                  <div className="rounded-xl border border-border bg-muted/45 p-3">
                    <label className="block text-xs font-bold text-foreground">
                      Mã xác thực SĐT (OTP 6 chữ số)
                    </label>
                    <div className="mt-1.5 flex gap-2">
                      <Input
                        type="text"
                        inputMode="numeric"
                        required
                        maxLength={6}
                        placeholder="Nhập 6 số OTP"
                        value={registerOtp}
                        onChange={(e) => setRegisterOtp(e.target.value.replace(/\D/g, '').slice(0, 6))}
                        className="font-mono text-sm font-bold tracking-widest"
                      />
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={otpSending || loading}
                        onClick={handleSendRegisterOtp}
                        className="shrink-0 text-xs font-bold"
                      >
                        {otpSending ? 'Đang gửi...' : 'Nhận mã OTP'}
                      </Button>
                    </div>
                  </div>
                )}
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
        </>
      )}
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
                Sổ kế toán tự nhiên cho Hộ kinh doanh và SME Việt Nam
              </h1>
              <p className="mt-3 text-sm leading-relaxed text-muted-foreground">
                Chụp hóa đơn giấy, dán biên lai VietQR hoặc đọc giao dịch bằng giọng nói. Keiki
                tách từng dòng hàng, đối chiếu chống trùng lặp và lên sổ thu chi rõ ràng.
              </p>

              <div className="mt-6 space-y-2.5 rounded-xl border border-border/60 bg-card/95 p-4">
                <div className="flex items-center gap-1.5 text-xs font-bold text-brand-ink">
                  <AppIcon name="lock" className="text-base" />
                  Bảo mật dữ liệu theo từng hộ kinh doanh
                </div>
                <ul className="space-y-2 text-xs leading-relaxed text-muted-foreground">
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-emerald-ink" />
                    <span>
                      Chứng từ và sổ kế toán của mỗi cửa hàng được lưu tách biệt hoàn toàn theo tài khoản đăng nhập.
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-emerald-ink" />
                    <span>
                      Xác thực qua tài khoản Google đã xác minh hoặc số điện thoại với mật khẩu mã hóa an toàn.
                    </span>
                  </li>
                  <li className="flex items-start gap-2">
                    <AppIcon name="check" className="mt-0.5 text-sm text-emerald-ink" />
                    <span>
                      Xuất trọn bộ sổ thu chi, tồn kho và gói ảnh hóa đơn ZIP phục vụ đối soát và vay vốn ngân hàng.
                    </span>
                  </li>
                </ul>
              </div>
            </div>

            <div className="mt-6 flex items-center gap-2 border-t border-border pt-4 text-xs text-muted-foreground sm:ml-10">
              <AppIcon name="verified_user" className="text-lg text-emerald-ink" />
              <span>
                Vận hành trên hạ tầng <strong className="text-foreground">Google Cloud</strong> &amp;{' '}
                <strong className="text-foreground">Gemini API</strong>.
              </span>
            </div>
          </div>

          {formColumn}
        </Card>
      )}
    </>
  );
}

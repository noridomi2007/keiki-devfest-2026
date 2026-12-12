import type {
  AgentChatResponse,
  DocumentKind,
  HouseholdProfilePayload,
  JobRecord,
  PeriodLockState,
  ReportResponse,
  SettingsStatus,
  Transaction,
} from '../types/contract';

import { getLocalMonthIso } from '../utils/money';

export class HttpError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.name = 'HttpError';
    this.status = status;
  }
}

function extractApiErrorMessage(errBody: unknown, fallback: string): string {
  if (!errBody || typeof errBody !== 'object') return fallback;
  const obj = errBody as Record<string, unknown>;
  const nested = obj.error as Record<string, unknown> | undefined;
  if (nested && typeof nested.message === 'string' && nested.message.trim()) {
    return nested.message;
  }
  const detail = obj.detail;
  if (typeof detail === 'string' && detail.trim()) {
    return detail;
  }
  if (Array.isArray(detail) && detail.length > 0) {
    const first = detail[0] as Record<string, unknown> | string;
    if (typeof first === 'string' && first.trim()) return first;
    if (first && typeof first === 'object' && typeof first.msg === 'string') {
      const loc = Array.isArray(first.loc) ? first.loc.filter((p) => p !== 'body').join('.') : '';
      return loc ? `Dữ liệu chưa hợp lệ (${loc}): ${first.msg}` : first.msg;
    }
  }
  return fallback;
}

async function requestJson<T>(url: string, init?: RequestInit): Promise<T> {
  const defaultHeaders: HeadersInit | undefined =
    typeof init?.body === 'string' ? { 'Content-Type': 'application/json' } : undefined;
  const res = await fetch(url, {
    credentials: 'same-origin',
    ...init,
    headers: {
      ...defaultHeaders,
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    if (res.status === 401 && !url.startsWith('/api/auth/') && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('keiki:unauthorized'));
    }
    let msg = `Lỗi kết nối (${res.status})`;
    try {
      const errBody = await res.json();
      msg = extractApiErrorMessage(errBody, msg);
    } catch {
      // ignore json parse error
    }
    throw new HttpError(msg, res.status);
  }
  if (res.status === 204) {
    return undefined as T;
  }
  return (await res.json()) as T;
}

export async function downloadAuthorizedFile(url: string, fallbackFilename: string): Promise<void> {
  const res = await fetch(url, { credentials: 'same-origin' });
  if (!res.ok) {
    if (res.status === 401 && typeof window !== 'undefined') {
      window.dispatchEvent(new CustomEvent('keiki:unauthorized'));
    }
    let msg = `Không thể tải tệp (${res.status})`;
    try {
      const errBody = await res.json();
      msg = extractApiErrorMessage(errBody, msg);
    } catch {
      // ignore non-JSON body
    }
    throw new HttpError(msg, res.status);
  }

  let filename = fallbackFilename;
  const disp = res.headers.get('content-disposition') || '';
  const utf8Match = /filename\*=UTF-8''([^;]+)/i.exec(disp);
  const plainMatch = /filename="?([^";]+)"?/i.exec(disp);
  if (utf8Match?.[1]) {
    try {
      filename = decodeURIComponent(utf8Match[1].trim());
    } catch {
      filename = utf8Match[1].trim();
    }
  } else if (plainMatch?.[1]) {
    filename = plainMatch[1].trim();
  }

  const blob = await res.blob();
  const objectUrl = URL.createObjectURL(blob);
  try {
    const a = document.createElement('a');
    a.href = objectUrl;
    a.download = filename;
    a.style.display = 'none';
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
  } finally {
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  }
}

export interface HouseholdLoginPayload {
  owner?: string;
  name?: string;
  phone: string;
  password?: string;
  tax_code?: string;
  address?: string;
  email?: string;
  picture?: string;
  auth_method: 'google' | 'phone';
}

export interface HouseholdRegisterPayload {
  phone: string;
  password: string;
  owner: string;
  name: string;
  tax_code?: string;
  address?: string;
  otp_code?: string;
}

export const api = {
  getSettingsStatus: () => requestJson<SettingsStatus>('/api/settings/status'),

  registerHousehold: (payload: HouseholdRegisterPayload) =>
    requestJson<{ status: string; household: SettingsStatus['household']; message: string }>(
      '/api/auth/register',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  loginHousehold: (payload: HouseholdLoginPayload) =>
    requestJson<{ status: string; household: SettingsStatus['household']; message: string }>(
      '/api/auth/login',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  logout: () =>
    requestJson<{ status: string; message: string }>('/api/auth/logout', {
      method: 'POST',
    }),

  loginWithGoogle: (payload: {
    access_token?: string;
    credential?: string;
    email?: string;
    name?: string;
    picture?: string;
    shop_name?: string;
    tax_code?: string;
    address?: string;
  }) =>
    requestJson<{ status: string; household: SettingsStatus['household']; message: string }>(
      '/api/auth/google',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }
    ),

  updateGoogleClientId: (google_client_id: string) =>
    requestJson<{ status: string; google_client_id: string; message: string }>(
      '/api/settings/google-client-id',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ google_client_id }),
      }
    ),

  updateApiKey: (gemini_api_key: string, gemini_model = 'gemini-3.5-flash-lite') =>
    requestJson<{ status: string; gemini_configured: boolean; message: string }>(
      '/api/settings/apikey',
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ gemini_api_key, gemini_model }),
      }
    ),

  uploadDocument: (file: File | Blob, kind: DocumentKind, filename?: string) => {
    const form = new FormData();
    form.append('file', file, filename || (file instanceof File ? file.name : `upload_${Date.now()}`));
    form.append('kind', kind);
    return requestJson<{ document_id: string; job_id: string }>('/api/documents', {
      method: 'POST',
      body: form,
    });
  },

  submitVoiceText: (transcript: string) =>
    requestJson<{ document_id: string; job_id: string }>('/api/documents/voice-text', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ transcript }),
    }),

  getJob: (jobId: string) => requestJson<JobRecord>(`/api/jobs/${jobId}`),

  listTransactions: (params?: { status?: string; type?: string; from?: string; to?: string }) => {
    const search = new URLSearchParams();
    if (params?.status) search.set('status', params.status);
    if (params?.type) search.set('type', params.type);
    if (params?.from) search.set('from', params.from);
    if (params?.to) search.set('to', params.to);
    const qs = search.toString();
    return requestJson<{ items: Transaction[]; total: number }>(
      `/api/transactions${qs ? `?${qs}` : ''}`
    );
  },

  createManualTransaction: (payload: {
    date: string;
    type: 'revenue' | 'expense';
    category?: string;
    tax_group?: string;
    payment_method?: 'cash' | 'transfer';
    amount_vnd: number;
    counterparty?: string;
  }) =>
    requestJson<Transaction>('/api/transactions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  patchTransaction: (txId: string, payload: Partial<Transaction>) =>
    requestJson<Transaction>(`/api/transactions/${txId}`, {
      method: 'PATCH',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    }),

  confirmTransaction: (txId: string, mergeIntoDuplicate = false) =>
    requestJson<Transaction>(`/api/transactions/${txId}/confirm`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ merge_into_duplicate: mergeIntoDuplicate }),
    }),

  rejectTransaction: (txId: string, reason?: string) =>
    requestJson<Transaction>(`/api/transactions/${txId}/reject`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ reason }),
    }),

  deleteTransaction: (txId: string) =>
    requestJson<void>(`/api/transactions/${txId}`, {
      method: 'DELETE',
    }),

  getReport: (month = getLocalMonthIso()) =>
    requestJson<ReportResponse>(`/api/report?period=month&anchor=${encodeURIComponent(month)}-12`),

  lockPeriod: (month: string, reason = '') =>
    requestJson<PeriodLockState>('/api/report/lock', {
      method: 'POST',
      body: JSON.stringify({ month, reason }),
    }),

  unlockPeriod: (month: string, reason = '') =>
    requestJson<PeriodLockState>('/api/report/unlock', {
      method: 'POST',
      body: JSON.stringify({ month, reason }),
    }),

  clearApiKey: () =>
    requestJson<{ status: string; message: string }>('/api/settings/apikey', {
      method: 'DELETE',
    }),

  updateHouseholdProfile: (payload: HouseholdProfilePayload) =>
    requestJson<{ status: string; household: SettingsStatus['household'] }>(
      '/api/household/profile',
      {
        method: 'PATCH',
        body: JSON.stringify(payload),
      },
    ),

  changePassword: (current_password: string, new_password: string) =>
    requestJson<{ status: string; message: string }>('/api/auth/change-password', {
      method: 'POST',
      body: JSON.stringify({ current_password, new_password }),
    }),

  requestForgotPasswordOtp: (phone: string) =>
    requestJson<{ status: string; channel: string; expires_in_seconds: number; message: string }>(
      '/api/auth/forgot-password/request',
      {
        method: 'POST',
        body: JSON.stringify({ phone }),
      }
    ),

  sendPhoneOtp: (phone: string, purpose: 'register' | 'reset' = 'register') =>
    requestJson<{ status: string; channel: string; expires_in_seconds: number; message: string }>(
      '/api/auth/otp/send',
      {
        method: 'POST',
        body: JSON.stringify({ phone, purpose }),
      }
    ),

  confirmForgotPasswordReset: (payload: {
    phone: string;
    otp_code: string;
    new_password: string;
  }) =>
    requestJson<{ status: string; household: SettingsStatus['household']; message: string }>(
      '/api/auth/forgot-password/confirm',
      {
        method: 'POST',
        body: JSON.stringify(payload),
      }
    ),

  restoreTransaction: (txId: string) =>
    requestJson<Transaction>(`/api/transactions/${txId}/restore`, {
      method: 'POST',
    }),

  chatWithAgent: (
    message: string,
    month = getLocalMonthIso(),
    history?: Array<{ role: 'user' | 'agent'; text: string }>
  ) =>
    requestJson<AgentChatResponse>('/api/agent/chat', {
      method: 'POST',
      body: JSON.stringify({ message, month, history }),
    }),

  getTelegramStatus: () =>
    requestJson<import('../types/contract').TelegramStatus>('/api/telegram/status'),

  createTelegramLinkCode: () =>
    requestJson<import('../types/contract').TelegramLinkCodeResponse>('/api/telegram/link-code', {
      method: 'POST',
    }),

  unlinkTelegram: () =>
    requestJson<{ status: string; unlinked: boolean; message: string }>('/api/telegram/unlink', {
      method: 'POST',
    }),

  toggleTelegramDailySummary: (enabled: boolean) =>
    requestJson<{ status: string; daily_summary_enabled: boolean; daily_summary_hour: number }>(
      '/api/telegram/daily-summary',
      {
        method: 'POST',
        body: JSON.stringify({ enabled }),
      }
    ),

  getHouseholdBackupUrl: () => '/api/household/backup',

  restoreHouseholdBackup: (payload: {
    household?: Record<string, unknown> | null;
    transactions: Array<Record<string, unknown>>;
    locked_periods?: Record<string, unknown>;
  }) =>
    requestJson<{
      status: string;
      restored_transactions: number;
      restored_locks: number;
      household: SettingsStatus['household'];
      message: string;
    }>('/api/household/restore', {
      method: 'POST',
      body: JSON.stringify(payload),
    }),
};

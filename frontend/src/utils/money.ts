export function formatVnd(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return '0 đ';
  }
  return `${Math.round(amount).toLocaleString('vi-VN')} đ`;
}

/**
 * Parse a VND input string safely without 10x decimal inflation.
 * Supports plain integers/decimals ("150000", "150000.00"), Vietnamese thousands ("1.250.000", "1.250.000,00"),
 * and comma-grouped numbers ("1,250,000.50"). Returns NaN for invalid inputs.
 */
export function parseVndInput(raw: string | number | null | undefined): number {
  if (typeof raw === 'number') {
    return Number.isFinite(raw) ? Math.round(raw) : Number.NaN;
  }
  const s = (raw ?? '').replace(/\s+/g, '').replace(/₫|đ|vnd/gi, '').trim();
  if (!s) return Number.NaN;
  if (/^-?\d{1,3}(\.\d{3})+(,\d{1,2})?$/.test(s)) {
    const n = Number(s.replace(/\./g, '').replace(',', '.'));
    return Number.isFinite(n) ? Math.round(n) : Number.NaN;
  }
  if (/^-?\d{1,3}(,\d{3})+(\.\d{1,2})?$/.test(s)) {
    const n = Number(s.replace(/,/g, ''));
    return Number.isFinite(n) ? Math.round(n) : Number.NaN;
  }
  if (/^-?\d+([.,]\d+)?$/.test(s)) {
    const n = Number(s.replace(',', '.'));
    return Number.isFinite(n) ? Math.round(n) : Number.NaN;
  }
  return Number.NaN;
}

export function formatDateVi(isoDate: string | null | undefined): string {
  if (!isoDate) return '';
  const parts = isoDate.split('-');
  if (parts.length !== 3) return isoDate;
  return `${parts[2]}/${parts[1]}/${parts[0]}`;
}

const VN_OFFSET_MS = 7 * 60 * 60 * 1000;

export function todayVietnamIso(now: Date = new Date()): string {
  const vn = new Date(now.getTime() + VN_OFFSET_MS);
  const y = vn.getUTCFullYear();
  const m = String(vn.getUTCMonth() + 1).padStart(2, '0');
  const d = String(vn.getUTCDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

export function currentMonthVietnam(now: Date = new Date()): string {
  return todayVietnamIso(now).slice(0, 7);
}

export function getLocalTodayIso(): string {
  return todayVietnamIso();
}

export function getLocalMonthIso(): string {
  return currentMonthVietnam();
}

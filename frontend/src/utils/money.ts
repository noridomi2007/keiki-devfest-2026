export function formatVnd(amount: number | null | undefined): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) {
    return '0 đ';
  }
  return `${Math.round(amount).toLocaleString('vi-VN')} đ`;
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

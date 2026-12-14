import fs from 'node:fs';
import path from 'node:path';
import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { api } from '../api/endpoints';
import { AgentTimeline } from '../components/AgentTimeline';
import { AppIcon, type IconName } from '../components/AppIcon';
import { OdometerNumber } from '../components/OdometerNumber';
import { formatToolName, formatWarningCode, vi as viLocale } from '../i18n/vi';
import type { CategoryType, Item, TaxGroupType } from '../types/contract';
import {
  currentMonthVietnam,
  formatDateVi,
  formatVnd,
  parseVndInput,
  todayVietnamIso,
} from '../utils/money';
import {
  getActiveSpeakingId,
  isSpeakingVietnamese,
  speakVietnamese,
  stopSpeakingVietnamese,
  subscribeSpeakingState,
} from '../utils/speech';

describe('money & Vietnam timezone formatting', () => {
  it.each([
    [0, '0 đ'],
    [1500, '1.500 đ'],
    [900000, '900.000 đ'],
    [1250000000, '1.250.000.000 đ'],
    [-45000, '-45.000 đ'],
    [1234.6, '1.235 đ'],
    [Number.NaN, '0 đ'],
    [null, '0 đ'],
    [undefined, '0 đ'],
  ])('formatVnd(%s) === %s', (input, expected) => {
    expect(formatVnd(input)).toBe(expected);
  });

  it.each([
    ['2026-12-09', '09/12/2026'],
    ['2026-01-05', '05/01/2026'],
    ['', ''],
    [null, ''],
    ['raw-invalid', 'raw-invalid'],
  ])('formatDateVi(%s) === %s', (input, expected) => {
    expect(formatDateVi(input)).toBe(expected);
  });

  it('computes UTC+7 Vietnam dates across UTC midnight & year rollover', () => {
    const utcRollover = new Date('2026-12-31T18:00:00Z'); // 01:00 Jan 1 2027 in VN
    expect(todayVietnamIso(utcRollover)).toBe('2027-01-01');
    expect(currentMonthVietnam(utcRollover)).toBe('2027-01');
  });

  it.each([
    ['150000', 150000],
    ['150000.00', 150000],
    ['150000.5', 150001],
    ['1.250.000', 1250000],
    ['1.250.000,00', 1250000],
    ['1,250,000', 1250000],
    ['500', 500],
    ['-500', -500],
  ])('parseVndInput(%s) === %s without decimal inflation', (input, expected) => {
    expect(parseVndInput(input)).toBe(expected);
  });

  it('returns NaN for invalid VND strings', () => {
    expect(Number.isNaN(parseVndInput(''))).toBe(true);
    expect(Number.isNaN(parseVndInput('abc'))).toBe(true);
  });
});

describe('Circular 152 localization & Item ĐVT helpers', () => {
  it('defines labels for all Circular 152 categories and tax groups', () => {
    const categories: CategoryType[] = [
      'ban_hang',
      'dich_vu',
      'an_uong',
      'thu_khac',
      'nhap_hang',
      'chi_phi_van_hanh',
      'luong',
      'thue_phi',
      'chi_khac',
    ];
    for (const c of categories) {
      expect(viLocale.categoryLabels[c]).toBeTruthy();
    }

    const groups: TaxGroupType[] = [
      'phan_phoi_hang_hoa',
      'san_xuat_van_tai_an_uong',
      'dich_vu_xay_dung',
      'cho_thue_tai_san',
      'kinh_doanh_khac',
      'khong_tinh_thue',
    ];
    for (const g of groups) {
      expect(viLocale.taxGroupLabels[g]).toBeTruthy();
    }
  });

  it('computes Item line totals accurately with ĐVT unit field', () => {
    const items: Item[] = [
      { name: 'Cà phê hạt', unit: 'kg', quantity: 5, unit_price_vnd: 180000, line_total_vnd: 900000 },
      { name: 'Mì Quảng', unit: 'tô', quantity: 10, unit_price_vnd: 35000, line_total_vnd: 350000 },
    ];
    expect(items.reduce((acc, it) => acc + it.line_total_vnd, 0)).toBe(1_250_000);
  });
});

describe('API client & Speech helpers', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    stopSpeakingVietnamese();
  });

  it('sends chat history and backup restore payloads cleanly', async () => {
    const calls: Array<{ url: string; init?: RequestInit }> = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        return new Response(
          JSON.stringify({
            reply: 'Đã đối chiếu',
            tool_calls: [],
            suggested_followups: [],
            data_updated: false,
            status: 'ok',
            restored_transactions: 2,
            restored_locks: 1,
            household: null,
            message: 'OK',
          }),
          { status: 200, headers: { 'Content-Type': 'application/json' } }
        );
      })
    );

    await api.chatWithAgent('Hỏi tiếp', '2026-12', [{ role: 'user', text: 'Doanh thu?' }]);
    await api.restoreHouseholdBackup({ transactions: [{ id: 'tx_1' }] });
    expect(calls[0].url).toBe('/api/agent/chat');
    expect(JSON.parse(String(calls[0].init?.body)).history).toHaveLength(1);
    expect(calls[1].url).toBe('/api/household/restore');
  });

  it('dispatches keiki:unauthorized on 401 outside /api/auth/', async () => {
    const events: string[] = [];
    vi.stubGlobal('window', {
      dispatchEvent: (ev: Event) => {
        events.push(ev.type);
        return true;
      },
    });
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: 'UNAUTHORIZED', message: 'Hết phiên' } }), {
          status: 401,
          headers: { 'Content-Type': 'application/json' },
        })
      )
    );
    await expect(api.getSettingsStatus()).rejects.toThrow('Hết phiên');
    expect(events).toContain('keiki:unauthorized');
  });

  it('extracts FastAPI 422 validation detail messages cleanly', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue(
        new Response(
          JSON.stringify({
            detail: [{ loc: ['body', 'amount_vnd'], msg: 'Input should be greater than 0' }],
          }),
          { status: 422, headers: { 'Content-Type': 'application/json' } }
        )
      )
    );
    await expect(api.getSettingsStatus()).rejects.toThrow('amount_vnd');
  });

  it('falls back to Vietnamese OS speech and notifies listeners', async () => {
    const seen: Array<string | null> = [];
    const unsub = subscribeSpeakingState((id) => seen.push(id));
    const speakSpy = vi.fn((u: { onend?: () => void }) => {
      queueMicrotask(() => u.onend?.());
    });
    class FailingAudio {
      src: string;
      playbackRate = 1;
      onended: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(url: string) {
        this.src = url;
      }
      pause() {}
      play() {
        queueMicrotask(() => this.onerror?.());
        return Promise.resolve();
      }
    }
    vi.stubGlobal('Audio', FailingAudio);
    vi.stubGlobal('SpeechSynthesisUtterance', class {
      text: string;
      voice: unknown = null;
      lang = '';
      onend: (() => void) | null = null;
      onerror: (() => void) | null = null;
      constructor(t: string) {
        this.text = t;
      }
    });
    vi.stubGlobal('window', {
      speechSynthesis: {
        cancel: vi.fn(),
        getVoices: () => [{ lang: 'vi-VN', name: 'An' }],
        speak: speakSpy,
      },
    });

    await speakVietnamese('Kiểm tra đọc tiếng Việt', 'tx:1');
    unsub();
    expect(speakSpy).toHaveBeenCalledTimes(1);
    expect(seen).toContain('tx:1');
    expect(getActiveSpeakingId()).toBeNull();
    expect(isSpeakingVietnamese()).toBe(false);
  });
});

describe('UI Components & Synced Copy Checks', () => {
  it('renders rule, calendar_month, upload_file, info, refresh icons and synced AgentTimeline label', () => {
    const fallbackHtml = renderToStaticMarkup(React.createElement(AppIcon, { name: '__unknown__' as IconName }));
    for (const iconName of ['rule', 'calendar_month', 'upload_file', 'info', 'refresh'] as const) {
      const html = renderToStaticMarkup(React.createElement(AppIcon, { name: iconName }));
      expect(html).toContain('<svg');
      expect(html).not.toBe(fallbackHtml);
    }

    const odometerHtml = renderToStaticMarkup(React.createElement(OdometerNumber, { value: '+900.000 đ' }));
    expect(odometerHtml).toContain('<span class="sr-only">+900.000 đ</span>');
    expect(odometerHtml).toContain('aria-hidden="true"');

    expect(formatWarningCode('CROSS_DUPLICATE')).toBe('Nghi trùng chứng từ');
    expect(formatToolName('search_transactions')).toBe('Tìm kiếm bút toán trong sổ');

    const timelineHtml = renderToStaticMarkup(
      React.createElement(AgentTimeline, {
        events: [
          {
            job_id: 'job_sync_1',
            seq: 7,
            step: 'save',
            status: 'ok',
            message: 'Đã ghi vào sổ',
            data: {},
          },
        ],
        isRunning: false,
        finalDecision: 'recorded',
        resultTransaction: null,
        onOpenReviewTab: () => {},
        onOpenLedgerTab: () => {},
      })
    );
    expect(timelineHtml).toContain('7. Ghi vào sổ kế toán bảo mật');
    expect(timelineHtml).not.toContain('Firestore');
  });

  it('keeps LandingPage synced and Operate pages free of inconsistent pronoun drift', () => {
    const landingSrc = fs.readFileSync(
      path.resolve(process.cwd(), 'src/pages/LandingPage.tsx'),
      'utf-8'
    );
    expect(landingSrc).toContain('5 nhóm ngành thuế suất GTGT + TNCN');
    expect(landingSrc).toContain('Đủ bộ 5 biểu mẫu Excel');
    expect(landingSrc).toContain('Telegram Bot');

    for (const file of ['AddPage.tsx', 'LedgerPage.tsx', 'ReviewPage.tsx', 'ReportPage.tsx']) {
      const src = fs.readFileSync(path.resolve(process.cwd(), 'src/pages', file), 'utf-8');
      expect(src.toLowerCase()).not.toContain('cô/chú');
      expect(src.toLowerCase()).not.toContain('quý doanh nghiệp');
    }
  });
});

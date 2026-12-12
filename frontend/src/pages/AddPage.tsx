import React, { useCallback, useEffect, useRef, useState } from 'react';
import { AnimatePresence, motion } from 'motion/react';
import { Button } from '@/components/ui/button';
import { Card, CardContent } from '@/components/ui/card';
import { api } from '../api/endpoints';
import { AgentTimeline } from '../components/AgentTimeline';
import { useJobStream } from '../hooks/useJobStream';
import { vi } from '../i18n/vi';
import type { DocumentKind, QuotaSummary, Transaction } from '../types/contract';
import { AppIcon } from '@/components/AppIcon';

interface AddPageProps {
  quota?: QuotaSummary | null;
  geminiConfigured?: boolean;
  onTransactionCreated: (tx?: Transaction) => void;
  onOpenReviewTab: () => void;
  onOpenLedgerTab: () => void;
}

const MAX_UPLOAD_BYTES = 8 * 1024 * 1024;

export function AddPage({
  quota,
  geminiConfigured,
  onTransactionCreated,
  onOpenReviewTab,
  onOpenLedgerTab,
}: AddPageProps) {
  const [activeJobId, setActiveJobId] = useState<string | null>(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [infoMsg, setInfoMsg] = useState<string | null>(null);
  const [isUploading, setIsUploading] = useState(false);
  const [voiceBoxOpen, setVoiceBoxOpen] = useState(false);
  const [isRecording, setIsRecording] = useState(false);
  const [spokenText, setSpokenText] = useState('');

  const containerRef = useRef<HTMLDivElement | null>(null);
  const receiptInputRef = useRef<HTMLInputElement | null>(null);
  const receiptGalleryInputRef = useRef<HTMLInputElement | null>(null);
  const transferInputRef = useRef<HTMLInputElement | null>(null);
  const mobileAudioInputRef = useRef<HTMLInputElement | null>(null);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const mediaStreamRef = useRef<MediaStream | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);

  useEffect(() => {
    return () => {
      try {
        if (mediaRecorderRef.current) {
          mediaRecorderRef.current.ondataavailable = null;
          mediaRecorderRef.current.onstop = null;
          if (mediaRecorderRef.current.state !== 'inactive') {
            mediaRecorderRef.current.stop();
          }
        }
      } catch {
        // ignore stop errors on unmount
      }
      mediaStreamRef.current?.getTracks().forEach((t) => t.stop());
    };
  }, []);

  const { events, isRunning, finalDecision, resultTransaction } = useJobStream(
    activeJobId,
    (tx) => {
      onTransactionCreated(tx);
    }
  );

  const handleFileUpload = useCallback(
    async (file: File | Blob, kind: DocumentKind, filename?: string) => {
      setErrorMsg(null);
      setInfoMsg(null);
      if (file.size > MAX_UPLOAD_BYTES) {
        setErrorMsg('Tệp vượt quá giới hạn tối đa 8 MB. Vui lòng chụp lại hoặc giảm dung lượng tệp.');
        return;
      }
      setIsUploading(true);
      try {
        const res = await api.uploadDocument(file, kind, filename);
        setActiveJobId(res.job_id);
      } catch (err) {
        setErrorMsg(err instanceof Error ? err.message : 'Không thể tải tệp lên.');
      } finally {
        setIsUploading(false);
      }
    },
    []
  );

  // Listen for Ctrl+V clipboard image paste only when AddPage is visible and no modal/text input is active
  useEffect(() => {
    const handlePaste = async (e: ClipboardEvent) => {
      if (isUploading || isRunning) return;
      if (!containerRef.current || containerRef.current.offsetParent === null) return;
      if (document.querySelector('[role="dialog"]')) return;
      const active = document.activeElement as HTMLElement | null;
      if (
        active &&
        (active.tagName === 'INPUT' || active.tagName === 'TEXTAREA' || active.isContentEditable)
      ) {
        return;
      }
      const items = e.clipboardData?.items;
      if (!items) return;
      for (const item of Array.from(items)) {
        if (item.type.startsWith('image/')) {
          const blob = item.getAsFile();
          if (blob) {
            e.preventDefault();
            await handleFileUpload(blob, 'transfer', 'clipboard_transfer.png');
            break;
          }
        }
      }
    };
    window.addEventListener('paste', handlePaste);
    return () => window.removeEventListener('paste', handlePaste);
  }, [handleFileUpload, isUploading, isRunning]);

  const handleClipboardButton = async () => {
    setErrorMsg(null);
    setInfoMsg(null);
    if (navigator.clipboard && 'read' in navigator.clipboard) {
      try {
        const items = await navigator.clipboard.read();
        for (const item of items) {
          const imgType = item.types.find((t) => t.startsWith('image/'));
          if (imgType) {
            const blob = await item.getType(imgType);
            await handleFileUpload(blob, 'transfer', 'clipboard_vietqr.png');
            return;
          }
        }
        setInfoMsg(
          'Không thấy ảnh trong Clipboard. Keiki đã mở thư viện ảnh để cô/chú chọn ảnh VietQR trực tiếp.',
        );
      } catch {
        setInfoMsg(
          'Trình duyệt (đặc biệt Safari iOS) có thể chặn đọc Clipboard tự động — cô/chú chọn trực tiếp ảnh chuyển khoản VietQR vừa chụp từ Album nhé.',
        );
      }
    } else {
      setInfoMsg(
        'Trình duyệt chưa hỗ trợ dán ảnh trực tiếp — Keiki đã mở sẵn hộp chọn ảnh VietQR từ Album.',
      );
    }
    transferInputRef.current?.click();
  };

  const startOrStopMic = async () => {
    if (isRecording && mediaRecorderRef.current) {
      mediaRecorderRef.current.stop();
      setIsRecording(false);
      return;
    }

    setErrorMsg(null);
    if (typeof window !== 'undefined' && !window.isSecureContext) {
      setVoiceBoxOpen(true);
      setErrorMsg(
        'Trình duyệt chỉ cho phép bật Micro trực tiếp trên kết nối HTTPS hoặc localhost. Cô/chú có thể gõ câu nói bên dưới hoặc chọn nút "Tải file âm thanh ĐT".'
      );
      return;
    }

    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      setVoiceBoxOpen(true);
      setErrorMsg(
        'Trình duyệt này chưa hỗ trợ ghi âm Micro trực tiếp. Cô/chú có thể gõ câu nói bên dưới hoặc tải file âm thanh từ điện thoại.'
      );
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      mediaStreamRef.current = stream;
      const mimeType =
        ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg;codecs=opus'].find(
          (cand) => MediaRecorder.isTypeSupported(cand)
        ) || '';
      const recorder = mimeType
        ? new MediaRecorder(stream, { mimeType })
        : new MediaRecorder(stream);
      audioChunksRef.current = [];
      recorder.ondataavailable = (ev) => {
        if (ev.data.size > 0) audioChunksRef.current.push(ev.data);
      };
      recorder.onstop = async () => {
        stream.getTracks().forEach((t) => t.stop());
        mediaStreamRef.current = null;
        const rawType = recorder.mimeType || mimeType || 'audio/webm';
        const baseMime = rawType.split(';')[0].trim().toLowerCase() || 'audio/webm';
        const ext = baseMime.includes('mp4') ? 'm4a' : baseMime.includes('ogg') ? 'ogg' : 'webm';
        const blob = new Blob(audioChunksRef.current, { type: baseMime });
        if (blob.size > 100) {
          await handleFileUpload(blob, 'audio', `ghi_am_giao_dich.${ext}`);
        }
      };
      mediaRecorderRef.current = recorder;
      recorder.start();
      setIsRecording(true);
      setVoiceBoxOpen(true);
    } catch (err) {
      setVoiceBoxOpen(true);
      const errName = err instanceof Error ? err.name : '';
      if (errName === 'NotAllowedError' || errName === 'PermissionDeniedError') {
        setErrorMsg(
          'Quyền sử dụng Micro bị từ chối. Vui lòng cấp quyền Micro trong cài đặt trình duyệt hoặc nhập câu nói ở ô bên dưới.'
        );
      } else {
        setErrorMsg(
          'Không mở được Micro trên thiết bị này. Cô/chú hãy gõ câu nói bên dưới hoặc tải file ghi âm từ điện thoại.'
        );
      }
    }
  };

  const handleSubmitVoiceText = async (transcript: string) => {
    setErrorMsg(null);
    setInfoMsg(null);
    setIsUploading(true);
    try {
      const res = await api.submitVoiceText(transcript);
      setActiveJobId(res.job_id);
      setSpokenText('');
    } catch (err) {
      setErrorMsg(err instanceof Error ? err.message : 'Không thể gửi câu nói.');
    } finally {
      setIsUploading(false);
    }
  };

  return (
    <div ref={containerRef} className="space-y-5">
      <Card className="gap-0 py-0">
        <CardContent className="p-5 sm:p-6">
          <div className="mb-4 flex flex-wrap items-start justify-between gap-2">
            <div>
              <h2 className="font-heading text-xl font-bold tracking-tight text-foreground">
                Ghi sổ tự nhiên cùng Trợ lý AI Keiki
              </h2>
              <p className="mt-1 text-xs leading-relaxed text-muted-foreground sm:text-sm">
                Dành cho mọi Doanh nghiệp Vừa &amp; Nhỏ (SME) và Hộ kinh doanh tại Việt Nam
              </p>
            </div>
            {quota && quota.enforced && (
              <span
                className={`inline-flex items-center gap-1 rounded-full border px-2.5 py-1 text-[11px] font-bold ${
                  quota.ai_scans_remaining === 0
                    ? 'border-[#B91C1C]/35 bg-red-50 text-[#B91C1C] dark:border-red-500/40 dark:bg-red-950/50 dark:text-red-300'
                    : quota.ai_scans_remaining <= 5
                      ? 'border-[#B45309]/35 bg-amber-50 text-[#B45309] dark:border-amber-500/40 dark:bg-amber-950/50 dark:text-amber-300'
                      : 'border-border bg-muted/60 text-muted-foreground'
                }`}
              >
                <AppIcon name="auto_awesome" className="text-xs" />
                Còn {quota.ai_scans_remaining}/{quota.ai_scans_limit} lượt AI tháng này
              </span>
            )}
          </div>

          {quota && quota.enforced && quota.ai_scans_remaining <= 5 && (
            <div
              className={`mb-4 flex items-start gap-2 rounded-xl border p-3 text-xs font-medium ${
                quota.ai_scans_remaining === 0
                  ? 'border-[#B91C1C]/35 bg-red-50 text-[#B91C1C] dark:border-red-500/40 dark:bg-red-950/50 dark:text-red-300'
                  : 'border-[#B45309]/35 bg-amber-50 text-[#B45309] dark:border-amber-500/40 dark:bg-amber-950/50 dark:text-amber-300'
              }`}
            >
              <AppIcon name="warning" className="mt-0.5 shrink-0 text-sm" />
              <span>
                {quota.ai_scans_remaining === 0
                  ? `Hộ kinh doanh đã dùng hết ${quota.ai_scans_limit} lượt AI đọc chứng từ trong tháng ${quota.month}. Bạn vẫn có thể thêm giao dịch thủ công không giới hạn ở mục Sổ kế toán.`
                  : `Sắp hết hạn mức AI tháng ${quota.month} (còn ${quota.ai_scans_remaining} lượt đọc chứng từ). Ghi sổ thủ công luôn không giới hạn.`}
              </span>
            </div>
          )}

          {geminiConfigured === false && (
            <div className="mb-4 flex items-start gap-2 rounded-xl border border-amber-300/60 bg-amber-50/90 p-3 text-xs font-medium text-[#92400E] dark:border-amber-500/35 dark:bg-amber-950/50 dark:text-amber-300">
              <AppIcon name="key" className="mt-0.5 shrink-0 text-sm" />
              <span>
                Chế độ OCR ảnh &amp; file ghi âm đang tạm nghỉ vì chưa điền{' '}
                <code className="font-mono font-bold">GEMINI_API_KEY</code> trong{' '}
                <code className="font-mono">backend/.env</code>. Bạn vẫn có thể thử{' '}
                <strong>Ghi sổ bằng câu nói văn bản</strong> hoặc nhập tay bên Sổ kế toán.
              </span>
            </div>
          )}

          {/* 3 Big Primary Action Buttons */}
          <div className="grid grid-cols-1 gap-3.5">
            <input
              ref={receiptInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              capture="environment"
              className="hidden"
              onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
                const f = e.target.files?.[0];
                if (f) handleFileUpload(f, 'image');
                e.target.value = '';
              }}
            />
            <input
              ref={receiptGalleryInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              className="hidden"
              onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
                const f = e.target.files?.[0];
                if (f) handleFileUpload(f, 'image');
                e.target.value = '';
              }}
            />
            <input
              ref={mobileAudioInputRef}
              type="file"
              accept="audio/*"
              capture
              className="hidden"
              onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
                const f = e.target.files?.[0];
                if (f) handleFileUpload(f, 'audio', f.name || 'ghi_am_dien_thoai.m4a');
                e.target.value = '';
              }}
            />

            <div className="space-y-1.5">
              <button
                type="button"
                disabled={isUploading || isRunning}
                onClick={() => receiptInputRef.current?.click()}
                className="btn-shimmer group relative flex w-full cursor-pointer items-center gap-4 overflow-hidden rounded-2xl bg-gradient-to-r from-[#2E2396] via-[#3A2EB5] to-[#2E2396] p-4 text-left text-white shadow-md shadow-[#2E2396]/25 transition-all hover:-translate-y-0.5 hover:shadow-lg hover:shadow-[#2E2396]/35 disabled:opacity-60"
              >
                {(isUploading || isRunning) && <div aria-hidden="true" className="scan-beam" />}
                <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-white/15 backdrop-blur transition-transform duration-300 group-hover:scale-105 group-hover:-rotate-3">
                  <AppIcon name="photo_camera" className="text-3xl" />
                </span>
                <div className="min-w-0 flex-1">
                  <div className="text-base font-bold sm:text-lg">{vi.actions.captureReceipt}</div>
                  <div className="text-xs text-indigo-100">{vi.actions.captureReceiptSub}</div>
                </div>
                <AppIcon name="chevron_right" className="text-2xl transition-transform group-hover:translate-x-1" />
              </button>
              <div className="flex flex-wrap items-center justify-end gap-2 px-1">
                <button
                  type="button"
                  disabled={isUploading || isRunning}
                  onClick={() => receiptInputRef.current?.click()}
                  className="inline-flex cursor-pointer items-center gap-1 text-xs font-bold text-[#2E2396] hover:underline dark:text-indigo-300"
                >
                  <AppIcon name="photo_camera" className="text-sm" />
                  Mở Camera sau ĐT
                </button>
                <span className="text-muted-foreground/60">•</span>
                <button
                  type="button"
                  disabled={isUploading || isRunning}
                  onClick={() => receiptGalleryInputRef.current?.click()}
                  className="inline-flex cursor-pointer items-center gap-1 text-xs font-bold text-[#0B6E54] hover:underline dark:text-emerald-400"
                >
                  <AppIcon name="photo_library" className="text-sm" />
                  Chọn ảnh hóa đơn từ Album ĐT
                </button>
              </div>
            </div>

            {/* 2. Paste Bank Transfer Screenshot */}
            <input
              ref={transferInputRef}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              className="hidden"
              onChange={(e: React.ChangeEvent<HTMLInputElement>) => {
                const f = e.target.files?.[0];
                if (f) handleFileUpload(f, 'transfer');
                e.target.value = '';
              }}
            />
            <button
              type="button"
              disabled={isUploading || isRunning}
              onClick={handleClipboardButton}
              className="card-interactive group flex cursor-pointer items-center gap-4 rounded-2xl border border-[#0B6E54]/35 bg-gradient-to-r from-emerald-50/85 to-white p-4 text-left text-foreground transition hover:border-[#0B6E54]/60 disabled:opacity-60 dark:border-emerald-500/35 dark:from-emerald-950/55 dark:to-card"
            >
              <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-xl bg-[#0B6E54] text-white shadow-xs transition-transform duration-300 group-hover:scale-105 dark:bg-emerald-600">
                <AppIcon name="content_paste_go" className="text-3xl" />
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-base font-bold text-[#0B6E54] sm:text-lg dark:text-emerald-300">
                  {vi.actions.pasteTransfer}
                </div>
                <div className="text-xs text-muted-foreground">{vi.actions.pasteTransferSub}</div>
              </div>
              <AppIcon name="chevron_right" className="text-2xl text-[#0B6E54] transition-transform group-hover:translate-x-1 dark:text-emerald-400" />
            </button>

            {/* 3. Speak Voice Input */}
            <button
              type="button"
              disabled={isUploading || isRunning}
              onClick={() => {
                if (isRecording) {
                  void startOrStopMic();
                } else {
                  setVoiceBoxOpen((v) => !v);
                }
              }}
              className={`card-interactive group flex cursor-pointer items-center gap-4 rounded-2xl border p-4 text-left transition ${
                isRecording
                  ? 'border-[#B91C1C] bg-red-50 text-[#B91C1C] shadow-md shadow-red-900/10 dark:border-red-500/60 dark:bg-red-950/60 dark:text-red-300'
                  : 'border-border bg-muted/45 text-foreground hover:border-[#2E2396] dark:hover:border-indigo-400'
              }`}
            >
              <span
                className={`flex h-12 w-12 shrink-0 items-center justify-center rounded-xl text-white transition-transform duration-300 group-hover:scale-105 ${
                  isRecording ? 'animate-pulse bg-[#B91C1C]' : 'bg-[#2E2396] dark:bg-indigo-600'
                }`}
              >
                {isRecording ? (
                  <span className="flex h-5 items-end gap-1" aria-hidden="true">
                    <span className="voice-bar h-5 w-1 rounded-full bg-white" />
                    <span className="voice-bar h-5 w-1 rounded-full bg-white [animation-delay:0.2s]" />
                    <span className="voice-bar h-5 w-1 rounded-full bg-white [animation-delay:0.4s]" />
                  </span>
                ) : (
                  <AppIcon name="mic" className="text-3xl" />
                )}
              </span>
              <div className="min-w-0 flex-1">
                <div className="text-base font-bold sm:text-lg">
                  {isRecording ? vi.actions.stopRecording : vi.actions.speakVoice}
                </div>
                <div className="text-xs text-muted-foreground">{vi.actions.speakVoiceSub}</div>
              </div>
              <AppIcon name={voiceBoxOpen ? 'expand_less' : 'expand_more'} className="text-2xl text-[#2E2396] dark:text-indigo-400" />
            </button>
          </div>

          {/* Voice Input Panel */}
          <AnimatePresence>
            {voiceBoxOpen && (
              <motion.div
                initial={{ opacity: 0, height: 0, y: -8 }}
                animate={{ opacity: 1, height: 'auto', y: 0 }}
                exit={{ opacity: 0, height: 0, y: -8 }}
                transition={{ duration: 0.25, ease: [0.16, 1, 0.3, 1] }}
                className="overflow-hidden"
              >
                <div className="mt-4 rounded-xl border border-[#2E2396]/15 bg-muted/45 p-4 dark:border-indigo-400/25">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="inline-flex items-center gap-1.5 text-sm font-bold text-[#2E2396] dark:text-indigo-300">
                  <AppIcon name="mic" className="text-base" />
                  Ghi âm giọng nói hoặc nhập câu lệnh tiếng Việt:
                </span>
                <div className="flex flex-wrap items-center gap-1.5">
                  <Button
                    type="button"
                    size="sm"
                    variant={isRecording ? 'destructive-solid' : 'default'}
                    onClick={startOrStopMic}
                  >
                    <AppIcon name={isRecording ? 'stop_circle' : 'mic'} className="text-base" />
                    {isRecording ? 'Đang thu âm... Bấm dừng' : 'Bật Micro'}
                  </Button>
                  <Button
                    type="button"
                    size="sm"
                    variant="outline"
                    onClick={() => mobileAudioInputRef.current?.click()}
                    className="text-[#2E2396] dark:text-indigo-300"
                  >
                    <AppIcon name="smartphone" className="text-base" />
                    Tải file âm thanh ĐT
                  </Button>
                </div>
              </div>

              <textarea
                rows={2}
                value={spokenText}
                onChange={(e) => setSpokenText(e.target.value)}
                className="mt-2.5 w-full rounded-xl border border-border bg-card p-3 text-sm font-medium text-foreground focus:border-[#2E2396] focus:outline-none dark:focus:border-indigo-400"
                placeholder="Bấm Bật Micro để nói hoặc nhập nội dung giao dịch của bạn..."
              />

              <div className="mt-3 flex justify-end">
                <Button
                  type="button"
                  disabled={isUploading || isRunning || !spokenText.trim()}
                  onClick={() => handleSubmitVoiceText(spokenText.trim())}
                  size="lg"
                >
                  <AppIcon name="send" className="text-lg" />
                  Gửi câu nói cho Keiki ghi sổ
                </Button>
              </div>
                </div>
              </motion.div>
            )}
          </AnimatePresence>

          {infoMsg && (
            <div className="mt-4 flex items-start gap-2 rounded-xl border border-[#2E2396]/25 bg-indigo-50/70 p-3 text-xs font-medium text-[#2E2396] dark:border-indigo-400/35 dark:bg-indigo-950/50 dark:text-indigo-300">
              <AppIcon name="help" className="mt-0.5 shrink-0 text-base" />
              <span>{infoMsg}</span>
            </div>
          )}

          {errorMsg && (
            <div className="mt-4 flex items-center gap-2 rounded-xl border border-[#B91C1C]/35 bg-red-50 p-3 text-sm font-medium text-[#B91C1C] dark:border-red-500/35 dark:bg-red-950/50 dark:text-red-300">
              <AppIcon name="warning" className="shrink-0 text-lg" />
              <span>{errorMsg}</span>
            </div>
          )}

          <div className="mt-4 flex items-start gap-2 rounded-xl bg-muted/55 p-3 text-xs text-muted-foreground">
            <AppIcon name="shield" className="mt-0.5 shrink-0 text-sm text-[#0B6E54] dark:text-emerald-400" />
            <span>
              <strong className="text-foreground">Minh bạch xử lý AI:</strong> Khi cô/chú chụp ảnh,
              dán ảnh VietQR hoặc ghi âm, dữ liệu chứng từ được gửi qua máy chủ bảo mật tới{' '}
              <strong>Google Gemini API</strong> để bóc tách chữ viết tay/giọng nói trước khi đối
              chiếu số học và lưu sổ riêng tư cho hộ kinh doanh.
            </span>
          </div>
        </CardContent>
      </Card>

      {/* Live SSE Agent Timeline */}
      <AgentTimeline
        events={events}
        isRunning={isRunning}
        finalDecision={finalDecision}
        resultTransaction={resultTransaction}
        onOpenReviewTab={onOpenReviewTab}
        onOpenLedgerTab={onOpenLedgerTab}
      />
    </div>
  );
}

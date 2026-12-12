import { useEffect, useRef, useState } from 'react';
import { api, HttpError } from '../api/endpoints';
import type { JobEventRecord, Transaction } from '../types/contract';

export function useJobStream(jobId: string | null, onFinished?: (tx?: Transaction) => void) {
  const [events, setEvents] = useState<JobEventRecord[]>([]);
  const [isRunning, setIsRunning] = useState(false);
  const [finalDecision, setFinalDecision] = useState<'recorded' | 'needs_review' | null>(null);
  const [resultTransaction, setResultTransaction] = useState<Transaction | null>(null);
  const onFinishedRef = useRef(onFinished);

  useEffect(() => {
    onFinishedRef.current = onFinished;
  }, [onFinished]);

  useEffect(() => {
    if (!jobId) {
      setEvents([]);
      setIsRunning(false);
      setFinalDecision(null);
      setResultTransaction(null);
      return;
    }

    setEvents([]);
    setIsRunning(true);
    setFinalDecision(null);
    setResultTransaction(null);

    let closed = false;
    let pollTimer: number | null = null;
    let finishedFired = false;
    let consecutiveFailures = 0;

    const notifyFinishedOnce = (tx?: Transaction | null) => {
      if (finishedFired) return;
      finishedFired = true;
      if (onFinishedRef.current) {
        onFinishedRef.current(tx || undefined);
      }
    };

    const handleEvent = (ev: JobEventRecord) => {
      setEvents((prev) => {
        if (prev.some((x) => x.seq === ev.seq && x.step === ev.step)) {
          return prev;
        }
        const filtered = prev.filter(
          (x) => !(x.step === ev.step && x.status === 'running' && ev.status !== 'running')
        );
        return [...filtered, ev].sort((a, b) => a.seq - b.seq);
      });

      if (ev.step === 'done' || ev.step === 'error') {
        setIsRunning(false);
        const dec = (ev.data?.decision as 'recorded' | 'needs_review') || null;
        setFinalDecision(dec);
        const tx = (ev.data?.transaction as Transaction) || null;
        if (tx) {
          setResultTransaction(tx);
        }
        notifyFinishedOnce(tx);
      }
    };

    const startPolling = () => {
      const poll = async () => {
        if (closed) return;
        try {
          const job = await api.getJob(jobId);
          consecutiveFailures = 0;
          for (const ev of job.events) {
            handleEvent(ev);
          }
          if (job.status === 'done' || job.status === 'error') {
            setIsRunning(false);
            if (!finishedFired && job.status === 'error') {
              handleEvent({
                job_id: jobId,
                seq: (job.events[job.events.length - 1]?.seq || 0) + 1,
                step: 'error',
                status: 'error',
                message: job.error || 'Quá trình xử lý chứng từ gặp sự cố.',
                data: {},
              });
            } else if (!finishedFired && job.status === 'done') {
              notifyFinishedOnce(null);
            }
            return;
          }
          if (!closed) {
            pollTimer = window.setTimeout(poll, 700);
          }
        } catch (err) {
          consecutiveFailures += 1;
          const isTerminalHttp =
            err instanceof HttpError && (err.status === 401 || err.status === 403 || err.status === 404);
          if (isTerminalHttp || consecutiveFailures >= 10 || closed) {
            setIsRunning(false);
            if (!closed) {
              handleEvent({
                job_id: jobId,
                seq: 999,
                step: 'error',
                status: 'error',
                message:
                  err instanceof Error
                    ? err.message
                    : 'Mất kết nối theo dõi tiến trình xử lý.',
                data: {},
              });
            }
            return;
          }
          pollTimer = window.setTimeout(poll, 1200);
        }
      };
      void poll();
    };

    const es = new EventSource(`/api/jobs/${jobId}/stream`);
    es.onmessage = (msg) => {
      if (closed) return;
      try {
        const parsed = JSON.parse(msg.data) as JobEventRecord;
        handleEvent(parsed);
        if (parsed.step === 'done' || parsed.step === 'error') {
          es.close();
        }
      } catch {
        // ignore parse error
      }
    };
    es.onerror = () => {
      es.close();
      if (!closed && !finishedFired) {
        startPolling();
      }
    };

    return () => {
      closed = true;
      es.close();
      if (pollTimer) {
        clearTimeout(pollTimer);
      }
    };
  }, [jobId]);

  return { events, isRunning, finalDecision, resultTransaction };
}

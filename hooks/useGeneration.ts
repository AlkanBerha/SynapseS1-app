import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { buildApiUrl } from '../api';
import { GenerationApiResponse, GenerationGuide, GenerationJobStatusResponse, QualityMode, QualityReport } from '../types';

interface GenerateInput {
  prompt: string;
  model_id: string;
  quality_mode: QualityMode;
  guide: GenerationGuide;
  output_mode?: string;
  allow_partial?: boolean;
}

const POLL_INTERVAL_MS = 900;
const STATUS_RETRY_LIMIT = 3;

const sleep = (ms: number, signal?: AbortSignal) =>
  new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(resolve, ms);
    const abort = () => {
      clearTimeout(timer);
      reject(new DOMException('Aborted', 'AbortError'));
    };
    signal?.addEventListener('abort', abort, { once: true });
  });

const normalizeGenerationFetchError = (path: string, error: unknown): Error => {
  if (error instanceof DOMException && error.name === 'AbortError') {
    return error;
  }
  if (error instanceof Error) {
    if (/failed to fetch/i.test(error.message) || /networkerror/i.test(error.message)) {
      return new Error(`Backend unreachable while requesting ${path}. Check http://127.0.0.1:8000`);
    }
    return error;
  }
  return new Error(`Request failed for ${path}`);
};

export function useGeneration() {
  const [response, setResponse] = useState<GenerationApiResponse | null>(null);
  const [qualityReport, setQualityReport] = useState<QualityReport | null>(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [generationStatus, setGenerationStatus] = useState<GenerationJobStatusResponse | null>(null);

  const abortControllerRef = useRef<AbortController | null>(null);
  const activeJobIdRef = useRef<string | null>(null);
  const mountedRef = useRef(true);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      abortControllerRef.current?.abort();
    };
  }, []);

  const safeSet = <T,>(setter: React.Dispatch<React.SetStateAction<T>>, value: T | React.SetStateAction<T>) => {
    if (mountedRef.current) setter(value as T);
  };

  const requestCancellation = useCallback(async (jobId: string) => {
    try {
      const cancelResponse = await fetch(buildApiUrl(`/generate_cancel/${jobId}`), { method: 'POST' });
      if (!cancelResponse.ok) return;
      const cancelPayload = await cancelResponse.json() as GenerationJobStatusResponse;
      if (mountedRef.current) {
        setGenerationStatus(cancelPayload);
      }
    } catch {
      // Best effort only. Polling will surface the final state if the backend accepts the cancel later.
    }
  }, []);

  const generate = useCallback(async (input: GenerateInput) => {
    if (activeJobIdRef.current) {
      void requestCancellation(activeJobIdRef.current);
    }

    abortControllerRef.current?.abort();
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const { signal } = controller;

    safeSet(setIsGenerating, true);
    // Do NOT clear response/qualityReport here — keep previous result visible
    // while the new generation is in progress.
    safeSet(setGenerationStatus, null);

    let currentJobId: string | null = null;
    let nextStatus: GenerationJobStatusResponse | null = null;
    let consecutiveStatusFailures = 0;

    try {
      let createResponse: Response;
      try {
        createResponse = await fetch(buildApiUrl('/generate_async'), {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(input),
          signal,
        });
      } catch (error) {
        throw normalizeGenerationFetchError('/generate_async', error);
      }
      const createPayload = (await createResponse.json()) as GenerationJobStatusResponse | { detail?: string; message?: string };
      if (!createResponse.ok) {
        const errorPayload = createPayload as { detail?: string; message?: string };
        throw new Error(errorPayload.detail || errorPayload.message || `Generation failed (${createResponse.status})`);
      }

      nextStatus = createPayload as GenerationJobStatusResponse;
      currentJobId = nextStatus.job_id;
      activeJobIdRef.current = currentJobId;
      if (mountedRef.current) setGenerationStatus(nextStatus);

      while (nextStatus.status === 'queued' || nextStatus.status === 'running') {
        await sleep(POLL_INTERVAL_MS, signal);
        let statusResponse: Response;
        try {
          statusResponse = await fetch(buildApiUrl(`/generate_status/${nextStatus.job_id}`), { signal });
        } catch (error) {
          consecutiveStatusFailures += 1;
          if (consecutiveStatusFailures < STATUS_RETRY_LIMIT) {
            continue;
          }
          throw normalizeGenerationFetchError(`/generate_status/${nextStatus.job_id}`, error);
        }
        const statusPayload = (await statusResponse.json()) as GenerationJobStatusResponse | { detail?: string; message?: string };
        if (!statusResponse.ok) {
          const errorPayload = statusPayload as { detail?: string; message?: string };
          if (statusResponse.status === 404) {
            throw new Error('Generation job was lost after a backend restart. Start the generation again.');
          }
          throw new Error(errorPayload.detail || errorPayload.message || `Status check failed (${statusResponse.status})`);
        }
        consecutiveStatusFailures = 0;
        nextStatus = statusPayload as GenerationJobStatusResponse;
        if (mountedRef.current) {
          setGenerationStatus(nextStatus);
          if (nextStatus.response) {
            setResponse(nextStatus.response);
            setQualityReport((nextStatus.response.meta?.quality_report as QualityReport) || null);
          }
        }
      }

      if (nextStatus.response && mountedRef.current) {
        setResponse(nextStatus.response);
        setQualityReport((nextStatus.response.meta?.quality_report as QualityReport) || null);
      }

      if (nextStatus.status === 'cancelled') {
        // Keep previous response and qualityReport visible after cancel.
        return null;
      }

      const isPartialResponse = nextStatus.response?.status === 'partial';
      if (nextStatus.status === 'error' || (!nextStatus.response?.ok && !isPartialResponse)) {
        throw new Error(nextStatus.error || nextStatus.response?.error || nextStatus.response?.message || 'Generation failed');
      }

      return nextStatus.response;
    } catch (error) {
      if (error instanceof DOMException && error.name === 'AbortError') return null;

      const message = error instanceof Error ? error.message : 'Generation failed';
      if (mountedRef.current) {
        setGenerationStatus((previousStatus) => {
          if (previousStatus) {
            return {
              ...previousStatus,
              ok: false,
              status: 'error',
              stage: 'error',
              message,
              error: message,
              finished_at: Date.now() / 1000,
            };
          }
          return {
            ok: false,
            job_id: 'local_error',
            progress: 0,
            status: 'error',
            stage: 'error',
            message,
            error: message,
            created_at: Date.now() / 1000,
            started_at: null,
            finished_at: Date.now() / 1000,
            duration_seconds: null,
            events: [],
            response: null,
          } satisfies GenerationJobStatusResponse;
        });
      }
      throw error;
    } finally {
      if (currentJobId && activeJobIdRef.current === currentJobId && nextStatus?.status && nextStatus.status !== 'queued' && nextStatus.status !== 'running') {
        activeJobIdRef.current = null;
      }
      if (abortControllerRef.current === controller) {
        abortControllerRef.current = null;
        if (mountedRef.current) setIsGenerating(false);
      }
    }
  }, [requestCancellation]);

  const cancelGeneration = useCallback(() => {
    const activeJobId = activeJobIdRef.current;
    if (!activeJobId) {
      abortControllerRef.current?.abort();
      return;
    }
    void requestCancellation(activeJobId);
  }, [requestCancellation]);

  const resetStatus = useCallback(() => {
    if (mountedRef.current) setGenerationStatus(null);
  }, []);

  return useMemo(
    () => ({
      response,
      qualityReport,
      isGenerating,
      generationStatus,
      generate,
      cancelGeneration,
      resetStatus,
    }),
    [generate, cancelGeneration, generationStatus, isGenerating, qualityReport, response, resetStatus]
  );
}

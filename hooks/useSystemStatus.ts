import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { fetchJson } from '../api';
import { EngineStatus, LocalModelInfo, SysStats, SystemStatusResponse, TrellisSidecarStatus } from '../types';

const EMPTY_STATS: SysStats = {
  cpu_percent: 0,
  ram_used: 0,
  ram_total: 0,
  vram_used: 0,
  vram_total: 0,
  gpu_name: 'N/A',
};

export function useSystemStatus(pollIntervalMs = 3000) {
  const [status, setStatus] = useState<SystemStatusResponse | null>(null);
  const [backendConnected, setBackendConnected] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // True until the very first /status response arrives (success or failure).
  // Consumers use this to suppress misleading "offline / uninitialized" flash
  // on fresh page load before the first poll completes.
  const [isInitializing, setIsInitializing] = useState(true);
  const inFlightRef = useRef(false);
  const initializedRef = useRef(false);

  const refresh = useCallback(async () => {
    if (inFlightRef.current) {
      return;
    }
    inFlightRef.current = true;
    try {
      const nextStatus = await fetchJson<SystemStatusResponse>('/status');
      setStatus(nextStatus);
      setBackendConnected(Boolean(nextStatus.backend?.connected));
      setError(null);
    } catch (nextError) {
      setBackendConnected(false);
      setError(String(nextError));
    } finally {
      inFlightRef.current = false;
      if (!initializedRef.current) {
        initializedRef.current = true;
        setIsInitializing(false);
      }
    }
  }, []);

  useEffect(() => {
    void refresh();
    const handle = window.setInterval(() => void refresh(), pollIntervalMs);
    return () => window.clearInterval(handle);
  }, [pollIntervalMs, refresh]);

  return useMemo(
    () => ({
      status,
      backendConnected,
      error,
      isInitializing,
      models: (status?.models || []) as LocalModelInfo[],
      trellisStatus: (status?.trellis || null) as TrellisSidecarStatus | null,
      sysStats: status?.stats || EMPTY_STATS,
      engineStatus: (status?.engine || { state: 'uninitialized' }) as EngineStatus,
      refresh,
    }),
    [backendConnected, error, isInitializing, refresh, status]
  );
}

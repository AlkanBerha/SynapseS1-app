export const API_BASE = (import.meta.env.VITE_API_BASE as string | undefined)?.trim() || 'http://127.0.0.1:8000';

export const buildApiUrl = (path: string) => {
  const normalizedPath = path.startsWith('/') ? path : `/${path}`;
  return `${API_BASE}${normalizedPath}`;
};

const normalizeFetchError = (path: string, error: unknown): Error => {
  if (error instanceof Error) {
    if (error.name === 'AbortError') {
      return error;
    }
    const message = error.message || '';
    if (/failed to fetch/i.test(message) || /networkerror/i.test(message)) {
      return new Error(`Backend unreachable at ${API_BASE} while requesting ${path}`);
    }
    return error;
  }
  return new Error(`Backend request failed for ${path}`);
};

export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(buildApiUrl(path), init);
  } catch (error) {
    throw normalizeFetchError(path, error);
  }
  if (!response.ok) {
    let detail = '';
    try {
      const payload = await response.json() as { detail?: string; message?: string; error?: string };
      detail = payload.detail || payload.message || payload.error || '';
    } catch {
      detail = '';
    }
    throw new Error(detail || `Request failed (${response.status}) for ${path}`);
  }
  return response.json() as Promise<T>;
}

export async function fetchWithTimeout<T>(
  path: string,
  init?: RequestInit,
  timeoutMs = 30000,
): Promise<T> {
  const controller = new AbortController();
  if (init?.signal) {
    init.signal.addEventListener('abort', () => controller.abort());
  }
  const timeout = setTimeout(() => controller.abort(), timeoutMs);
  try {
    return await fetchJson<T>(path, { ...init, signal: controller.signal });
  } catch (err) {
    if (controller.signal.aborted && !(init?.signal?.aborted)) {
      throw new Error(`Request timed out after ${timeoutMs}ms for ${path}`);
    }
    throw err;
  } finally {
    clearTimeout(timeout);
  }
}

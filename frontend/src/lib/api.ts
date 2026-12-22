const API_BASE = (import.meta.env.VITE_API_BASE_URL || '').replace(/\/$/, '');
const TOKEN_KEY = 'smartmeet_token';

export function getStoredToken(): string | null {
  try {
    return sessionStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      sessionStorage.setItem(TOKEN_KEY, token);
    } else {
      sessionStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // ignore storage errors
  }
}

export class ApiError extends Error {
  status: number;
  constructor(message: string, status: number) {
    super(message);
    this.status = status;
  }
}

export async function apiFetch<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    ...((init.headers as Record<string, string>) || {}),
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  let res: Response;
  try {
    res = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
      credentials: 'include',
    });
  } catch {
    throw new ApiError(
      API_BASE
        ? `Unable to reach the backend API at ${API_BASE}. Check that the server is running and CORS allows this origin.`
        : 'Backend API is unreachable. Set VITE_API_BASE_URL to your deployed Flask API URL or start the local backend.',
      0
    );
  }

  const contentType = res.headers.get('content-type') || '';
  const isJson = contentType.includes('application/json');
  const data = isJson ? await res.json().catch(() => ({})) : null;

  if (!res.ok) {
    if (!isJson && !API_BASE && (res.status === 404 || res.status === 405)) {
      throw new ApiError(
        'Backend API is not connected to this deployment. Set VITE_API_BASE_URL in Vercel Environment Variables to your hosted Flask backend URL and redeploy.',
        res.status
      );
    }
    throw new ApiError(data?.error || `Request failed (${res.status})`, res.status);
  }

  if (!isJson) {
    throw new ApiError(
      API_BASE
        ? `Unexpected non-JSON response from ${API_BASE}${path}.`
        : 'Backend API is not connected to this deployment (received HTML instead of JSON). Configure VITE_API_BASE_URL and redeploy.',
      res.status
    );
  }

  return data as T;
}

export function formatUtcShort(iso: string | null | undefined, timeZone?: string): string {
  if (!iso) return '—';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  try {
    return d.toLocaleString('en-US', {
      month: 'short',
      day: 'numeric',
      hour: '2-digit',
      minute: '2-digit',
      timeZone: timeZone || undefined,
    });
  } catch {
    return d.toISOString().slice(0, 16).replace('T', ' ') + ' UTC';
  }
}

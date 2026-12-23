const PRODUCTION_API_BASE = 'https://smartmeetai-st1i.onrender.com';
const envApiBase = (import.meta.env.VITE_API_BASE_URL || '').trim().replace(/\/$/, '');

// Always use VITE_API_BASE_URL when configured; in production builds never fall back
// to the Vercel frontend origin (use the deployed Render Flask API URL instead).
export const API_BASE = envApiBase || (import.meta.env.PROD ? PRODUCTION_API_BASE : '');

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
        : 'Backend API is unreachable. Start the local Flask backend or set VITE_API_BASE_URL.',
      0
    );
  }

  const contentType = res.headers.get('content-type') || '';
  const isJson = contentType.includes('application/json');
  const data = isJson ? await res.json().catch(() => ({})) : null;

  if (!res.ok) {
    if (!isJson && !API_BASE && (res.status === 404 || res.status === 405)) {
      throw new ApiError(
        'Backend API is not connected. Set VITE_API_BASE_URL to your hosted Flask backend URL and rebuild.',
        res.status
      );
    }
    throw new ApiError(data?.error || `Request failed (${res.status})`, res.status);
  }

  if (!isJson) {
    throw new ApiError(
      API_BASE
        ? `Unexpected non-JSON response from ${API_BASE}${path}.`
        : 'Unexpected HTML response from API endpoint. Verify VITE_API_BASE_URL points to the Flask backend.',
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

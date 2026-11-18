'use client';
import { useQuery, type UseQueryOptions } from '@tanstack/react-query';

/** Every backend answer says where the data came from, when, and in what state. */
export interface Envelope<T> {
  status: string;
  source: string | string[];
  as_of: string;
  data: T;
  [extra: string]: unknown;
}

export class ApiError extends Error {
  constructor(public httpStatus: number, public code: string) {
    super(code);
  }
}

export async function api<T = any>(path: string): Promise<Envelope<T>> {
  let res: Response;
  try {
    res = await fetch(`/api${path}`, { cache: 'no-store' });
  } catch {
    throw new ApiError(0, 'FRONTEND_PROXY_UNREACHABLE');
  }
  const body = await res.json().catch(() => null);
  if (!res.ok) throw new ApiError(res.status, body?.error ?? body?.detail ?? `HTTP_${res.status}`);
  return body as Envelope<T>;
}

export function useApi<T = any>(
  key: string,
  path: string | null,
  options?: Partial<UseQueryOptions<Envelope<T>, ApiError>>,
) {
  return useQuery<Envelope<T>, ApiError>({
    queryKey: [key, path],
    queryFn: () => api<T>(path as string),
    enabled: path !== null,
    ...options,
  });
}

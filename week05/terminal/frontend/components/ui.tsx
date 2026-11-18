'use client';
import clsx from 'clsx';
import type { ReactNode } from 'react';
import { ApiError } from '@/lib/api';
import { kstTime, tone, toneText, type Tone } from '@/lib/format';
import { koCode } from '@/lib/ko';

export function Pill({ children, t, className }: { children: ReactNode; t?: Tone; className?: string }) {
  const tn = t ?? (typeof children === 'string' ? tone(children) : 'mute');
  return (
    <span
      title={typeof children === 'string' ? children : undefined}
      data-code={typeof children === 'string' ? children : undefined}
      className={clsx(
        'num inline-flex items-center rounded-sm border px-1.5 py-px text-[10.5px] leading-4 tracking-wide',
        toneText[tn],
        tn === 'mute' ? 'border-line' : 'border-current/40',
        className,
      )}
    >
      {typeof children === 'string' ? koCode(children) : children}
    </span>
  );
}

export function Dot({ t }: { t: Tone }) {
  const bg = { pos: 'bg-pos', neg: 'bg-neg', warn: 'bg-warn', ai: 'bg-ai', event: 'bg-event', mute: 'bg-mute' }[t];
  return <span className={clsx('inline-block h-1.5 w-1.5 shrink-0 rounded-full', bg)} aria-hidden />;
}

export function Panel({
  title,
  right,
  children,
  className,
  bodyClass,
  testId,
}: {
  title: ReactNode;
  right?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClass?: string;
  testId?: string;
}) {
  return (
    <section data-testid={testId} className={clsx('flex min-h-0 min-w-0 flex-col rounded-sm border border-line bg-panel', className)}>
      <header className="flex h-7 shrink-0 items-center justify-between gap-2 border-b border-line px-2.5">
        <h2 className="truncate text-[11px] font-semibold uppercase tracking-[0.08em] text-mute">{title}</h2>
        <div className="flex shrink-0 items-center gap-1.5">{right}</div>
      </header>
      <div className={clsx('min-h-0 flex-1 overflow-auto', bodyClass)}>{children}</div>
    </section>
  );
}

export function KV({ k, children, mono = true, t }: { k: string; children: ReactNode; mono?: boolean; t?: Tone }) {
  return (
    <div className="flex items-baseline justify-between gap-3 py-[3px]">
      <dt className="shrink-0 text-[11.5px] text-mute">{k}</dt>
      <dd className={clsx('min-w-0 truncate text-right', mono && 'num', t && toneText[t])}>{children}</dd>
    </div>
  );
}

/** One explicit state per panel: loading, error, no data. Stale/last-good is shown by the caller with a timestamp. */
export function DataState({
  loading,
  error,
  empty,
  emptyLabel = 'NO_DATA',
  emptyHint,
}: {
  loading?: boolean;
  error?: ApiError | Error | null;
  empty?: boolean;
  emptyLabel?: string;
  emptyHint?: ReactNode;
}) {
  if (loading)
    return (
      <div className="p-3 text-mute" role="status">
        <span className="num text-[11px]">불러오는 중…</span>
      </div>
    );
  if (error) {
    const code = error instanceof ApiError ? error.code : error.message;
    return (
      <div className="p-3" role="alert">
        <Pill t="neg">오류</Pill>
        <div className="num mt-1.5 text-[11.5px] text-neg">{code}</div>
        <div className="mt-1 text-[11.5px] text-mute">
          {code === 'BACKEND_UNREACHABLE' || code === 'FRONTEND_PROXY_UNREACHABLE'
            ? '터미널 백엔드에 연결할 수 없습니다. 거래 엔진은 영향을 받지 않습니다.'
            : '이 패널의 데이터를 불러오는 중 백엔드가 오류를 반환했습니다.'}
        </div>
      </div>
    );
  }
  if (empty)
    return (
      <div className="p-3">
        <Pill t={tone(emptyLabel)}>{emptyLabel}</Pill>
        {emptyHint && <div className="mt-1.5 text-[11.5px] leading-relaxed text-mute">{emptyHint}</div>}
      </div>
    );
  return null;
}

export function AsOf({ at, label = '기준' }: { at?: string | null; label?: string }) {
  return (
    <span className="num text-[10.5px] text-mute">
      {kstTime(at)} KST {label}
    </span>
  );
}

export function Source({ children }: { children: ReactNode }) {
  return <div className="border-t border-line px-2.5 py-1 text-[10.5px] leading-snug text-mute">출처: {children}</div>;
}

export function Tabs<T extends string>({
  tabs,
  value,
  onChange,
  size = 'md',
}: {
  tabs: { id: T; label: ReactNode; count?: number }[];
  value: T;
  onChange: (v: T) => void;
  size?: 'sm' | 'md';
}) {
  return (
    <div role="tablist" className="flex items-center gap-px">
      {tabs.map((t) => (
        <button
          key={t.id}
          role="tab"
          aria-selected={value === t.id}
          onClick={() => onChange(t.id)}
          className={clsx(
            'whitespace-nowrap border-b-2 px-2.5 text-[11.5px] transition-colors',
            size === 'sm' ? 'h-6' : 'h-7',
            value === t.id ? 'border-ai text-ink' : 'border-transparent text-mute hover:text-ink',
          )}
        >
          {t.label}
          {t.count !== undefined && <span className="num ml-1.5 text-[10.5px] text-mute">{t.count}</span>}
        </button>
      ))}
    </div>
  );
}

export function Seg<T extends string>({ options, value, onChange, label }: { options: T[]; value: T; onChange: (v: T) => void; label: string }) {
  return (
    <div role="radiogroup" aria-label={label} className="flex overflow-hidden rounded-sm border border-line">
      {options.map((o) => (
        <button
          key={o}
          role="radio"
          aria-checked={value === o}
          onClick={() => onChange(o)}
          className={clsx('num h-5 px-2 text-[11px]', value === o ? 'bg-line text-ink' : 'text-mute hover:text-ink')}
        >
          {o}
        </button>
      ))}
    </div>
  );
}

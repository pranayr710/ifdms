import { NavLink } from 'react-router-dom';
import { ShieldCheck, ShieldOff } from 'lucide-react';
import { FOCUS_LABEL_COLOR, FOCUS_LABEL_TEXT, useDaemon } from '@/hooks/useDaemon';
import { cn } from '@/lib/utils';

/** Header chip: what the focus guard (daemon) sees right now. Links to Settings. */
export function DaemonChip({ compact = false }: { compact?: boolean }) {
  const { status, live, mode } = useDaemon();
  if (status === 'unpaired') return null;   // never set up: stay out of the way

  const connected = status === 'connected' && live;
  const color = connected ? FOCUS_LABEL_COLOR[live.label] ?? 'var(--df-text-muted)' : 'var(--df-text-faint)';
  const text = connected
    ? `${FOCUS_LABEL_TEXT[live.label] ?? live.label}${compact ? '' : ` · ${live.score}`}`
    : status === 'connecting'
      ? 'Guard connecting'
      : 'Guard offline';

  return (
    <NavLink
      to="/settings#focus-guard"
      title={
        connected
          ? `Focus guard: ${FOCUS_LABEL_TEXT[live.label] ?? live.label}, score ${live.score}${mode ? `, ${mode} mode` : ''}`
          : 'Focus guard: the DayForge daemon is not running'
      }
      className={cn(
        'flex items-center gap-1.5 rounded-full df-well py-1 text-[11px] font-medium shrink-0',
        compact ? 'px-1.5' : 'px-2.5',
        'text-[var(--df-text-muted)] hover:text-[var(--df-text)] transition-colors'
      )}
    >
      {connected ? (
        <ShieldCheck className="h-3.5 w-3.5" style={{ color }} />
      ) : (
        <ShieldOff className="h-3.5 w-3.5" style={{ color }} />
      )}
      {compact ? (
        <span className="sr-only">{text}</span>
      ) : (
        <span style={{ color: connected ? color : undefined }}>{text}</span>
      )}
      {connected && mode && !compact && (
        <span className="text-[var(--df-text-faint)]">· {mode}</span>
      )}
    </NavLink>
  );
}

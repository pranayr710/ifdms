import { useEffect } from 'react';
import { NavLink } from 'react-router-dom';
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { Gauge } from 'lucide-react';
import { daemonLink } from '@/services/daemon/daemonLink';
import { useDaemon } from '@/hooks/useDaemon';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/Card';

const iconChip =
  'flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[#8F87FA]/30 bg-[#6D64F0]/12 text-[var(--df-accent-secondary)]';

function minutes(m: number): string {
  if (m < 60) return `${Math.round(m)}m`;
  return `${Math.floor(m / 60)}h ${Math.round(m % 60)}m`;
}

/**
 * Today, as measured by the daemon rather than logged by hand: focused, neutral
 * and distracted minutes per planned block, by hour, and what distracted you.
 */
export function MeasuredFocusCard() {
  const { status, stats } = useDaemon();

  useEffect(() => {
    if (status === 'connected') daemonLink.requestStats();
  }, [status]);

  if (status === 'unpaired' || status === 'wrong_code') {
    return (
      <p className="text-[11px] text-[var(--df-text-faint)]">
        Want focus measured, not just logged?{' '}
        <NavLink to="/settings#focus-guard" className="text-[var(--df-accent-secondary)] hover:underline">
          Pair the focus guard
        </NavLink>{' '}
        and this page shows how much of each planned block you really spent focused.
      </p>
    );
  }

  const total = stats ? stats.focus_min + stats.neutral_min + stats.distraction_min : 0;
  const pct = (v: number) => (total > 0 ? Math.round((v / total) * 100) : 0);

  return (
    <Card elevated>
      <CardHeader>
        <div className="flex items-center gap-2.5">
          <div className={iconChip}>
            <Gauge className="h-4 w-4" />
          </div>
          <div>
            <p className="df-eyebrow">Today · measured by the focus guard</p>
            <CardTitle>Planned vs. actual</CardTitle>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {!stats || total === 0 ? (
          <p className="text-xs text-[var(--df-text-muted)]">
            {status === 'connected'
              ? 'Nothing measured yet today. Keep the planner open while you work.'
              : 'The daemon is not running, so there is nothing to show right now.'}
          </p>
        ) : (
          <>
            <div className="grid grid-cols-3 gap-2 text-center">
              {[
                { label: 'Focused', v: stats.focus_min, color: 'var(--df-success)' },
                { label: 'Neutral', v: stats.neutral_min, color: 'var(--df-text-muted)' },
                { label: 'Distracted', v: stats.distraction_min, color: 'var(--df-error)' },
              ].map((x) => (
                <div key={x.label} className="rounded-2xl df-well px-2 py-3">
                  <p className="font-mono-tabular text-lg font-semibold" style={{ color: x.color }}>
                    {minutes(x.v)}
                  </p>
                  <p className="text-[11px] text-[var(--df-text-faint)]">
                    {x.label} · {pct(x.v)}%
                  </p>
                </div>
              ))}
            </div>

            <div className="space-y-2">
              <p className="df-eyebrow">Per planned block</p>
              {stats.blocks.map((b) => {
                const t = b.focus_min + b.neutral_min + b.distraction_min || 1;
                return (
                  <div key={b.title} className="space-y-1">
                    <div className="flex items-baseline justify-between gap-3 text-xs">
                      <span className="truncate text-[var(--df-text)]">{b.title}</span>
                      <span className="shrink-0 font-mono-tabular text-[var(--df-text-muted)]">
                        {Math.round((b.focus_min / t) * 100)}% focused · {minutes(t)}
                      </span>
                    </div>
                    <div
                      className="flex h-1.5 w-full overflow-hidden rounded-full bg-[var(--df-inset)]"
                      role="img"
                      aria-label={`${b.title}: ${minutes(b.focus_min)} focused, ${minutes(b.neutral_min)} neutral, ${minutes(b.distraction_min)} distracted`}
                    >
                      <span style={{ width: `${(b.focus_min / t) * 100}%`, background: 'var(--df-success)' }} />
                      <span style={{ width: `${(b.neutral_min / t) * 100}%`, background: 'var(--df-text-faint)' }} />
                      <span style={{ width: `${(b.distraction_min / t) * 100}%`, background: 'var(--df-error)' }} />
                    </div>
                  </div>
                );
              })}
            </div>

            {stats.hourly.length > 0 && (
              <div className="h-40 w-full rounded-2xl df-well px-1 pt-3 pb-1">
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={stats.hourly.map((h) => ({ ...h, hourLabel: `${h.hour}:00` }))}>
                    <XAxis dataKey="hourLabel" stroke="var(--df-text-faint)" fontSize={10} tickLine={false} axisLine={false} />
                    <YAxis stroke="var(--df-text-faint)" fontSize={10} tickLine={false} axisLine={false} width={28} />
                    <Tooltip
                      cursor={{ fill: 'rgba(143,135,250,0.08)' }}
                      contentStyle={{
                        background: 'var(--df-elevated)',
                        border: '1px solid var(--df-border-strong)',
                        borderRadius: 12,
                        color: 'var(--df-text)',
                        fontSize: '12px',
                      }}
                    />
                    <Bar dataKey="focus_min" name="Focused (min)" stackId="a" fill="#22C55E" maxBarSize={18} />
                    <Bar dataKey="distraction_min" name="Distracted (min)" stackId="a" fill="#F06A6A" radius={[4, 4, 0, 0]} maxBarSize={18} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            )}

            {stats.top_distractions.length > 0 && (
              <div className="space-y-1">
                <p className="df-eyebrow">What pulled you away</p>
                {stats.top_distractions.map((d) => (
                  <div key={d.title} className="flex justify-between gap-3 text-xs">
                    <span className="truncate text-[var(--df-text-muted)]">{d.title}</span>
                    <span className="shrink-0 font-mono-tabular text-[var(--df-error)]">{minutes(d.minutes)}</span>
                  </div>
                ))}
              </div>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}

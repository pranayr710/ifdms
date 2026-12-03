import { useMemo, useState } from 'react';
import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { CalendarCheck2, CalendarRange, Lightbulb } from 'lucide-react';
import { daemonLink, groupOf, type DaemonBlockStats } from '@/services/daemon/daemonLink';
import { useDaemon } from '@/hooks/useDaemon';
import { blockKey, useCurrentPlan } from '@/hooks/useCurrentPlan';
import { setScheduleBlockStatus } from '@/services/storage/repositories';
import { useToast } from '@/app/providers/ToastProvider';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/Card';
import { Badge, type BadgeTone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import type { ResolvedScheduleBlock, ScheduleBlockStatus } from '@/types';

const iconChip =
  'flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[#8F87FA]/30 bg-[#6D64F0]/12 text-[var(--df-accent-secondary)]';

const tooltipStyle = {
  background: 'var(--df-elevated)',
  border: '1px solid var(--df-border-strong)',
  borderRadius: 12,
  color: 'var(--df-text)',
  fontSize: '12px',
};

function Header({ icon: Icon, eyebrow, title }: { icon: typeof Lightbulb; eyebrow: string; title: string }) {
  return (
    <CardHeader>
      <div className="flex items-center gap-2.5">
        <div className={iconChip}>
          <Icon className="h-4 w-4" />
        </div>
        <div>
          <p className="df-eyebrow">{eyebrow}</p>
          <CardTitle>{title}</CardTitle>
        </div>
      </div>
    </CardHeader>
  );
}

// ── 1. End-of-day review ────────────────────────────────────────────────────

type Suggested = Exclude<ScheduleBlockStatus, 'planned' | 'skipped'>;

/** Measured focus share -> suggested status. */
function suggestStatus(focusPct: number): Suggested {
  if (focusPct >= 60) return 'done';
  if (focusPct >= 25) return 'partial';
  return 'wasted';
}

const STATUS_TONE: Record<Suggested, BadgeTone> = { done: 'success', partial: 'warning', wasted: 'error' };

interface ReviewItem {
  block: ResolvedScheduleBlock;
  measured: DaemonBlockStats;
  totalMin: number;
  focusPct: number;
  status: Suggested;
}

function ReviewCard({ items }: { items: ReviewItem[] }) {
  const { toast } = useToast();
  const [applied, setApplied] = useState<string[]>([]);
  const pending = items.filter((i) => !applied.includes(blockKey(i.block)));

  const apply = async (list: ReviewItem[]) => {
    for (const i of list) {
      await setScheduleBlockStatus(i.block, i.status, {
        addSeconds: i.status === 'wasted' ? undefined : Math.round(i.measured.focus_min * 60),
      });
    }
    setApplied((a) => [...a, ...list.map((i) => blockKey(i.block))]);
    toast(list.length === 1 ? `${list[0]!.block.title} marked ${list[0]!.status}` : `${list.length} blocks reviewed`, {
      description: 'Statuses and focused minutes come from what the focus guard measured.',
      tone: 'success',
    });
  };

  if (pending.length === 0) return null;

  return (
    <Card>
      <Header icon={CalendarCheck2} eyebrow="End of block review" title="How did today's blocks go?" />
      <CardContent className="space-y-2">
        {pending.map((i) => (
          <div key={blockKey(i.block)} className="flex items-center justify-between gap-3 rounded-xl df-well px-3 py-2">
            <div className="min-w-0">
              <p className="truncate text-xs font-medium text-[var(--df-text)]">
                {i.block.title}
                <span className="font-normal text-[var(--df-text-faint)]">
                  {' '}· {i.block.startTime}–{i.block.endTime}
                </span>
              </p>
              <p className="text-[11px] text-[var(--df-text-muted)]">
                {i.focusPct}% focused · {Math.round(i.measured.focus_min)} of {Math.round(i.totalMin)} min measured
              </p>
            </div>
            <div className="flex shrink-0 items-center gap-2">
              <Badge tone={STATUS_TONE[i.status]}>{i.status}</Badge>
              <Button size="sm" variant="secondary" onClick={() => void apply([i])}>
                Apply
              </Button>
            </div>
          </div>
        ))}
        {pending.length > 1 && (
          <Button size="sm" onClick={() => void apply(pending)}>
            Apply all {pending.length}
          </Button>
        )}
        <p className="text-[11px] text-[var(--df-text-faint)]">
          60%+ focused: done (focused minutes logged) · 25–60%: partial · under 25%: wasted.
        </p>
      </CardContent>
    </Card>
  );
}

// ── 5. Coach ────────────────────────────────────────────────────────────────

function CoachCard() {
  const { stats, rules } = useDaemon();
  const { toast } = useToast();
  const items = stats?.coach ?? [];
  if (items.length === 0) return null;

  return (
    <Card>
      <Header icon={Lightbulb} eyebrow="Coach · last 1–2 weeks" title="Suggestions" />
      <CardContent className="space-y-2">
        {items.map((s) => {
          const group = s.action ? groupOf(s.action.category) : null;
          const done = !!(s.action && group && rules[group].block.includes(s.action.domain));
          return (
            <div key={s.text} className="flex items-start justify-between gap-3 rounded-xl df-well px-3 py-2">
              <p className="text-xs leading-relaxed text-[var(--df-text-muted)]">{s.text}</p>
              {s.action && group && (
                <Button
                  size="sm"
                  variant={done ? 'ghost' : 'secondary'}
                  disabled={done}
                  className="shrink-0"
                  onClick={() => {
                    daemonLink.addRule(group, 'block', s.action!.domain);
                    toast(`${s.action!.domain} is now blocked in those blocks`, {
                      description: 'Change it any time in Settings → Site rules by block.',
                      tone: 'success',
                    });
                  }}
                >
                  {done ? 'Blocked' : 'Block it'}
                </Button>
              )}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

// ── 4. Weekly report ────────────────────────────────────────────────────────

const shortDay = (iso: string) =>
  new Date(`${iso}T12:00:00`).toLocaleDateString('en-IN', { weekday: 'short' });

function WeeklyReportCard() {
  const { stats } = useDaemon();
  const week = stats?.week;
  if (!week || week.focus_min + week.distraction_min === 0) return null;

  return (
    <Card>
      <Header icon={CalendarRange} eyebrow="Last 7 days · measured" title="Weekly focus report" />
      <CardContent className="space-y-4">
        <p className="text-xs text-[var(--df-text-muted)]">
          <span className="font-mono-tabular text-[var(--df-success)]">{Math.round(week.focus_min / 6) / 10}h</span>{' '}
          focused, <span className="font-mono-tabular text-[var(--df-error)]">{Math.round(week.distraction_min)} min</span>{' '}
          distracted · {week.focus_pct}% of measured time focused.
        </p>
        <div className="h-36 w-full rounded-2xl df-well px-1 pt-3 pb-1">
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={week.days.map((d) => ({ ...d, day: shortDay(d.date) }))}>
              <XAxis dataKey="day" stroke="var(--df-text-faint)" fontSize={10} tickLine={false} axisLine={false} />
              <YAxis stroke="var(--df-text-faint)" fontSize={10} tickLine={false} axisLine={false} width={28} />
              <Tooltip cursor={{ fill: 'rgba(143,135,250,0.08)' }} contentStyle={tooltipStyle} />
              <Bar dataKey="focus_min" name="Focused (min)" stackId="a" fill="#22C55E" maxBarSize={22} />
              <Bar dataKey="distraction_min" name="Distracted (min)" stackId="a" fill="#F06A6A" radius={[4, 4, 0, 0]} maxBarSize={22} />
            </BarChart>
          </ResponsiveContainer>
        </div>
        <div className="space-y-1.5">
          <p className="df-eyebrow">By kind of block</p>
          {week.categories.map((c) => (
            <div key={c.category} className="flex items-center gap-3 text-xs">
              <span className="w-28 shrink-0 truncate capitalize text-[var(--df-text)]">{c.label}</span>
              <span className="h-1.5 flex-1 overflow-hidden rounded-full bg-[var(--df-inset)]">
                <span className="block h-full rounded-full bg-[var(--df-success)]" style={{ width: `${c.focus_pct}%` }} />
              </span>
              <span className="w-24 shrink-0 text-right font-mono-tabular text-[var(--df-text-muted)]">
                {c.focus_pct}% · {Math.round(c.focus_min + c.neutral_min + c.distraction_min)}m
              </span>
            </div>
          ))}
        </div>
        {(week.best_hours.length > 0 || week.worst_hours.length > 0) && (
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-2 text-xs">
            <div>
              <p className="df-eyebrow mb-1">Best hours</p>
              {week.best_hours.map((h) => (
                <p key={h.hour} className="text-[var(--df-text-muted)]">
                  <span className="font-mono-tabular text-[var(--df-success)]">{h.hour}:00</span> · {h.focus_pct}% focused
                </p>
              ))}
            </div>
            <div>
              <p className="df-eyebrow mb-1">Hardest hours</p>
              {week.worst_hours.map((h) => (
                <p key={h.hour} className="text-[var(--df-text-muted)]">
                  <span className="font-mono-tabular text-[var(--df-error)]">{h.hour}:00</span> · {h.focus_pct}% focused
                </p>
              ))}
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Review, coach and weekly report: everything built on what the daemon measured. */
export function GuardInsights() {
  const { status, stats } = useDaemon();
  const { today, istNow } = useCurrentPlan();

  const review = useMemo<ReviewItem[]>(() => {
    if (!stats || stats.date !== istNow.dateKey) return [];
    const byTitle = new Map(stats.blocks.map((b) => [b.title, b]));
    return today
      .filter((b) => b.status === 'planned' && !b.crossesMidnight && b.endMinutes <= istNow.minutesFromMidnight)
      .flatMap((block) => {
        const measured = byTitle.get(block.title);
        if (!measured) return [];
        const totalMin = measured.focus_min + measured.neutral_min + measured.distraction_min;
        if (totalMin < 5) return [];
        const focusPct = Math.round((measured.focus_min / totalMin) * 100);
        return [{ block, measured, totalMin, focusPct, status: suggestStatus(focusPct) }];
      });
  }, [stats, today, istNow.dateKey, istNow.minutesFromMidnight]);

  if (status === 'unpaired' || status === 'wrong_code') return null;

  return (
    <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
      <ReviewCard items={review} />
      <CoachCard />
      <WeeklyReportCard />
    </div>
  );
}

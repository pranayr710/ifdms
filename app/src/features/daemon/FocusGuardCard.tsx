import { useEffect, useRef, useState } from 'react';
import { useLocation } from 'react-router-dom';
import { ShieldCheck } from 'lucide-react';
import { daemonLink, type DaemonStatus } from '@/services/daemon/daemonLink';
import { FOCUS_LABEL_TEXT, useDaemon } from '@/hooks/useDaemon';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/Card';
import { Badge, type BadgeTone } from '@/components/ui/Badge';
import { Button } from '@/components/ui/Button';
import { FieldLabel, Input } from '@/components/ui/FormControls';

const ICON_CHIP =
  'flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[#8F87FA]/30 bg-[#6D64F0]/12 text-[var(--df-accent-secondary)]';

const STATUS: Record<DaemonStatus, { text: string; tone: BadgeTone }> = {
  unpaired: { text: 'Not set up', tone: 'neutral' },
  connecting: { text: 'Connecting…', tone: 'info' },
  connected: { text: 'Connected', tone: 'success' },
  offline: { text: 'Daemon not running', tone: 'warning' },
  wrong_code: { text: 'Wrong or expired code', tone: 'error' },
};

/** Settings card: pair the planner with the DayForge daemon and choose how they work together. */
export function FocusGuardCard() {
  const { status, autoMode, live, mode, modeReason } = useDaemon();
  const [code, setCode] = useState('');
  const ref = useRef<HTMLDivElement | null>(null);
  const location = useLocation();

  useEffect(() => {
    if (location.hash === '#focus-guard') ref.current?.scrollIntoView({ behavior: 'smooth' });
  }, [location.hash]);

  const paired = status !== 'unpaired' && status !== 'wrong_code';
  const s = STATUS[status];

  return (
    <div id="focus-guard" ref={ref}>
      <Card>
        <CardHeader>
          <div className="flex w-full items-center justify-between gap-3">
            <div className="flex items-center gap-3">
              <span className={ICON_CHIP} aria-hidden="true">
                <ShieldCheck className="h-4 w-4" />
              </span>
              <div>
                <p className="df-eyebrow">Focus guard</p>
                <CardTitle className="mt-0.5">DayForge daemon</CardTitle>
              </div>
            </div>
            <Badge tone={s.tone}>{s.text}</Badge>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <p className="text-xs leading-relaxed text-[var(--df-text-muted)]">
            The daemon runs on this computer, watches which window and site you are on, and warns
            you, then closes the tab, when you drift. Linked to the planner, it follows your
            timetable: Deep mode in DSA and project blocks, Balanced in class, Light in breaks,
            Deep whenever the focus timer runs. It also measures how much of each planned block you
            really spent focused (see Analytics). Nothing leaves this computer.
          </p>

          {!paired ? (
            <form
              className="flex flex-col gap-2 sm:flex-row sm:items-end"
              onSubmit={(e) => {
                e.preventDefault();
                if (/^\d{6}$/.test(code.trim())) daemonLink.pair(code);
              }}
            >
              <div className="flex-1">
                <FieldLabel htmlFor="daemon-code">Pairing code</FieldLabel>
                <Input
                  id="daemon-code"
                  inputMode="numeric"
                  autoComplete="off"
                  maxLength={6}
                  placeholder="6 digits from http://127.0.0.1:5000"
                  value={code}
                  onChange={(e) => setCode(e.target.value.replace(/\D/g, ''))}
                />
              </div>
              <Button type="submit" disabled={code.length !== 6}>
                Pair
              </Button>
            </form>
          ) : (
            <div className="space-y-3">
              {status === 'connected' && live && (
                <p className="text-xs text-[var(--df-text-muted)]">
                  Now: <span className="text-[var(--df-text)]">{FOCUS_LABEL_TEXT[live.label] ?? live.label}</span>
                  {' · '}score {live.score}
                  {mode && (
                    <>
                      {' · '}
                      {mode} mode{modeReason ? ` for ${modeReason}` : ''}
                    </>
                  )}
                </p>
              )}
              {status === 'offline' && (
                <p className="text-xs text-[var(--df-text-muted)]">
                  Start it with <code className="font-mono-tabular">scripts\start-daemon.bat</code>; the
                  planner reconnects by itself.
                </p>
              )}
              <label className="flex items-start gap-2.5 text-xs text-[var(--df-text-muted)] cursor-pointer">
                <input
                  type="checkbox"
                  className="mt-0.5 accent-[#6D64F0]"
                  checked={autoMode}
                  onChange={(e) => daemonLink.setAutoMode(e.target.checked)}
                />
                <span>
                  <span className="text-[var(--df-text)]">Let my timetable choose the mode.</span>{' '}
                  Off: the daemon only measures; you pick the mode yourself. A mode you pick by hand
                  always holds until the next block.
                </span>
              </label>
              <Button variant="ghost" size="sm" onClick={() => daemonLink.unpair()}>
                Unpair
              </Button>
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

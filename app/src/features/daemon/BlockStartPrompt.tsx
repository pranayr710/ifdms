import { useEffect, useRef, useState } from 'react';
import { Bell, Play, X } from 'lucide-react';
import { blockKey, useCurrentPlan } from '@/hooks/useCurrentPlan';
import { useFocusTimer } from '@/app/providers/FocusProvider';
import { groupOf } from '@/services/daemon/daemonLink';
import { Button } from '@/components/ui/Button';

const DISMISSED_KEY = 'dayforge.blockPrompt.dismissed.v1';

function loadDismissed(): string[] {
  try {
    return JSON.parse(window.localStorage.getItem(DISMISSED_KEY) ?? '[]') as string[];
  } catch {
    return [];
  }
}

function saveDismissed(keys: string[]) {
  try {
    window.localStorage.setItem(DISMISSED_KEY, JSON.stringify(keys.slice(-50)));
  } catch {
    // ignore
  }
}

/**
 * When a deep-work block (DSA, project, placement…) is under way and the focus
 * timer is not running, offer to start it for that block. Also a browser
 * notification when the block starts while DayForge is in the background (if
 * the user allowed notifications). With the daemon paired, starting the timer
 * also puts it in Deep mode.
 */
export function BlockStartPrompt() {
  const { currentBlock } = useCurrentPlan();
  const { isRunning, hasLinkedSchedule, openFocus } = useFocusTimer();
  const [dismissed, setDismissed] = useState<string[]>(loadDismissed);
  const [permission, setPermission] = useState<NotificationPermission | 'unsupported'>(() =>
    typeof Notification === 'undefined' ? 'unsupported' : Notification.permission
  );
  const notified = useRef<string | null>(null);

  const key = currentBlock ? blockKey(currentBlock) : null;
  const eligible =
    currentBlock &&
    key &&
    groupOf(currentBlock.category) === 'deep' &&
    currentBlock.status === 'planned' &&
    !isRunning &&
    !hasLinkedSchedule &&
    !dismissed.includes(key);

  const start = () => {
    if (!currentBlock) return;
    openFocus({ scheduleBlock: currentBlock, taskTitle: currentBlock.title });
  };

  useEffect(() => {
    if (!eligible || !currentBlock || !key || notified.current === key) return;
    notified.current = key;
    if (permission === 'granted' && document.hidden) {
      const n = new Notification(`${currentBlock.title} has started`, {
        body: `Planned until ${currentBlock.endTime}. Click to start the focus timer.`,
        tag: key,
      });
      n.onclick = () => {
        window.focus();
        start();
        n.close();
      };
    }
    // start() is stable enough for a one-off notification click
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [eligible, key, permission]);

  if (!eligible || !currentBlock || !key) return null;

  const dismiss = () => {
    const next = [...dismissed, key];
    setDismissed(next);
    saveDismissed(next);
  };

  return (
    <div
      role="status"
      className="mb-4 flex flex-col gap-3 rounded-2xl border border-[#8F87FA]/35 bg-[#6D64F0]/10 px-4 py-3 sm:flex-row sm:items-center sm:justify-between"
    >
      <div className="min-w-0">
        <p className="text-sm font-medium text-[var(--df-text)] truncate">
          {currentBlock.title} is on now
          <span className="text-[var(--df-text-muted)] font-normal">
            {' '}· {currentBlock.startTime}–{currentBlock.endTime}
          </span>
        </p>
        <p className="text-xs text-[var(--df-text-muted)]">
          Start the focus timer for it? The focus guard goes into Deep mode while it runs.
        </p>
      </div>
      <div className="flex items-center gap-2 shrink-0">
        {permission === 'default' && (
          <Button
            variant="ghost"
            size="sm"
            onClick={() => Notification.requestPermission().then(setPermission)}
            title="Get a browser notification when a focus block starts"
          >
            <Bell className="h-3.5 w-3.5" />
            Notify me
          </Button>
        )}
        <Button variant="ghost" size="sm" onClick={dismiss} aria-label="Not now">
          <X className="h-3.5 w-3.5" />
          Not now
        </Button>
        <Button size="sm" onClick={start}>
          <Play className="h-3.5 w-3.5" />
          Start focus
        </Button>
      </div>
    </div>
  );
}

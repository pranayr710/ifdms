import { useEffect, useMemo } from 'react';
import { blockKey, useCurrentPlan } from '@/hooks/useCurrentPlan';
import { daemonLink } from '@/services/daemon/daemonLink';
import { useFocusTimer } from './FocusProvider';

/**
 * Keeps the daemon told about the plan: the block scheduled right now (from the
 * same schedule engine the Overview uses) and the focus timer. Renders nothing;
 * does nothing visible when no daemon is paired.
 */
export function DaemonBridge() {
  const { ready, currentBlock, nextBlock, istNow } = useCurrentPlan();
  const { isRunning, taskTitle, linkedCategory, elapsedSeconds } = useFocusTimer();
  const minute = istNow.minutesFromMidnight;

  const plan = useMemo(() => {
    if (!ready) return null;
    void minute; // re-sent every minute so the daemon knows the planner is open
    return {
      block_id: currentBlock ? blockKey(currentBlock) : '',
      title: currentBlock?.title ?? '',
      category: currentBlock?.category ?? '',
      end_time: currentBlock?.endTime ?? '',
      next_title: nextBlock?.title ?? '',
      next_start: nextBlock?.startTime ?? '',
    };
  }, [ready, currentBlock, nextBlock, minute]);

  useEffect(() => {
    if (plan) daemonLink.sendPlan(plan);
  }, [plan]);

  const timerState = isRunning ? 'running' : elapsedSeconds > 0 ? 'paused' : 'stopped';
  useEffect(() => {
    daemonLink.sendTimer({ state: timerState, title: taskTitle, category: linkedCategory });
  }, [timerState, taskTitle, linkedCategory]);

  return null;
}

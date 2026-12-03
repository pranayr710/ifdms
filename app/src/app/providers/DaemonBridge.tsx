import { useEffect, useMemo } from 'react';
import { useLiveQuery } from 'dexie-react-hooks';
import { db } from '@/services/storage/db';
import { DEFAULT_USER_ID } from '@/config/personalPlan';
import { useIstClock } from '@/hooks/useIstClock';
import { addDaysToDateKey } from '@/lib/dateUtils';
import { findCurrentAndNextBlocks, resolveDaySchedule } from '@/lib/scheduleEngine';
import { daemonLink } from '@/services/daemon/daemonLink';
import { useFocusTimer } from './FocusProvider';

/**
 * Keeps the daemon told about the plan: the block scheduled right now (from the
 * same schedule engine the Overview uses) and the focus timer. Renders nothing;
 * does nothing visible when no daemon is paired.
 */
export function DaemonBridge() {
  const profile = useLiveQuery(() => db.userProfile.get(DEFAULT_USER_ID), []);
  const templates = useLiveQuery(() => db.scheduleTemplates.toArray(), []);
  const instances = useLiveQuery(() => db.scheduleInstances.toArray(), []);
  const istNow = useIstClock(profile?.timezone ?? 'Asia/Kolkata');
  const { isRunning, taskTitle, linkedCategory, elapsedSeconds } = useFocusTimer();

  const plan = useMemo(() => {
    if (!templates || !instances) return null;
    const args = { templates, instances, electiveThreeName: profile?.electiveThreeName };
    const today = resolveDaySchedule({ dateKey: istNow.dateKey, ...args });
    const yesterday = resolveDaySchedule({
      dateKey: addDaysToDateKey(istNow.dateKey, -1),
      ...args,
    });
    const { currentBlock, nextBlock } = findCurrentAndNextBlocks(
      today,
      istNow.minutesFromMidnight,
      yesterday
    );
    return {
      block_id: currentBlock
        ? `${currentBlock.dateKey}/${currentBlock.instanceId ?? currentBlock.templateId ?? currentBlock.startTime}`
        : '',
      title: currentBlock?.title ?? '',
      category: currentBlock?.category ?? '',
      end_time: currentBlock?.endTime ?? '',
      next_title: nextBlock?.title ?? '',
      next_start: nextBlock?.startTime ?? '',
    };
  }, [templates, instances, profile?.electiveThreeName, istNow.dateKey, istNow.minutesFromMidnight]);

  // Re-sent when the block changes and every minute (the clock ticks every 30 s),
  // so the daemon knows the planner is still open.
  useEffect(() => {
    if (plan) daemonLink.sendPlan(plan);
  }, [plan]);

  const timerState = isRunning ? 'running' : elapsedSeconds > 0 ? 'paused' : 'stopped';
  useEffect(() => {
    daemonLink.sendTimer({ state: timerState, title: taskTitle, category: linkedCategory });
  }, [timerState, taskTitle, linkedCategory]);

  return null;
}

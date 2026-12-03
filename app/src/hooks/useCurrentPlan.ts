import { useMemo } from 'react';
import { useLiveQuery } from 'dexie-react-hooks';
import { db } from '@/services/storage/db';
import { DEFAULT_USER_ID } from '@/config/personalPlan';
import { useIstClock } from '@/hooks/useIstClock';
import { addDaysToDateKey } from '@/lib/dateUtils';
import { findCurrentAndNextBlocks, resolveDaySchedule } from '@/lib/scheduleEngine';
import type { ResolvedScheduleBlock } from '@/types';

export function blockKey(b: ResolvedScheduleBlock): string {
  return `${b.dateKey}/${b.instanceId ?? b.templateId ?? b.startTime}`;
}

/** Today's resolved schedule, and the block planned right now and next. */
export function useCurrentPlan() {
  const profile = useLiveQuery(() => db.userProfile.get(DEFAULT_USER_ID), []);
  const templates = useLiveQuery(() => db.scheduleTemplates.toArray(), []);
  const instances = useLiveQuery(() => db.scheduleInstances.toArray(), []);
  const istNow = useIstClock(profile?.timezone ?? 'Asia/Kolkata');

  return useMemo(() => {
    if (!templates || !instances) {
      return { ready: false, today: [], currentBlock: null, nextBlock: null, istNow };
    }
    const args = { templates, instances, electiveThreeName: profile?.electiveThreeName };
    const today = resolveDaySchedule({ dateKey: istNow.dateKey, ...args });
    const yesterday = resolveDaySchedule({ dateKey: addDaysToDateKey(istNow.dateKey, -1), ...args });
    const { currentBlock, nextBlock } = findCurrentAndNextBlocks(
      today,
      istNow.minutesFromMidnight,
      yesterday
    );
    return { ready: true, today, currentBlock, nextBlock, istNow };
  }, [templates, instances, profile?.electiveThreeName, istNow]);
}

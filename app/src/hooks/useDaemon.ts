import { useSyncExternalStore } from 'react';
import { daemonLink, type DaemonState } from '@/services/daemon/daemonLink';

/** Live state of the link to the DayForge daemon (see services/daemon/daemonLink.ts). */
export function useDaemon(): DaemonState {
  return useSyncExternalStore(daemonLink.subscribe, daemonLink.getSnapshot);
}

export const FOCUS_LABEL_TEXT: Record<string, string> = {
  DEEP_FOCUS: 'Deep focus',
  STUDY: 'Studying',
  NEUTRAL: 'Neutral',
  DRIFT: 'Drifting',
  DISTRACTION: 'Distracted',
};

export const FOCUS_LABEL_COLOR: Record<string, string> = {
  DEEP_FOCUS: 'var(--df-success)',
  STUDY: 'var(--df-success)',
  NEUTRAL: 'var(--df-text-muted)',
  DRIFT: 'var(--df-warning)',
  DISTRACTION: 'var(--df-error)',
};

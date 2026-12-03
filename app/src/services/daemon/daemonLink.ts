/**
 * The link from the planner to the DayForge daemon (daemon/ in this repo).
 *
 * The daemon watches the screen and blocks distractions. Through this link the
 * planner tells it what is planned right now and whether the focus timer is
 * running (so it can pick its strictness mode and book focus time per block),
 * and gets back the live focus state and today's measured focus.
 *
 * Optional: the app works exactly as before without a daemon. The link is
 * opened only after pairing (6-digit code from the daemon's dashboard), which
 * buys the daemon's token; the token stays in this browser's localStorage.
 * Protocol: docs/protocol.md.
 */

const WS_URL = 'ws://127.0.0.1:8765';
const TOKEN_KEY = 'dayforge.daemon.token.v1';
const AUTO_MODE_KEY = 'dayforge.daemon.autoMode.v1';
const RULES_KEY = 'dayforge.daemon.rules.v1';
const CLOSE_AUTH_FAILED = 4001;
const STATS_EVERY_MS = 60_000;

export type DaemonStatus =
  | 'unpaired'      // never paired: nothing to connect with
  | 'connecting'
  | 'connected'
  | 'offline'       // paired, but the daemon is not running
  | 'wrong_code';

export type FocusLabel = 'DEEP_FOCUS' | 'STUDY' | 'NEUTRAL' | 'DRIFT' | 'DISTRACTION';

export interface DaemonLive {
  label: FocusLabel | string;
  score: number;
  window: string;
  streakMin: number;
}

export interface DaemonBlockStats {
  title: string;
  category: string;
  focus_min: number;
  neutral_min: number;
  distraction_min: number;
}

// ── Per-block site rules ───────────────────────────────────────────────────
// Planner categories grouped into three kinds of block; each kind has its own
// extra blocked sites and sites that count as work (e.g. YouTube in classes).

export type RuleGroup = 'deep' | 'class' | 'break';

export const RULE_GROUPS: { id: RuleGroup; label: string; categories: string[] }[] = [
  { id: 'deep', label: 'Deep work blocks (DSA, projects, placement, career, labs)',
    categories: ['dsa', 'project', 'placement', 'career', 'awareness', 'lab'] },
  { id: 'class', label: 'Classes (class, mentoring, CIR)', categories: ['class', 'mentoring', 'cir'] },
  { id: 'break', label: 'Breaks and routine', categories: ['break', 'routine', 'personal'] },
];

export function groupOf(category: string): RuleGroup | null {
  return RULE_GROUPS.find((g) => g.categories.includes(category))?.id ?? null;
}

export type BlockRules = Record<RuleGroup, { block: string[]; allow: string[] }>;

const EMPTY_RULES: BlockRules = {
  deep: { block: [], allow: [] },
  class: { block: [], allow: [] },
  break: { block: [], allow: [] },
};

export function normaliseDomain(raw: string): string | null {
  const host = raw.trim().toLowerCase().replace(/^[a-z]+:\/\//, '').split('/')[0] ?? '';
  const d = host.replace(/^www\./, '');
  return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(d) ? d : null;
}

function loadRules(): BlockRules {
  try {
    const parsed = JSON.parse(readStorage(RULES_KEY) ?? 'null') as Partial<BlockRules> | null;
    const out = structuredClone(EMPTY_RULES);
    for (const g of RULE_GROUPS) {
      const r = parsed?.[g.id];
      if (r) {
        out[g.id].block = (r.block ?? []).filter((x) => typeof x === 'string');
        out[g.id].allow = (r.allow ?? []).filter((x) => typeof x === 'string');
      }
    }
    return out;
  } catch {
    return structuredClone(EMPTY_RULES);
  }
}

export interface WeeklyReport {
  days: { date: string; focus_min: number; neutral_min: number; distraction_min: number }[];
  categories: { category: string; label: string; focus_min: number; neutral_min: number;
    distraction_min: number; focus_pct: number }[];
  focus_min: number;
  distraction_min: number;
  focus_pct: number;
  best_hours: { hour: number; focus_pct: number; minutes: number }[];
  worst_hours: { hour: number; focus_pct: number; minutes: number }[];
}

export interface CoachSuggestion {
  kind: 'block_site' | 'weak_block' | 'time_of_day' | 'best_hours';
  text: string;
  action?: { type: 'block_site'; category: string; domain: string };
}

export interface DaemonStats {
  date: string;
  focus_min: number;
  neutral_min: number;
  distraction_min: number;
  blocks: DaemonBlockStats[];
  hourly: { hour: number; focus_min: number; distraction_min: number }[];
  top_distractions: { title: string; minutes: number }[];
  score?: number;
  mode?: string;
  week?: WeeklyReport;
  coach?: CoachSuggestion[];
}

export interface PlanPayload {
  block_id: string;
  title: string;
  category: string;
  end_time: string;
  next_title: string;
  next_start: string;
  auto_mode?: boolean;
  block_sites?: string;
  allow_sites?: string;
}

export interface TimerPayload {
  state: 'running' | 'paused' | 'stopped';
  title: string;
  category: string;
}

export interface DaemonState {
  status: DaemonStatus;
  autoMode: boolean;
  mode: string | null;
  modeReason: string | null;
  live: DaemonLive | null;
  stats: DaemonStats | null;
  rules: BlockRules;
}

function readStorage(key: string): string | null {
  try {
    return window.localStorage.getItem(key);
  } catch {
    return null;
  }
}

function writeStorage(key: string, value: string | null): void {
  try {
    if (value === null) window.localStorage.removeItem(key);
    else window.localStorage.setItem(key, value);
  } catch {
    // private mode / quota: the link simply will not persist
  }
}

class DaemonLink {
  private ws: WebSocket | null = null;
  private token: string | null = readStorage(TOKEN_KEY);
  private pairCode: string | null = null;
  private retryMs = 3000;
  private retryTimer: number | undefined;
  private statsTimer: number | undefined;
  private lastPlan: PlanPayload | null = null;
  private lastTimer: TimerPayload | null = null;
  private listeners = new Set<() => void>();

  private state: DaemonState = {
    status: this.token ? 'connecting' : 'unpaired',
    autoMode: readStorage(AUTO_MODE_KEY) !== '0',
    mode: null,
    modeReason: null,
    live: null,
    stats: null,
    rules: loadRules(),
  };

  constructor() {
    if (this.token) this.connect();
  }

  // ── React store interface (useSyncExternalStore) ─────────────────────────
  subscribe = (fn: () => void) => {
    this.listeners.add(fn);
    return () => this.listeners.delete(fn);
  };

  getSnapshot = () => this.state;

  private set(patch: Partial<DaemonState>) {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((fn) => fn());
  }

  // ── Connection ───────────────────────────────────────────────────────────
  pair(code: string) {
    this.pairCode = code.trim();
    this.retryMs = 3000;
    this.connect();
  }

  unpair() {
    this.token = null;
    writeStorage(TOKEN_KEY, null);
    window.clearTimeout(this.retryTimer);
    window.clearInterval(this.statsTimer);
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    this.set({ status: 'unpaired', live: null, stats: null, mode: null, modeReason: null });
  }

  setAutoMode(on: boolean) {
    writeStorage(AUTO_MODE_KEY, on ? '1' : '0');
    this.set({ autoMode: on });
    if (this.lastPlan) this.sendPlan(this.lastPlan);
  }

  setRules(rules: BlockRules) {
    writeStorage(RULES_KEY, JSON.stringify(rules));
    this.set({ rules });
    if (this.lastPlan) this.sendPlan(this.lastPlan);
  }

  /** Add one site to one kind of block's rules (used by the coach's "Block it"). */
  addRule(group: RuleGroup, kind: 'block' | 'allow', domain: string) {
    const d = normaliseDomain(domain);
    if (!d) return;
    const rules = structuredClone(this.state.rules);
    const other = kind === 'block' ? 'allow' : 'block';
    rules[group][other] = rules[group][other].filter((x) => x !== d);
    if (!rules[group][kind].includes(d)) rules[group][kind].push(d);
    this.setRules(rules);
  }

  private connect() {
    window.clearTimeout(this.retryTimer);
    if (!this.token && !this.pairCode) {
      this.set({ status: 'unpaired' });
      return;
    }
    this.ws?.close();
    this.set({ status: 'connecting' });
    let sock: WebSocket;
    try {
      sock = new WebSocket(WS_URL);
    } catch {
      this.scheduleRetry();
      return;
    }
    this.ws = sock;

    sock.onopen = () => {
      sock.send(
        JSON.stringify(
          this.pairCode
            ? { type: 'pair', code: this.pairCode }
            : { type: 'hello', token: this.token }
        )
      );
    };

    sock.onmessage = (e) => {
      let msg: { type?: string; payload?: Record<string, unknown> };
      try {
        msg = JSON.parse(e.data as string);
      } catch {
        return;
      }
      this.handle(msg.type ?? '', msg.payload ?? {});
    };

    sock.onclose = (e) => {
      if (sock !== this.ws) return;
      window.clearInterval(this.statsTimer);
      if (e.code === CLOSE_AUTH_FAILED) {
        if (this.pairCode) {
          this.pairCode = null;
          this.set({ status: this.token ? 'offline' : 'wrong_code' });
          if (this.token) this.scheduleRetry();
        } else {
          this.unpair(); // the daemon no longer knows this token
        }
        return;
      }
      this.set({ status: 'offline', live: null });
      this.scheduleRetry();
    };
  }

  private scheduleRetry() {
    window.clearTimeout(this.retryTimer);
    this.retryTimer = window.setTimeout(() => this.connect(), this.retryMs);
    this.retryMs = Math.min(this.retryMs * 2, 60_000);
  }

  private handle(type: string, p: Record<string, unknown>) {
    switch (type) {
      case 'paired':
        this.token = typeof p.token === 'string' ? p.token : null;
        writeStorage(TOKEN_KEY, this.token);
        this.pairCode = null;
        this.onWelcome();
        break;
      case 'welcome':
        this.onWelcome();
        break;
      case 'state_update':
        this.set({
          live: {
            label: String(p.label ?? 'NEUTRAL'),
            score: Number(p.current_score ?? 0),
            window: String(p.active_window ?? ''),
            streakMin: Number(p.streak_min ?? 0),
          },
        });
        break;
      case 'mode_changed':
        this.set({ mode: String(p.mode ?? '') || null });
        break;
      case 'plan_mode':
        this.set({ mode: String(p.mode ?? ''), modeReason: String(p.reason ?? '') });
        break;
      case 'stats':
        this.set({ stats: p as unknown as DaemonStats, mode: (p.mode as string) ?? this.state.mode });
        break;
      case 'daemon_stopping':
        this.set({ status: 'offline', live: null });
        break;
    }
  }

  private onWelcome() {
    this.retryMs = 3000;
    this.set({ status: 'connected' });
    if (this.lastPlan) this.sendPlan(this.lastPlan);
    if (this.lastTimer) this.sendTimer(this.lastTimer);
    this.requestStats();
    window.clearInterval(this.statsTimer);
    this.statsTimer = window.setInterval(() => this.requestStats(), STATS_EVERY_MS);
  }

  private send(type: string, payload: object) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN && this.state.status === 'connected') {
      this.ws.send(JSON.stringify({ type, payload }));
    }
  }

  // ── What the planner sends ───────────────────────────────────────────────
  sendPlan(plan: PlanPayload) {
    this.lastPlan = plan;
    const group = groupOf(plan.category);
    const r = group ? this.state.rules[group] : null;
    this.send('plan_update', {
      ...plan,
      auto_mode: this.state.autoMode,
      block_sites: r ? r.block.join(',') : '',
      allow_sites: r ? r.allow.join(',') : '',
    });
  }

  sendTimer(timer: TimerPayload) {
    this.lastTimer = timer;
    this.send('focus_timer', timer);
  }

  requestStats() {
    this.send('stats_request', {});
  }
}

export const daemonLink = new DaemonLink();

import { useState } from 'react';
import { ListFilter, X } from 'lucide-react';
import { daemonLink, normaliseDomain, RULE_GROUPS, type RuleGroup } from '@/services/daemon/daemonLink';
import { useDaemon } from '@/hooks/useDaemon';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/Card';
import { Button } from '@/components/ui/Button';
import { Input } from '@/components/ui/FormControls';

const ICON_CHIP =
  'flex h-8 w-8 shrink-0 items-center justify-center rounded-xl border border-[#8F87FA]/30 bg-[#6D64F0]/12 text-[var(--df-accent-secondary)]';

function SiteList({ group, kind }: { group: RuleGroup; kind: 'block' | 'allow' }) {
  const { rules } = useDaemon();
  const [draft, setDraft] = useState('');
  const [error, setError] = useState(false);
  const sites = rules[group][kind];

  const add = () => {
    const d = normaliseDomain(draft);
    if (!d) {
      setError(true);
      return;
    }
    daemonLink.addRule(group, kind, d);
    setDraft('');
    setError(false);
  };

  const remove = (d: string) => {
    const next = structuredClone(rules);
    next[group][kind] = next[group][kind].filter((x) => x !== d);
    daemonLink.setRules(next);
  };

  return (
    <div className="space-y-1.5">
      <p className="text-[11px] text-[var(--df-text-faint)]">
        {kind === 'block' ? 'Also block' : 'Count as work'}
      </p>
      <div className="flex flex-wrap gap-1.5">
        {sites.length === 0 && <span className="text-[11px] text-[var(--df-text-faint)]">none</span>}
        {sites.map((d) => (
          <span
            key={d}
            className="inline-flex items-center gap-1 rounded-full df-well px-2 py-0.5 font-mono-tabular text-[11px] text-[var(--df-text-muted)]"
          >
            {d}
            <button
              type="button"
              onClick={() => remove(d)}
              aria-label={`Remove ${d}`}
              className="text-[var(--df-text-faint)] hover:text-[var(--df-error)]"
            >
              <X className="h-3 w-3" />
            </button>
          </span>
        ))}
      </div>
      <form
        className="flex gap-1.5"
        onSubmit={(e) => {
          e.preventDefault();
          add();
        }}
      >
        <Input
          aria-label={`${kind === 'block' ? 'Block' : 'Allow'} a site`}
          placeholder={kind === 'block' ? 'instagram.com' : 'youtube.com'}
          value={draft}
          onChange={(e) => {
            setDraft(e.target.value);
            setError(false);
          }}
          aria-invalid={error}
          className="h-8 text-xs"
        />
        <Button type="submit" variant="secondary" size="sm" disabled={!draft.trim()}>
          Add
        </Button>
      </form>
      {error && <p className="text-[11px] text-[var(--df-error)]">Type a domain like example.com</p>}
    </div>
  );
}

/** Settings: which sites are blocked or allowed during each kind of planned block. */
export function BlockRulesCard() {
  const { status } = useDaemon();
  if (status === 'unpaired' || status === 'wrong_code') return null;

  return (
    <Card>
      <CardHeader>
        <div className="flex items-center gap-3">
          <span className={ICON_CHIP} aria-hidden="true">
            <ListFilter className="h-4 w-4" />
          </span>
          <div>
            <p className="df-eyebrow">Focus guard</p>
            <CardTitle className="mt-0.5">Site rules by block</CardTitle>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-xs text-[var(--df-text-muted)]">
          While a block of this kind is on, &ldquo;also block&rdquo; sites are blocked on top of your
          blocklist, and &ldquo;count as work&rdquo; sites are never warned about or closed (for
          example YouTube lectures during classes). Applies only while the planner is open.
        </p>
        {RULE_GROUPS.map((g) => (
          <div key={g.id} className="rounded-2xl df-well p-3 space-y-3">
            <p className="text-xs font-medium text-[var(--df-text)]">{g.label}</p>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <SiteList group={g.id} kind="block" />
              <SiteList group={g.id} kind="allow" />
            </div>
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

"use client";

/**
 * Admin-only: connect the organisation's own key, choose which of its models
 * the chat menu offers, and set the limits on it. With a key, every call for
 * the company uses it (answers, checks, document preparation), so the page
 * briefs the admin on sizing it. Laid out like three plain cards: the key and
 * its models, the limits, and one line on use.
 */

import { useCallback, useEffect, useState } from "react";

import { AppShell } from "@/components/shell/AppShell";
import { PageHeader } from "@/components/shell/PageHeader";
import { PageLoader } from "@/components/shell/PageLoader";
import { Icon, IconInput, ModelChips, ProviderGrid, TypedModelIds } from "@/components/admin/ModelSetup";
import { ProviderLogo } from "@/components/admin/ProviderPicker";
import { clearMeCache, useMe } from "@/lib/useMe";
import { ApiError, api, type ModelPreset, type OrgLimits, type OrgModel } from "@/lib/api";

const NO_LIMITS: OrgLimits = {
  person_tokens_per_minute: 0,
  person_tokens_per_day: 0,
  company_tokens_per_minute: 0,
  company_tokens_per_day: 0,
};

const LIMIT_GROUPS: { title: string; icon: "person" | "building"; rows: { key: keyof OrgLimits; icon: "clock" | "calendar"; label: string; note: string }[] }[] = [
  {
    title: "Each person",
    icon: "person",
    rows: [
      { key: "person_tokens_per_minute", icon: "clock", label: "Per minute", note: "Caps one person’s burst" },
      { key: "person_tokens_per_day", icon: "calendar", label: "Per day", note: "Caps one person’s day" },
    ],
  },
  {
    title: "Whole company",
    icon: "building",
    rows: [
      { key: "company_tokens_per_minute", icon: "clock", label: "Per minute", note: "Caps everyone at once" },
      { key: "company_tokens_per_day", icon: "calendar", label: "Per day", note: "Caps the company’s day" },
    ],
  },
];

/** Busy-minute questions by company size, at the high end of a question's
 *  tokens (40,000 in, 2,000 out: the answer cap plus the checks). Estimates
 *  from the prompt sizes, not measured; replace once usage logs give medians. */
const SIZING = [
  { people: "Up to 50", questions: "3", input: "120,000", output: "6,000" },
  { people: "50–250", questions: "10", input: "400,000", output: "20,000" },
  { people: "250–1,000", questions: "30", input: "1,200,000", output: "60,000" },
  { people: "1,000+", questions: "30 per 1,000 people", input: "1,200,000 per 1,000 people", output: "60,000 per 1,000 people" },
];

/** Handbook has not tested every provider's models, so the choice of model is
 *  the admin's. Said once here; shown in the briefing and above the chooser. */
function ModelWarning() {
  return (
    <p className="banner banner-warn">
      <strong>Handbook has not tested every model.</strong> Answers depend on the model you choose. A weaker model can
      misread your documents (for example, miss an exception), give incomplete answers, or guess instead of saying it
      doesn&rsquo;t know. Handbook still keeps access rules, sources and approvals in place, but cannot make a weak
      model read better. Prefer a recent, general-purpose model from a provider you trust with company data.
    </p>
  );
}

/** What the key is used for and how large it should be, so a company's own
 *  provider limit, not Handbook, is what decides whether answers keep flowing.
 *  Opens by itself only until the admin first closes it (remembered in this
 *  browser), and never once a key is connected: shown on every visit it nagged. */
const BRIEFING_CLOSED = "hb.keyBriefing.closed";

function KeyBriefing({ hasKey }: { hasKey: boolean }) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    let closedBefore = false;
    try {
      closedBefore = localStorage.getItem(BRIEFING_CLOSED) === "1";
    } catch {
      /* storage blocked: just start closed below if a key exists */
    }
    setOpen(!hasKey && !closedBefore);
  }, [hasKey]);
  return (
    <details
      className="cm-section cm-brief"
      open={open}
      onToggle={(e) => {
        const now = e.currentTarget.open;
        setOpen(now);
        if (!now && !hasKey) {
          try {
            localStorage.setItem(BRIEFING_CLOSED, "1");
          } catch {
            /* not remembered; it opens again next visit */
          }
        }
      }}
    >
      <summary>What your key is used for, and how big it should be</summary>
      <p className="ms-note">
        Handbook uses this key for <strong>everything</strong>: answering questions (chat, Slack, charts and Agent mode)
        and preparing your documents when they sync. Your documents never go through a model of ours.
      </p>
      <ModelWarning />
      <p className="ms-note">
        <strong>Document syncs use the most.</strong> The first time a document is indexed, the model writes a short note
        on what each part is about (so search finds it) and reads figures written in sentences (for charts): roughly
        10,000 to 15,000 tokens per document, about 13 million per 1,000 documents. Later syncs only redo changed
        documents. Your documents are searchable straight away; this work catches up in the background.
      </p>
      <p className="ms-note">
        <strong>Per-minute limits your provider account should allow</strong>, for questions at busy moments, with room
        left over for syncs:
      </p>
      <table className="cm-brief-table">
        <thead>
          <tr>
            <th scope="col">People using Handbook</th>
            <th scope="col">Questions in a busy minute</th>
            <th scope="col">Input tokens / min</th>
            <th scope="col">Output tokens / min</th>
          </tr>
        </thead>
        <tbody>
          {SIZING.map((row) => (
            <tr key={row.people}>
              <th scope="row">{row.people}</th>
              <td>{row.questions}</td>
              <td>{row.input}</td>
              <td>{row.output}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="ms-note cm-brief-tips">
        <li>
          A new provider account starts on its lowest tier, which is often below these figures. Check your tier&rsquo;s
          limits in the provider&rsquo;s console before connecting a large folder; tiers rise with spend.
        </li>
        <li>
          Your default model also prepares documents, so its price multiplies sync cost. A fast, low-cost model (a
          &ldquo;Haiku&rdquo; or &ldquo;mini&rdquo; class) is enough as the default; people can still pick a larger one per
          question.
        </li>
        <li>
          If the key reaches its provider limit, people see &ldquo;Please wait a moment and try again&rdquo;. Nothing is
          lost: unfinished sync work is picked up on the next sync.
        </li>
        <li>
          Usage limits below are optional and count answers. If you set one per person, allow at least 40,000 tokens a
          minute so one question fits.
        </li>
      </ul>
    </details>
  );
}

/** Every model on the key, searchable; each one on or off. "Turn on/off" acts on
 *  what the search shows, so "openai" + Turn on is one step. */
function ModelChooser({
  listed,
  offered,
  max,
  busy,
  onSave,
}: {
  listed: string[];
  offered: string[];
  /** The chat menu holds at most this many; the server refuses more. */
  max: number;
  busy: boolean;
  onSave: (next: string[], said: string) => void;
}) {
  const [query, setQuery] = useState("");
  // Open while nothing is on (there is nothing to show folded); closed, it is a count.
  const [editing, setEditing] = useState(offered.length === 0);
  const q = query.trim().toLowerCase();
  const on = new Set(offered);
  const rows = listed.filter((id) => id.toLowerCase().includes(q));
  const set = (ids: string[], value: boolean) => {
    const next = new Set(on);
    ids.forEach((id) => (value ? next.add(id) : next.delete(id)));
    return listed.filter((id) => next.has(id));
  };
  const scope = q ? `${rows.length} shown` : "all";
  const full = offered.length >= max;
  // "Turn on" only when everything it would add still fits.
  const fits = set(rows, true).length <= max;

  if (!editing) {
    return (
      <div className="ms-chooser">
        <div className="ms-inline">
          <p className="ms-big">
            <strong>{offered.length}</strong> of {max} in the chat menu · {listed.length} {listed.length === 1 ? "model" : "models"} on this key
          </p>
          <button type="button" className="button button-secondary button-sm" onClick={() => setEditing(true)} disabled={busy}>
            Choose models
          </button>
        </div>
        {offered.length > 0 && <ModelChips models={offered} />}
      </div>
    );
  }

  return (
    <div className="ms-chooser">
      <ModelWarning />
      <div className="ms-chooser-bar">
        <IconInput
          icon="search"
          type="search"
          placeholder={`Search ${listed.length} models`}
          aria-label="Search models"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
        />
        <button type="button" className="button button-secondary button-sm" disabled={busy || rows.every((id) => on.has(id)) || !fits}
          title={fits ? undefined : `At most ${max} fit. Search to narrow the list first.`}
          onClick={() => onSave(set(rows, true), `Turned on ${scope}.`)}>
          Turn on {scope}
        </button>
        <button type="button" className="button button-ghost button-sm" disabled={busy || !rows.some((id) => on.has(id))}
          onClick={() => onSave(set(rows, false), `Turned off ${scope}.`)}>
          Turn off {scope}
        </button>
      </div>
      <ul className="ms-chooser-list" aria-label="Models on the company key">
        {rows.map((id) => (
          <li key={id}>
            <label title={id}>
              <input
                type="checkbox"
                checked={on.has(id)}
                disabled={busy || (full && !on.has(id))}
                onChange={(e) =>
                  onSave(set([id], e.target.checked), e.target.checked ? `${id} is in the chat menu.` : `${id} is no longer in the chat menu.`)
                }
              />
              <span>{id}</span>
            </label>
          </li>
        ))}
        {rows.length === 0 && <li className="ms-empty">No model matches &ldquo;{query}&rdquo;.</li>}
      </ul>
      <div className="ms-inline">
        <p className="ms-note">
          <strong className={full ? "ms-full" : undefined}>{offered.length} of {max} on{full ? ", the menu is full" : ""}.</strong>{" "}
          Changes save as you go. Recent, general-purpose models answer best; small, old or
          specialised ones (coding, vision) often miss facts or can&rsquo;t chart.
        </p>
        {offered.length > 0 && (
          <button type="button" className="button button-sm" onClick={() => { setEditing(false); setQuery(""); }}>
            Done
          </button>
        )}
      </div>
    </div>
  );
}

export default function AdminModelPage() {
  const { me, loading } = useMe({ requireAdmin: true });

  const [presets, setPresets] = useState<ModelPreset[]>([]);
  const [saved, setSaved] = useState<OrgModel | null>(null);

  const [preset, setPreset] = useState("openai");
  const [apiKey, setApiKey] = useState("");
  // Set only when the provider publishes no model list: then the admin types IDs.
  const [typeIds, setTypeIds] = useState(false);
  const [typed, setTyped] = useState("");

  const [limits, setLimits] = useState<OrgLimits>(NO_LIMITS);
  const [savedLimits, setSavedLimits] = useState<OrgLimits>(NO_LIMITS);

  const [busy, setBusy] = useState(false);
  // The form to replace the key (or refresh its models) opens only when asked for.
  const [replacing, setReplacing] = useState(false);
  // Removing takes a second click: it deletes the key and moves everyone back.
  const [confirming, setConfirming] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const load = useCallback(async () => {
    try {
      const [{ presets: list }, { model: current }, { limits: now }] = await Promise.all([
        api.listModelPresets(),
        api.getOrgModel(),
        api.getOrgLimits(),
      ]);
      setPresets(list);
      setLimits(now);
      setSavedLimits(now);
      setSaved(current);
      if (current?.preset) setPreset(current.preset);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not load this page.");
    }
  }, []);

  useEffect(() => {
    if (me) void load();
  }, [me, load]);

  if (loading || !me) return <PageLoader />;

  const activePreset = presets.find((p) => p.id === preset);

  // A blank key reuses the saved one, so the models can change without pasting it again.
  const reusingKey = !apiKey.trim() && saved?.preset === preset;

  async function run(action: () => Promise<string | null>) {
    setBusy(true);
    setError(null);
    setNotice(null);
    try {
      const said = await action();
      clearMeCache(); // `/me.ai` changed: the "connect a model" card must follow
      if (said) setNotice(said);
    } catch (err) {
      // The provider's own words: 401 (wrong key) vs 404 (wrong model id).
      setError(err instanceof ApiError ? err.message : "Could not save that.");
    } finally {
      setBusy(false);
    }
  }

  const save = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const typedIds = typeIds ? typed.split(/[\s,]+/).filter(Boolean) : [];
      const res = await api.saveOrgModel(preset, apiKey.trim(), typedIds);
      if (!res.model) {
        setTypeIds(true);
        return res.type_ids ?? "This provider doesn’t list its models. Type the model IDs.";
      }
      const next = res.model;
      setSaved(next);
      setApiKey("");
      setTyped("");
      setTypeIds(false);
      setReplacing(false);
      const listed = next.listed?.length ?? next.models.length;
      return next.models.length
        ? `Saved. Everyone in your company can now pick from ${next.models.length} ${next.models.length === 1 ? "model" : "models"} in chat.`
        : `Saved. This key lists ${listed} models; turn on the ones your team should see below.`;
    });
  };

  const saveLimits = (e: React.FormEvent) => {
    e.preventDefault();
    void run(async () => {
      const { limits: next } = await api.saveOrgLimits(limits);
      setLimits(next);
      setSavedLimits(next);
      return "Limits saved. They apply from the next question.";
    });
  };

  const saveOffered = (next: string[], said: string) =>
    void run(async () => {
      const res = await api.setOfferedModels(next);
      setSaved(res.model);
      return said;
    });

  const remove = () =>
    void run(async () => {
      await api.deleteOrgModel();
      setSaved(null);
      setReplacing(false);
      return "Removed. Everyone is back to the built-in models.";
    });

  const limitsChanged = LIMIT_GROUPS.some((g) => g.rows.some(({ key }) => limits[key] !== savedLimits[key]));


  return (
    <AppShell me={me} variant="admin">
      <main className="page-wide studio-page stack mk-page">
        <PageHeader
          eyebrow="Company"
          title="Company model and limits"
          description="Connect your company’s AI key and choose which of its models your team can pick. Handbook’s built-in model stays available."
        />

        {error && (
          <div className="banner banner-warn" role="alert">
            {error}
          </div>
        )}
        {notice && (
          <div className="banner banner-ok" role="status">
            {notice}
          </div>
        )}

        <section className="mk-card cm-card">
          {saved && (
            <header className="cm-head">
              <div className="ms-identity">
                <ProviderLogo id={saved.preset ?? undefined} label={saved.preset_label ?? undefined} />
                <div>
                  <strong>
                    {saved.preset_label}
                    <span className="mk-pill is-ok">
                      <i aria-hidden /> Active
                    </span>
                  </strong>
                  <span>
                    Key ending {saved.key_tail}
                    {saved.checked_at && <> · checked {new Date(saved.checked_at).toLocaleDateString()}</>} · everyone at{" "}
                    {me.org_name} can pick its models
                  </span>
                </div>
              </div>
              {confirming ? (
                <div className="ms-actions" role="alert">
                  <span className="ms-warn">Delete the key and remove its models?</span>
                  <button className="button button-secondary button-sm" onClick={() => setConfirming(false)} disabled={busy}>
                    Keep
                  </button>
                  <button className="button button-danger button-sm" onClick={() => { setConfirming(false); remove(); }} disabled={busy}>
                    Remove
                  </button>
                </div>
              ) : (
                <div className="ms-actions">
                  {!replacing && (
                    <button className="button button-secondary button-sm" onClick={() => setReplacing(true)} disabled={busy}>
                      Replace key
                    </button>
                  )}
                  <button className="button button-ghost button-sm" onClick={() => setConfirming(true)} disabled={busy}>
                    Remove
                  </button>
                </div>
              )}
            </header>
          )}

          {!saved && (
            <header className="cm-intro">
              <h2>Connect your company&rsquo;s key</h2>
              <p>Optional. Without a key, everyone uses Handbook&rsquo;s model. We check the key with the provider first.</p>
            </header>
          )}

          <KeyBriefing hasKey={!!saved} />

          {(!saved || replacing || typeIds) && (
            <form onSubmit={save} className="ms-form cm-section">
              {saved && <h3 className="cm-sub">Replace the key or refresh its models</h3>}
              <label className="ms-field-label">Provider</label>
              <ProviderGrid presets={presets} value={preset} onChange={(p) => { setPreset(p); setTypeIds(false); }} disabled={busy} />
              <label className="ms-field-label" htmlFor="apiKey">API key</label>
              <IconInput
                icon="lock"
                id="apiKey"
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={saved?.preset === preset ? `Leave blank to keep the key ending ${saved.key_tail}` : `Your company’s ${activePreset?.label ?? "provider"} API key`}
                disabled={busy}
                autoComplete="off"
              />
              <p className="ms-note">Encrypted before it&rsquo;s stored; only its last four characters are shown afterwards.</p>
              {typeIds && (
                <>
                  <label className="ms-field-label">Model IDs</label>
                  <TypedModelIds preset={activePreset} value={typed} onChange={setTyped} disabled={busy} />
                </>
              )}
              <div className="ms-actions">
                {saved && (
                  <button className="button button-secondary button-sm" type="button" onClick={() => { setReplacing(false); setTypeIds(false); }} disabled={busy}>
                    Cancel
                  </button>
                )}
                <button className="button button-sm" type="submit" disabled={busy || (!apiKey.trim() && !reusingKey) || (typeIds && !typed.trim())}>
                  {busy ? "Reading the key’s models…" : saved && reusingKey ? "Refresh models" : "Connect"}
                </button>
              </div>
            </form>
          )}

          {saved && (
            <div className="cm-section" id="models">
              <ModelChooser listed={saved.listed ?? saved.models} offered={saved.models} max={saved.max_offered ?? 20} busy={busy} onSave={saveOffered} />
            </div>
          )}
        </section>

        {saved && (
          <section className="mk-card cm-card">
            <header className="cm-intro">
              <h2>Usage limits</h2>
              <p>
                Tokens on the company key. A typical question uses 10,000 to 40,000. Leave 0 for no limit; each person sees
                what&rsquo;s left as a ring in the chat&rsquo;s model button.
              </p>
            </header>
            <form onSubmit={saveLimits} className="ms-form">
              <div className="ms-limits">
                <span />
                <span className="ms-col">Per minute</span>
                <span className="ms-col">Per day</span>
                {LIMIT_GROUPS.map((group) => [
                  <span key={group.title} className="ms-limit-who">
                    <Icon name={group.icon} size={15} /> {group.title}
                  </span>,
                  ...group.rows.map((row) => (
                    <label key={row.key} className="ms-limit">
                      <span className="sr-only">{group.title}, {row.label.toLowerCase()}</span>
                      <input
                        className="input"
                        type="text"
                        inputMode="numeric"
                        value={limits[row.key] ? limits[row.key].toLocaleString() : "0"}
                        disabled={busy}
                        onChange={(e) => setLimits({ ...limits, [row.key]: Number(e.target.value.replace(/\D/g, "")) || 0 })}
                      />
                      <small>{limits[row.key] ? "tokens" : "no limit"}</small>
                    </label>
                  )),
                ])}
              </div>
              <div className="ms-actions">
                <button className="button button-sm" type="submit" disabled={busy || !limitsChanged}>
                  {busy ? "Saving…" : "Save limits"}
                </button>
              </div>
            </form>
          </section>
        )}

        <p className="cm-foot">
          <Icon name="check" size={15} /> Chat answers on the company&rsquo;s models use this key, billed by{" "}
          {activePreset?.label ?? "your provider"}. So do the checks around each answer and the preparation of your documents
          when they sync. Members can switch to Handbook&rsquo;s model if the key stops working.
        </p>
      </main>
    </AppShell>
  );
}

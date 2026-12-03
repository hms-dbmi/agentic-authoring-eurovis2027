import { useEffect, useRef, useState } from 'react';
import { useFlatSequence, useStoreSelector } from '../store/store';
import { useStorageEngine } from '../storage/storageEngineHooks';
import { useStudyConfig } from '../store/hooks/useStudyConfig';
import './ReviewerSurvey.css';

const dimensions = [{"key": "query_compliance", "icon": "target", "label": "Does not do what was asked", "info": "A requested view, track, or data field is missing, or something different was produced.", "output_visible": true}, {"key": "data_compliance", "icon": "database", "label": "Wrong or mishandled data", "info": "The wrong dataset, sample, or field is shown, or values look wrong.", "output_visible": true}, {"key": "mark_encoding_appropriateness", "icon": "chart-bar", "label": "Wrong mark or encoding", "info": "The chart type or the mapping from data to position/colour/size is inappropriate.", "output_visible": true}, {"key": "layout_and_composition", "icon": "layout-grid", "label": "Poor layout or composition", "info": "Tracks or views are arranged so that the visualization is hard to read or compare.", "output_visible": true}, {"key": "axes_and_legends", "icon": "tag", "label": "Missing or wrong axes, legends, or labels", "info": "A needed axis, legend, or label is absent, unreadable, or incorrect.", "output_visible": true}, {"key": "styling_and_visual_clarity", "icon": "palette", "label": "Styling harms readability", "info": "Colours, sizes, or spacing make the visualization unclear or misleading.", "output_visible": true}, {"key": "proactive_enhancements", "icon": "square-plus", "label": "Unhelpful additions", "info": "Things were added that were not asked for and that clutter or distract.", "output_visible": true}, {"key": "interaction", "icon": "pointer", "label": "Interaction broken or missing", "info": "Panning, zooming, brushing, or tooltips do not work, or are needed and absent.", "output_visible": false}];
const options = [
  ['5', 'Use as-is', 'Useful without changes.'],
  ['4', 'Minor tweaks', 'Useful with small changes.'],
  ['3', 'Partly useful', 'Some useful elements, but important limitations.'],
  ['2', 'Major rework', 'Substantial changes needed.'],
  ['1', 'Unusable', 'Does not meet the request, or the visualization itself fails.'],
  ['cannot_judge', 'Cannot evaluate', 'A technical problem with this page prevents evaluation.'],
];
export function ReviewerSurvey() {
  const sequence = useFlatSequence().filter((s) => s.startsWith('item_'));
  const initial = useStoreSelector((s) => s.answers);
  const config = useStudyConfig();
  const { storageEngine } = useStorageEngine();
  const [answers, setAnswers] = useState(initial);
  const [current, setCurrent] = useState(() => Math.max(0, sequence.findIndex((name, n) => !initial[`${name}_${n}`]?.answer?.rating)));
  const [status, setStatus] = useState('All changes saved');
  const [busy, setBusy] = useState(false);
  const [finished, setFinished] = useState(false);
  const [height, setHeight] = useState(650);
  const [frameLoading, setFrameLoading] = useState(true);
  const latest = useRef(answers);
  const revision = useRef(0);
  const saved = useRef(0);
  const chain = useRef<Promise<void>>(Promise.resolve());
  const frame = useRef<HTMLIFrameElement>(null);
  const focusHeading = useRef<HTMLHeadingElement>(null);
  const name = sequence[current];
  const identifier = `${name}_${current}`;
  const component = config.components[name];
  const parameters = component && "parameters" in component ? component.parameters : {};
  const value = answers[identifier]?.answer || {};
  const rating = String(value.rating || '');
  const comment = String(value.comment || '');
  const dimensionValues = (value.failure_dimensions || {}) as Record<string, string>;
  function toggleDimension(key: string, choice: string) { change('failure_dimensions', { ...dimensionValues, [key]: dimensionValues[key] === choice ? '' : choice }); }
  const completed = sequence.filter((s, n) => Boolean(answers[`${s}_${n}`]?.answer?.rating)).length;

  async function persist() {
    const targetRevision = revision.current;
    const snapshot = structuredClone(latest.current);
    const run = chain.current.catch(() => {}).then(async () => {
      if (!storageEngine) throw new Error('Storage is not ready');
      setStatus('Saving…');
      await storageEngine.saveAnswers(snapshot);
      await storageEngine.flushPendingParticipantData();
      const count = sequence.filter((s, n) => Boolean(snapshot[`${s}_${n}`]?.answer?.rating));
      await storageEngine.updateProgressData({ total: sequence.length, answered: count, isDynamic: false });
      saved.current = targetRevision;
      setStatus(revision.current === targetRevision ? 'All changes saved' : 'Unsaved changes');
    });
    chain.current = run;
    try { await run; return true; } catch { setStatus('Could not save. Your changes are still here. Check your connection and retry.'); return false; }
  }
  useEffect(() => {
    if (revision.current === saved.current) return undefined;
    const timer = window.setTimeout(() => { void persist(); }, 700);
    return () => window.clearTimeout(timer);
  }, [answers]); // Latest snapshot is saved, including responses on revisited items.
  useEffect(() => {
    const preventLoss = (event: BeforeUnloadEvent) => { if (revision.current !== saved.current) { event.preventDefault(); event.returnValue = ''; } };
    window.addEventListener('beforeunload', preventLoss);
    return () => window.removeEventListener('beforeunload', preventLoss);
  }, []);
  useEffect(() => {
    const receive = (e: MessageEvent) => {
      if (e.origin !== window.location.origin || e.source !== frame.current?.contentWindow) return;
      if (e.data?.type === 'reviewer-render') change('render_status', String(e.data.status || 'unknown'));
      if (e.data?.type === 'reviewer-height' && Number.isFinite(e.data.height)) setHeight(Math.max(450, Math.min(5000, e.data.height + 8)));
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [identifier]);
  function change(key: string, val: string | Record<string, string>) {
    const previous = latest.current[identifier];
    const nextValue = { ...previous?.answer, [key]: val };
    const next = { ...latest.current, [identifier]: { ...previous, identifier, componentName: name, trialOrder: String(current), answer: nextValue, startTime: previous?.startTime > 0 ? previous.startTime : Date.now(), endTime: nextValue.rating ? Date.now() : -1, incorrectAnswers: previous?.incorrectAnswers || {}, windowEvents: previous?.windowEvents || [], timedOut: false, helpButtonClickedCount: 0, parameters: parameters || {}, correctAnswer: previous?.correctAnswer || [], optionOrders: previous?.optionOrders || {}, questionOrders: previous?.questionOrders || {} } };
    latest.current = next;
    revision.current += 1;
    setStatus('Unsaved changes');
    setAnswers(next);
  }
  async function go(index: number) {
    if (index < 0 || index >= sequence.length || busy || index === current) return;
    setBusy(true);
    const ok = await persist();
    if (ok) { setCurrent(index); setHeight(650); setFrameLoading(true); setFinished(false); window.scrollTo({ top: 0, behavior: 'instant' }); window.setTimeout(() => focusHeading.current?.focus(), 0); }
    setBusy(false);
  }
  async function finish() {
    if (completed !== sequence.length || busy) return;
    setBusy(true);
    if (await persist()) {
      const result = await storageEngine!.finalizeParticipant().catch(() => ({ status: 'error' }));
      if (result.status === 'complete') { setFinished(true); setStatus('Review submitted. You can still revisit and edit your responses.'); window.scrollTo({ top: 0 }); } else setStatus('Could not submit. Please retry. Your responses are saved.');
    }
    setBusy(false);
  }
  if (!name || !component) return <main>We could not load your assigned visualizations. Please reopen your invitation link.</main>;
  return <main className="reviewer" data-testid="reviewer-survey">
    <header className="reviewer-header"><div><span className="reviewer-eyebrow">HIDIVE Lab</span><h1>Genomics Visualization Feedback</h1></div><span className="reviewer-count">{completed} of {sequence.length} completed</span></header>
    {finished && <section className="reviewer-thanks" role="status"><h2>Thank you for your feedback</h2><p>All 30 responses have been saved. You may close this page, or select an item below to review your responses.</p></section>}
    <details className="reviewer-intro" open={current === 0 && completed === 0}><summary>How to review</summary><p>Review 30 AI-generated genomics visualizations. Read the researcher’s request, explore the visualization, and rate how useful it would be. Specific feedback is especially helpful.</p><p>Requests vary in how much detail they provide. When details are unspecified, consider whether the visualization makes reasonable choices. You can move freely between items and change your responses. Your changes save automatically.</p></details>
    <nav className="reviewer-nav" aria-label="Your 30 visualizations">{sequence.map((s, n) => {
      const done = Boolean(answers[`${s}_${n}`]?.answer?.rating);
      return <button key={s} type="button" data-testid={`review-item-${n + 1}`} className={`${done ? 'done' : ''} ${n === current ? 'current' : ''}`} aria-current={n === current ? 'step' : undefined} aria-label={`Visualization ${n + 1}, ${done ? 'complete' : 'incomplete'}`} disabled={busy} onClick={() => void go(n)}>{n + 1}{done && <span aria-hidden="true"> ✓</span>}</button>;
    })}</nav><p className="reviewer-legend">✓ Rated · Outlined item: currently viewing · Select any item to revisit it</p>
    <section className="reviewer-request"><h2 ref={focusHeading} tabIndex={-1}>Visualization {current + 1} of {sequence.length}</h2><h3>The researcher’s request</h3><p>{String(component.instruction || '')}</p></section>
    <div className="reviewer-columns"><section className="reviewer-visual" aria-label="Interactive visualization"><div className="reviewer-visual-label"><h3>Explore the visualization</h3><a href={`/prelim10/assets/stimulus.html?itemId=${encodeURIComponent(String(parameters?.itemId))}`} target="_blank" rel="noopener noreferrer">Open larger view ↗</a></div>{frameLoading && <p role="status">Loading visualization…</p>}<iframe ref={frame} key={name} title="Interactive genomics visualization" src={`/prelim10/assets/stimulus.html?itemId=${encodeURIComponent(String(parameters?.itemId))}`} style={{ height }} onLoad={() => setFrameLoading(false)} /></section>
    <aside className="reviewer-rating"><fieldset disabled={busy}><legend>How useful is this visualization for the request?</legend>{options.map(([v, label, explanation]) => <label key={v} className={`reviewer-option ${rating === v ? 'selected' : ''}`}><input type="radio" name="rating" value={v} checked={rating === v} onChange={() => change('rating', v)} /><span><strong>{v === 'cannot_judge' ? '' : `${v} · `}{label}</strong><small>{explanation}</small></span></label>)}</fieldset><fieldset className="reviewer-dimensions" disabled={busy}><legend>Which aspects need improvement?</legend><p>For every visualization, mark any issues you notice. Leave a row blank if it is fine; choose “Cannot assess” when you cannot judge it.</p><table><thead><tr><th>Aspect</th><th>Wrong</th><th>Cannot assess</th></tr></thead><tbody>{dimensions.map((d) => <tr key={d.key}><th scope="row"><span>{d.label}</span><details><summary>Details</summary><p>{d.info}</p></details></th>{['wrong', 'cannot_assess'].map((choice) => <td key={choice}><input type="checkbox" data-testid={`dimension-${d.key}-${choice}`} aria-label={`${choice === 'wrong' ? 'Wrong' : 'Cannot assess'}: ${d.label}`} checked={dimensionValues[d.key] === choice} onChange={() => toggleDimension(d.key, choice)} /></td>)}</tr>)}</tbody></table></fieldset><label className="reviewer-comment">What works well, and what would you change?<span>Optional — a specific strength or limitation is helpful.</span><textarea rows={4} value={comment} disabled={busy} onChange={(e) => change('comment', e.target.value)} /></label></aside></div>
    <footer className="reviewer-footer"><div className="reviewer-save" role="status" aria-live="polite">{status}{status.startsWith('Could not') && <button type="button" onClick={() => void persist()}>Retry saving</button>}</div><div className="reviewer-actions"><button type="button" disabled={busy || current === 0} onClick={() => void go(current - 1)}>Previous</button>{current < sequence.length - 1 && <button type="button" className="primary" disabled={busy} onClick={() => void go(current + 1)}>Save &amp; next</button>}<button type="button" className={current === sequence.length - 1 ? 'primary' : ''} disabled={busy || completed !== sequence.length} onClick={() => void finish()}>Finish review</button></div></footer>
  </main>;
}

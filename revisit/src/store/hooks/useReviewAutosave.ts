import { markReviewEdit, reviewEditVersion, clearReviewEdit } from '../../utils/reviewEdits';
import { reviewComplete } from '../../utils/reviewComplete';
import { useEffect, useRef, useState } from 'react';
import { useCurrentIdentifier, useStudyId } from '../../routes/utils';
import { useStoreSelector, useStoreDispatch, useStoreActions } from '../store';
import { useStorageEngine } from '../../storage/storageEngineHooks';
import { getAnswersFromAllLocations } from '../../utils/getAnswersFromAllLocations';
import { useIsAnalysis } from './useIsAnalysis';

let saving: Promise<void> = Promise.resolve();
export function queueReviewSave(operation: () => Promise<void>) {
  const next = saving.catch(() => {}).then(operation);
  saving = next;
  return next;
}
export function useReviewAutosave() {
  const enabled = ['prelim20', 'prelim-assigned'].includes(useStudyId());
  const isAnalysis = useIsAnalysis();
  const identifier = useCurrentIdentifier();
  const answers = useStoreSelector(s => s.answers);
  const validation = useStoreSelector(s => s.trialValidation[identifier]);
  const stored = answers[identifier];
  const { storageEngine } = useStorageEngine();
  const dispatch = useStoreDispatch();
  const { saveTrialAnswer } = useStoreActions();
  const [status, setStatus] = useState('');
  const [retry, setRetry] = useState(0);
  const [editTick, setEditTick] = useState(0);
  useEffect(() => {
    if (!enabled || isAnalysis) return undefined;
    const edited = (event: Event) => {
      if (!event.isTrusted || !(event.target instanceof Element) || !event.target.closest('.sidebar')) return;
      markReviewEdit(identifier);
      setStatus('Saving…');
      setEditTick(value => value + 1);
    };
    document.addEventListener('input', edited, true);
    document.addEventListener('change', edited, true);
    return () => { document.removeEventListener('input', edited, true); document.removeEventListener('change', edited, true); };
  }, [enabled, isAnalysis, identifier]);
  const draft = { ...stored?.answer, ...getAnswersFromAllLocations(validation) };
  const signature = JSON.stringify(draft);
  const snapshot = { identifier, answers, stored, draft, signature };
  const latest = useRef(snapshot); latest.current = snapshot;
  const saved = useRef('');
  const previous = useRef({ identifier: '', choices: '' });
  const choices = JSON.stringify({ rating: draft.rating, failure_dimensions: draft.failure_dimensions, nothingToSay: draft['comment-dontKnow'] });
  useEffect(() => {
    if (!enabled || isAnalysis) return undefined;
    if (!reviewEditVersion(identifier)) { setStatus(saved.current === identifier ? 'Saved' : ''); return undefined; }
    if (!stored || !validation || !storageEngine) { setStatus('Could not save'); return undefined; }
    const immediate = previous.current.identifier === identifier && previous.current.choices !== choices;
    previous.current = { identifier, choices };
    setStatus('Saving…');
    const timer = window.setTimeout(() => {
      const current = latest.current;
      if (current.identifier !== identifier) return;
      const editVersion = reviewEditVersion(identifier);
      if (!editVersion) return;
      const record = { ...current.stored, identifier, answer: current.draft, endTime: reviewComplete(current.draft) ? Date.now() : -1 };
      void queueReviewSave(async () => {
        if (!reviewEditVersion(identifier)) return;
        await storageEngine.saveReviewAnswer(identifier, record);
        clearReviewEdit(identifier, editVersion);
        if (latest.current.identifier === identifier && !reviewEditVersion(identifier)) {
          saved.current = identifier;
          if (latest.current.signature === current.signature) dispatch(saveTrialAnswer(record));
          setStatus('Saved');
        }
      }).catch(() => { if (latest.current.identifier === identifier) setStatus('Could not save'); });
    }, immediate ? 0 : 700);
    return () => window.clearTimeout(timer);
  }, [enabled, isAnalysis, identifier, signature, choices, retry, editTick, storageEngine]);
  useEffect(() => {
    if (!enabled || !status || status === 'Saved') return undefined;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ''; };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [enabled, status]);
  return { status, retry: () => setRetry(value => value + 1) };
}

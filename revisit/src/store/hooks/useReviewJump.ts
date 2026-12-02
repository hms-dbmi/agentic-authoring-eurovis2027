import { reviewEditVersion, clearReviewEdit } from '../../utils/reviewEdits';
import { reviewComplete } from '../../utils/reviewComplete';
import { queueReviewSave } from './useReviewAutosave';
import { useState } from 'react';
import { useNavigate } from 'react-router';
import { useCurrentIdentifier, useStudyId } from '../../routes/utils';
import { useStoreSelector, useStoreActions, useStoreDispatch } from '../store';
import { useStorageEngine } from '../../storage/storageEngineHooks';
import { useStoredAnswer } from './useStoredAnswer';
import { getAnswersFromAllLocations } from '../../utils/getAnswersFromAllLocations';
import { encryptIndex } from '../../utils/encryptDecryptIndex';
export function useReviewJump() {
  const [busy, setBusy] = useState(false);
  const identifier = useCurrentIdentifier();
  const studyId = useStudyId();
  const validation = useStoreSelector(s => s.trialValidation[identifier]);
  const stored = useStoredAnswer();
  const { storageEngine } = useStorageEngine();
  const actions = useStoreActions();
  const dispatch = useStoreDispatch();
  const navigate = useNavigate();
  async function jump(index: number) {
    if (busy || !['prelim20', 'prelim-assigned'].includes(studyId)) return;
    setBusy(true);
    try {
      const answer = { ...stored.answer, ...getAnswersFromAllLocations(validation) };
      const record = { ...stored, identifier, answer, endTime: reviewComplete(answer) ? Date.now() : -1 };
      if (!storageEngine) throw Error('Storage unavailable');
      await queueReviewSave(async () => {
        const editVersion = reviewEditVersion(identifier);
        if (editVersion) {
          await storageEngine.saveReviewAnswer(identifier, record);
          clearReviewEdit(identifier, editVersion);
        }
        await storageEngine.flushPendingParticipantData();
      });
      dispatch(actions.saveTrialAnswer(record));
      dispatch(actions.setReactiveAnswers({}));
      dispatch(actions.setMatrixAnswersCheckbox(null));
      dispatch(actions.setMatrixAnswersRadio(null));
      dispatch(actions.setRankingAnswers(null));
      dispatch(actions.setClickedPrevious(true));
      navigate(`/${studyId}/${encryptIndex(index)}${window.location.search}`);
      document.querySelectorAll('.sidebar, .main').forEach(el => { el.scrollTop = 0; });
    } catch {
      dispatch(actions.setAlertModal({ show: true, title: 'Could not save', message: 'Your response could not be saved. Please check your connection and try again.' }));
    } finally { setBusy(false); }
  }
  return { jump, busy };
}

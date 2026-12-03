import { useCurrentStep, useStudyId } from '../routes/utils';
import { useReviewJump } from '../store/hooks/useReviewJump';
import { Button } from '@mantine/core';
import {
  useCallback,
} from 'react';
import { usePreviousStep } from '../store/hooks/usePreviousStep';
import { useStoreActions, useStoreDispatch } from '../store/store';

type Props = {
  label?: string;
  px?: number;
};

export function PreviousButton({
  label = 'Previous',
  px,
}: Props) {
  const review = useReviewJump();
  const studyId = useStudyId();
  const currentStep = useCurrentStep();
  const { isPreviousDisabled, goToPreviousStep } = usePreviousStep();
  const storeDispatch = useStoreDispatch();
  const { setClickedPrevious } = useStoreActions();

  const handleClick = useCallback(() => {
    if (['prelim20', 'prelim-assigned'].includes(studyId) && typeof currentStep === 'number') { void review.jump(currentStep - 1); return; }
    storeDispatch(setClickedPrevious(true));
    goToPreviousStep();
  }, [goToPreviousStep, setClickedPrevious, storeDispatch, studyId, currentStep, review]);

  return (
    <Button
      type="button"
      disabled={isPreviousDisabled || review.busy}
      onClick={handleClick}
      px={px}
    >
      {label}
    </Button>
  );
}

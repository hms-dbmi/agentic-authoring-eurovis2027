import {
  useCallback, useContext, useEffect, useMemo, useRef, useState,
} from 'react';
import { useDispatch } from 'react-redux';
import { useCurrentComponent, useCurrentIdentifier, useStudyId } from '../routes/utils';
import { useStoreDispatch, useStoreActions, useStoreSelector } from '../store/store';
import { ParticipantData, WebsiteComponent } from '../parser/types';
import { PREFIX as BASE_PREFIX } from '../utils/Prefix';
import { useIsAnalysis } from '../store/hooks/useIsAnalysis';
import { ReplayContext } from '../store/hooks/useReplay';

const PREFIX = '@REVISIT_COMMS';

export function IframeController({ currentConfig, provState, answers }: { currentConfig: WebsiteComponent; provState?: unknown, answers: ParticipantData['answers'] }) {
  const {
    setReactiveAnswers, updateProvenance, updateResponseBlockValidation,
  } = useStoreActions();
  const storeDispatch = useStoreDispatch();
  const dispatch = useDispatch();
  const identifier = useCurrentIdentifier();
  const reviewLayout = ['prelim20', 'prelim-assigned'].includes(useStudyId());
  const [contentSize, setContentSize] = useState({ width: 0, height: 650 });
  const [overflow, setOverflow] = useState({ below: false, right: false });
  const isAnalysis = useIsAnalysis();
  const replay = useContext(ReplayContext);
  const initialReplayTime = useRef(replay?.seekTime ?? 0);
  const [hasReplayStarted, setHasReplayStarted] = useState(false);
  const stimulusValidation = useStoreSelector((state) => state.trialValidation[identifier]?.stimulus);

  useEffect(() => {
    if (replay && (replay.isPlaying || replay.seekTime !== initialReplayTime.current)) {
      setHasReplayStarted(true);
    }
  }, [replay]);

  const shouldSendProvenance = !isAnalysis || !replay || hasReplayStarted;

  const ref = useRef<HTMLIFrameElement>(null);
  const stimulusValidationRef = useRef(stimulusValidation);

  useEffect(() => {
    stimulusValidationRef.current = stimulusValidation;
  }, [stimulusValidation]);

  const iframeId = useMemo(
    () => (crypto.randomUUID ? crypto.randomUUID() : `testID-${Date.now()}`),
    [],
  );

  // navigation
  const currentComponent = useCurrentComponent();

  const sendMessage = useCallback(
    (tag: string, message: unknown) => {
      ref.current?.contentWindow?.postMessage(
        {
          error: false,
          type: `${PREFIX}/${tag}`,
          iframeId,
          message,
        },
        '*',
      );
    },
    [ref, iframeId],
  );

  useEffect(() => {
    if (provState && shouldSendProvenance) {
      sendMessage('PROVENANCE', provState);
    }
  }, [provState, sendMessage, shouldSendProvenance]);

  useEffect(() => {
    if (answers) {
      sendMessage('ANSWERS', answers);
    }
  }, [answers, sendMessage]);

  useEffect(() => {
    const handler = (e: MessageEvent) => {
      const { data } = e;
      if (typeof data === 'object' && iframeId === data.iframeId) {
        switch (data.type) {
          case `${PREFIX}/WINDOW_READY`:
            if (currentConfig.parameters) {
              sendMessage('STUDY_DATA', currentConfig.parameters);
            }
            if (provState && shouldSendProvenance) {
              sendMessage('PROVENANCE', provState);
            }
            if (answers) {
              sendMessage('ANSWERS', answers);
            }
            break;
          case `${PREFIX}/READY`:
            break;
          case `${PREFIX}/ANSWERS`:
            if (isAnalysis) return;
            stimulusValidationRef.current = {
              valid: true,
              values: data.message,
            };
            storeDispatch(setReactiveAnswers(data.message));
            storeDispatch(updateResponseBlockValidation({
              location: 'stimulus',
              identifier,
              status: true,
              values: data.message,
            }));
            break;
          case `${PREFIX}/PROVENANCE`: {
            if (isAnalysis) return;
            storeDispatch(updateProvenance({
              location: 'stimulus',
              identifier,
              provenanceGraph: data.message,
            }));
            break;
          }
          default:
            break;
        }
      }
    };

    window.addEventListener('message', handler);

    return () => window.removeEventListener('message', handler);
  }, [storeDispatch, dispatch, iframeId, currentConfig, sendMessage, setReactiveAnswers, updateProvenance, updateResponseBlockValidation, identifier, isAnalysis, provState, answers, shouldSendProvenance]);

  useEffect(() => {
    if (!reviewLayout) return undefined;
    setContentSize({ width: 0, height: 650 });
    const receive = (event: MessageEvent) => {
      if (event.origin !== window.location.origin || event.source !== ref.current?.contentWindow || event.data?.type !== 'reviewer-size') return;
      const { width, height } = event.data;
      if (Number.isFinite(width) && Number.isFinite(height) && width > 0 && height > 0) setContentSize({ width: Math.min(30000, Math.ceil(width)), height: Math.min(100000, Math.ceil(height)) });
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [reviewLayout, currentComponent]);
  useEffect(() => {
    if (!reviewLayout) return undefined;
    const panel = ref.current?.closest('.main');
    if (!panel) return undefined;
    const update = () => setOverflow({ below: panel.scrollHeight - panel.clientHeight - panel.scrollTop > 8, right: panel.scrollWidth - panel.clientWidth - panel.scrollLeft > 8 });
    const observer = new ResizeObserver(update); observer.observe(panel);
    panel.addEventListener('scroll', update, { passive: true });
    update();
    return () => { observer.disconnect(); panel.removeEventListener('scroll', update); };
  }, [reviewLayout, contentSize]);
  function scrollPanel(direction: 'below' | 'right') {
    const panel = ref.current?.closest('.main');
    panel?.scrollBy({ top: direction === 'below' ? panel.clientHeight * 0.8 : 0, left: direction === 'right' ? panel.clientWidth * 0.8 : 0, behavior: 'smooth' });
  }

  return (
    <>
    {reviewLayout && <div style={{ position: 'sticky', top: 0, left: 0, background: '#fff', zIndex: 3, padding: '8px 0', borderBottom: '1px solid #e3e3e9', marginBottom: 8 }}><a href={`${BASE_PREFIX}${currentConfig.path}?itemId=${encodeURIComponent(String(currentConfig.parameters?.itemId))}`} target="_blank" rel="noopener noreferrer">Open full view ↗</a></div>}
    <iframe
      ref={ref}
      title="Interactive genomics visualization"
      scrolling={reviewLayout ? "no" : undefined}
      inert={(isAnalysis ? '' : undefined) as never}
      aria-disabled={isAnalysis}
      style={{
        width: reviewLayout && contentSize.width ? contentSize.width : '100%',
        minWidth: '100%',
        height: reviewLayout ? contentSize.height : undefined,
        flexGrow: reviewLayout ? 0 : 1,
        flexShrink: 0,
        border: 0,
        pointerEvents: isAnalysis ? 'none' : undefined,
      }}
      src={
        currentConfig.path.startsWith('http')
          ? currentConfig.path
          : `${BASE_PREFIX}${currentConfig.path}?trialid=${currentComponent}&id=${iframeId}`
      }
    />
    {reviewLayout && (overflow.below || overflow.right) && <div style={{ position: 'fixed', bottom: 18, right: 24, display: 'flex', gap: 8, zIndex: 150 }}>
      {overflow.below && <button type="button" onClick={() => scrollPanel('below')} style={{ background: '#fff', color: '#334155', border: '1px solid #94a3b8', borderRadius: 6, padding: '7px 12px', boxShadow: '0 2px 8px #0002', cursor: 'pointer' }}>More below ↓</button>}
      {overflow.right && <button type="button" onClick={() => scrollPanel('right')} style={{ background: '#fff', color: '#334155', border: '1px solid #94a3b8', borderRadius: 6, padding: '7px 12px', boxShadow: '0 2px 8px #0002', cursor: 'pointer' }}>More to the right →</button>}
    </div>}
    </>
  );
}

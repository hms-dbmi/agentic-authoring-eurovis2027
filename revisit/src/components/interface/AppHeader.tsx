import { reviewComplete } from '../../utils/reviewComplete';
import { useReviewAutosave } from '../../store/hooks/useReviewAutosave';
import { useReviewJump } from '../../store/hooks/useReviewJump';
import {
  ActionIcon,
  AppShell,
  Badge,
  Button,
  Flex,
  Grid,
  Group,
  Image,
  Menu,
  Progress,
  Space,
  Title,
  Tooltip,
  Text,
} from '@mantine/core';
import {
  IconChartHistogram,
  IconDotsVertical,
  IconMail,
  IconMicrophone,
  IconMicrophoneOff,
  IconSchema,
  IconUserPlus,
} from '@tabler/icons-react';
import {
  useEffect, useMemo, useRef, useState,
} from 'react';
import { useHref, useParams } from 'react-router';
import { useCurrentComponent, useCurrentStep, useStudyId } from '../../routes/utils';
import {
  useStoreDispatch, useStoreSelector, useStoreActions, useFlatSequence,
} from '../../store/store';
import { useStorageEngine } from '../../storage/storageEngineHooks';
import { calculateProgressData } from '../../storage/engines/utils/storageEngineHelpers';
import { PREFIX } from '../../utils/Prefix';
import { getNewParticipant } from '../../utils/nextParticipant';
import { RecordingAudioWaveform } from './RecordingAudioWaveform';
import { studyComponentToIndividualComponent } from '../../utils/handleComponentInheritance';
import { useRecordingContext } from '../../store/hooks/useRecording';
import { hideNotification, showNotification } from '../../utils/notifications';
import { getMutedInstruction } from '../../utils/recordingWarnings';
import classes from './AppHeader.module.css';
import { useDeviceRules } from '../../utils/useDeviceRules';
import {
  DEFAULT_FIREBASE_WARNING_MESSAGE,
  DEFAULT_SUPABASE_WARNING_MESSAGE,
  shouldWarnForDefaultFirebaseConfig,
  shouldWarnForDefaultSupabaseConfig,
} from '../../utils/defaultStorageConfig';
import { useIsAnalysis } from '../../store/hooks/useIsAnalysis';

export function AppHeader({ developmentModeEnabled, dataCollectionEnabled }: { developmentModeEnabled: boolean; dataCollectionEnabled: boolean }) {
  const reviewNavigation = useReviewJump();
  const autosave = useReviewAutosave();
  const studyConfig = useStoreSelector((state) => state.config);
  const isAnalysis = useIsAnalysis();

  const answers = useStoreSelector((state) => state.answers);
  const storageEngineFailedToConnect = useStoreSelector((state) => state.storageEngineFailedToConnect);
  const flatSequence = useFlatSequence();
  const storeDispatch = useStoreDispatch();
  const { toggleShowHelpText, toggleStudyBrowser, incrementHelpCounter } = useStoreActions();
  const { storageEngine } = useStorageEngine();

  const currentComponent = useCurrentComponent();
  const componentConfig = useMemo(() => studyComponentToIndividualComponent(studyConfig.components[currentComponent] || {}, studyConfig), [currentComponent, studyConfig]);

  const currentStep = useCurrentStep();

  const progressPercent = useMemo(() => {
    const answered = Object.values(answers).filter((answer) => answer.endTime > -1).length;
    const total = flatSequence.map((step, idx) => {
      // If the step is a component, it adds 1 to the total
      if (studyConfig.components[step]) {
        return 1;
      }
      // If we're in a dynamic block, guess a maximum of 30 steps
      if (typeof currentStep === 'number' && currentStep <= idx && step !== 'end') {
        return 55;
      }
      // Otherwise, count the number of answers for this dynamic block
      return Object.entries(answers).filter(([key, _]) => key.includes(`${step}_`)).length;
    }).reduce((a, b) => a + b, 0);

    return (answered / total) * 100;
  }, [answers, currentStep, flatSequence, studyConfig.components]);

  const ratingSteps = flatSequence.filter((step) => step.startsWith('item_'));
  const ratingPosition = Math.min(ratingSteps.length, Math.max(1, ratingSteps.indexOf(currentComponent) + 1));

  const [menuOpened, setMenuOpened] = useState(false);

  const logoPath = studyConfig?.uiConfig.logoPath;
  const withProgressBar = useMemo(() => componentConfig.withProgressBar ?? studyConfig.uiConfig.withProgressBar, [componentConfig, studyConfig]);
  const showTitle = useMemo(() => componentConfig.showTitle ?? studyConfig.uiConfig.showTitle ?? true, [componentConfig, studyConfig]);

  const studyId = useStudyId();
  const studyHref = useHref(`/${studyId}`);

  const titleRef = useRef<HTMLHeadingElement | null>(null);
  const [isTruncated, setIsTruncated] = useState(false);
  const lastProgressRef = useRef<number>(0);

  const {
    isScreenRecording,
    isAudioRecording,
    setIsMuted,
    isMuted,
    clickToRecord,
    isSpeakingWhileMuted,
    showMutedWarning,
    screenRecordingError,
    audioRecordingError,
    currentComponentHasAudioRecording,
    audioStatus,
  } = useRecordingContext();
  const {
    isBrowserAllowed,
    isDeviceAllowed,
    isInputAllowed,
    isDisplayAllowed,
  } = useDeviceRules(studyConfig.studyRules);
  const hasUnmetDeviceRequirement = developmentModeEnabled
    && (!isBrowserAllowed || !isDeviceAllowed || !isInputAllowed || !isDisplayAllowed);
  const showDefaultFirebaseWarning = shouldWarnForDefaultFirebaseConfig();
  const showDefaultSupabaseWarning = shouldWarnForDefaultSupabaseConfig();
  const isScreenRecordingPermission = currentComponent === '$screen-recording.components.screenRecordingPermission';
  const showAudioStatus = currentComponentHasAudioRecording
    || isAudioRecording
    || (isScreenRecordingPermission && audioStatus !== 'idle');
  const showRecordingStatus = showAudioStatus || isScreenRecording || !!screenRecordingError;
  const isAudioActivelyRecording = audioStatus === 'recording' && !isMuted;
  let recordingLabel = '';
  if (isScreenRecording && isAudioActivelyRecording) {
    recordingLabel = 'Recording screen and audio';
  } else if (isScreenRecording) {
    recordingLabel = 'Recording screen';
  } else if (isAudioActivelyRecording) {
    recordingLabel = 'Recording audio';
  }

  useEffect(() => {
    if (!(isMuted && isSpeakingWhileMuted)) return undefined;

    const notificationId = showNotification({ title: 'You are muted', message: getMutedInstruction(clickToRecord), color: 'red' });

    return () => {
      hideNotification(notificationId);
    };
  }, [clickToRecord, isMuted, isSpeakingWhileMuted]);

  const { funcIndex } = useParams();

  useEffect(() => {
    const element = titleRef.current;
    if (element) {
      setIsTruncated(element.scrollWidth > element.offsetWidth);
    }
  }, [studyConfig]);

  // Update progress data in Firebase when progress changes
  useEffect(() => {
    if (studyConfig && storageEngine && dataCollectionEnabled) {
      const progressData = calculateProgressData(
        answers,
        flatSequence,
        studyConfig,
        currentStep,
        funcIndex,
      );

      // Calculate progress percentage for comparison
      const currentProgressPercent = progressData.total > 0 ? (progressData.answered.length / progressData.total) * 100 : 0;

      // Only update if progress has changed, is greater than 0, and we have a valid progress value
      if (currentProgressPercent !== lastProgressRef.current && currentProgressPercent > 0 && !Number.isNaN(currentProgressPercent)) {
        lastProgressRef.current = currentProgressPercent;
        storageEngine.updateProgressData(progressData).catch((error: unknown) => {
          console.warn('Failed to update progress data:', error);
        });
      }
    }
  }, [answers, flatSequence, studyConfig, currentStep, storageEngine, dataCollectionEnabled, funcIndex]);

  // Check if we have issues connecting to the database, if so show alert modal
  const { setAlertModal } = useStoreActions();
  const [firstMount, setFirstMount] = useState(true);

  useEffect(() => {
    if (!storageEngineFailedToConnect || !firstMount) {
      return undefined;
    }

    // Wait for 5 seconds before showing the storage connection error
    const timeoutId = window.setTimeout(() => {
      storeDispatch(setAlertModal({
        show: true,
        message: 'You may be behind a firewall blocking access, or the server collecting data may be down. Study data will not be saved. If you\'re taking the study you will not be compensated for your efforts.',
        title: 'Failed to connect to the storage engine',
      }));
      setFirstMount(false);
    }, 5000);

    return () => window.clearTimeout(timeoutId);
  }, [firstMount, setAlertModal, storageEngineFailedToConnect, storeDispatch]);

  return (
    <AppShell.Header className="header" p="md">
      <Grid mt={-7} align="center">
        <Grid.Col span={4}>
          <Flex align="center">
            <Image w={40} src={`${PREFIX}${logoPath}`} alt="Study Logo" className="logoImage" />
            <Space w="md" />
            {showTitle ? (
              <Title
                ref={titleRef}
                order={4}
                style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}
                title={isTruncated ? studyConfig?.studyMetadata.title : undefined}
                className="studyTitle"
              >
                {studyConfig?.studyMetadata.title}
              </Title>
            ) : null}
          </Flex>
        </Grid.Col>

        <Grid.Col span={4}>
          {withProgressBar && (
            ['prelim20', 'prelim-assigned'].includes(studyId) ? <nav aria-label="Review progress" style={{ display: 'grid', gridTemplateColumns: `repeat(${ratingSteps.length}, minmax(0, 1fr))`, gap: 3 }}>{ratingSteps.map((step, index) => {
              const complete = Object.entries(answers).some(([id, answer]) => (answer.componentName === step || id === `${step}_${index}`) && answer.endTime > -1 && reviewComplete(answer.answer));
              const current = step === currentComponent;
              return <button type="button" key={step} disabled={reviewNavigation.busy || current} onClick={() => void reviewNavigation.jump(flatSequence.indexOf(step))} aria-current={current ? 'step' : undefined} aria-label={`Visualization ${index + 1}: ${complete ? 'complete' : 'incomplete'}${current ? ', current' : ''}`} title={`Visualization ${index + 1}: ${complete ? 'Complete' : 'Incomplete'}`} style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', minHeight: 36, padding: 0, cursor: current ? 'default' : 'pointer', borderRadius: 4, border: current ? '2px solid var(--mantine-color-blue-6)' : '1px solid var(--mantine-color-gray-3)', background: complete ? 'var(--mantine-color-green-0)' : 'var(--mantine-color-gray-0)', color: complete ? 'var(--mantine-color-green-8)' : 'var(--mantine-color-gray-7)', fontSize: 11, fontWeight: current ? 700 : 500, lineHeight: 1.15 }}><span>{index + 1}</span><span aria-hidden="true" style={{ fontSize: 10, height: 11 }}>{complete ? '✓' : ''}</span></button>;
            })}</nav> : <div><Text size="sm" ta="center" mb={4}>{ratingPosition} / {ratingSteps.length}</Text><Progress radius="md" size="lg" value={progressPercent} className="progressBar" /></div>
          )}
        </Grid.Col>

        <Grid.Col span={4}>
          <Group wrap="nowrap" justify="right">
            {['prelim20', 'prelim-assigned'].includes(studyId) && <Text size="xs" role="status" aria-live="polite">{autosave.status}{autosave.status === 'Could not save' && <Button size="compact-xs" ml="xs" onClick={autosave.retry}>Retry</Button>}</Text>}
            {showRecordingStatus && (

              <Group ml="xl" gap={20} wrap="nowrap">
                {recordingLabel && <Text c="red" size="sm">{recordingLabel}</Text>}
                {screenRecordingError && <Text c="red" size="sm" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{screenRecordingError}</Text>}
                {audioStatus === 'denied' && audioRecordingError && <Text c="red" size="sm" style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{audioRecordingError}</Text>}
                {audioStatus === 'recording' && !isMuted && <RecordingAudioWaveform />}
                {clickToRecord && showAudioStatus && (audioStatus === 'denied' ? (
                  <ActionIcon color="red" variant="light" size="md" aria-label="Microphone error" data-disabled aria-disabled tabIndex={-1}>
                    <IconMicrophoneOff style={{ width: '70%', height: '70%' }} stroke={1.5} />
                  </ActionIcon>
                ) : audioStatus === 'pending' ? (
                  <Tooltip label="Microphone not enabled yet">
                    <ActionIcon color="gray" variant="light" size="md" aria-label="Microphone pending" data-disabled aria-disabled tabIndex={-1}>
                      <IconMicrophoneOff style={{ width: '70%', height: '70%' }} stroke={1.5} />
                    </ActionIcon>
                  </Tooltip>
                ) : (
                  <Tooltip label={showMutedWarning ? 'You are still muted. Press and hold to unmute.' : 'Press and hold to unmute.'} opened={showMutedWarning || undefined}>
                    <ActionIcon className={showMutedWarning ? classes.micBlink : undefined} color="blue" variant="light" size="md" aria-label="Click and hold to unmute microphone" onMouseDown={() => setIsMuted(false)} onMouseUp={() => setIsMuted(true)} onTouchStart={() => setIsMuted(false)} onTouchEnd={() => setIsMuted(true)}>
                      {isMuted ? <IconMicrophoneOff style={{ width: '70%', height: '70%' }} stroke={1.5} /> : <IconMicrophone style={{ width: '70%', height: '70%' }} stroke={1.5} />}
                    </ActionIcon>
                  </Tooltip>
                ))}
              </Group>
            )}
            {storageEngineFailedToConnect && <Tooltip multiline withArrow arrowSize={6} w={300} label="Failed to connect to the storage engine. Study data will not be saved. Check your connection or restart the app."><Badge size="lg" color="red">Storage Disconnected</Badge></Tooltip>}
            {showDefaultFirebaseWarning && (
              <Tooltip multiline withArrow arrowSize={6} w={360} label={DEFAULT_FIREBASE_WARNING_MESSAGE}>
                <Badge size="lg" color="orange">Default Firebase</Badge>
              </Tooltip>
            )}
            {showDefaultSupabaseWarning && (
              <Tooltip multiline withArrow arrowSize={6} w={360} label={DEFAULT_SUPABASE_WARNING_MESSAGE}>
                <Badge size="lg" color="orange">Default Supabase</Badge>
              </Tooltip>
            )}
            {!storageEngineFailedToConnect && !dataCollectionEnabled && <Badge size="lg" color="orange">Responses are not being saved</Badge>}
            {hasUnmetDeviceRequirement && developmentModeEnabled && <Tooltip multiline withArrow arrowSize={6} w={420} label="Your device does not meet this study's requirements. You are still able to explore this study while in debug mode."><Badge size="lg" color="red">Device Requirement Not Met</Badge></Tooltip>}
            {studyConfig?.uiConfig.helpTextPath !== undefined && (
              <Button
                variant="outline"
                onClick={() => { storeDispatch(toggleShowHelpText()); storeDispatch(incrementHelpCounter({ identifier: `${currentComponent}_${currentStep}` })); }}
              >
                Help
              </Button>
            )}

            <Menu
              shadow="md"
              width={200}
              withinPortal
              opened={menuOpened}
              onChange={setMenuOpened}
            >
              <Menu.Target>
                <ActionIcon size="lg" className="studyBrowserMenuDropdown" variant="subtle" color="gray">
                  <IconDotsVertical />
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                {developmentModeEnabled && (
                  <Menu.Item
                    leftSection={<IconSchema size={14} />}
                    onClick={() => storeDispatch(toggleStudyBrowser())}
                  >
                    Study Browser
                  </Menu.Item>
                )}
                <Menu.Item
                  component="a"
                  href={
                    studyConfig !== null
                      ? `mailto:${studyConfig.uiConfig.contactEmail}`
                      : undefined
                  }
                  leftSection={<IconMail size={14} />}
                >
                  Contact
                </Menu.Item>
                {developmentModeEnabled && (
                  <Menu.Item
                    leftSection={<IconUserPlus size={14} />}
                    disabled={isAnalysis}
                    onClick={() => getNewParticipant(storageEngine, studyHref)}
                  >
                    Next Participant
                  </Menu.Item>
                )}
                {developmentModeEnabled && (
                  <Menu.Item
                    leftSection={<IconChartHistogram size={14} />}
                    component="a"
                    href={`${PREFIX}analysis/stats/${studyId}`}
                  >
                    Analyze & Manage
                  </Menu.Item>
                )}
              </Menu.Dropdown>
            </Menu>
          </Group>
        </Grid.Col>
      </Grid>
    </AppShell.Header>
  );
}

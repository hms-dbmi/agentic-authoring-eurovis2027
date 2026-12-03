import { useFlatSequence } from '../../store/store';
import { Box, Text, Divider } from '@mantine/core';
import { useMemo } from 'react';
import { ReactMarkdownWrapper } from '../ReactMarkdownWrapper';
import { useStudyConfig } from '../../store/hooks/useStudyConfig';
import { useStoredAnswer } from '../../store/hooks/useStoredAnswer';
import { ResponseBlock } from '../response/ResponseBlock';
import { useCurrentComponent, useStudyId } from '../../routes/utils';
import { studyComponentToIndividualComponent } from '../../utils/handleComponentInheritance';

export function AppNavBar({
  width, top, bottom, sidebarOpen,
}: {
  width: number,
  top: number,
  bottom: number,
  sidebarOpen: boolean,
}) {
  // Get the config for the current step
  const independentScroll = ['prelim20', 'prelim-assigned'].includes(useStudyId());
  const studyConfig = useStudyConfig();
  const currentComponent = useCurrentComponent();
  const items = useFlatSequence().filter(step => step.startsWith('item_'));
  const position = items.indexOf(currentComponent) + 1;
  const ordinal = `${position}${position % 100 >= 11 && position % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[position % 10] || 'th'}`;
  const stepConfig = studyConfig.components[currentComponent];

  const currentConfig = useMemo(() => {
    if (stepConfig) {
      const resolved = studyComponentToIndividualComponent(stepConfig, studyConfig);
      if (!independentScroll) return resolved;
      return { ...resolved, response: resolved.response?.filter(response => response.id !== 'framing').map(response => {
        if (response.id === 'rating' && response.type === 'radio') return { ...response, prompt: 'Question 1. How useful is this visualization for the request shown?' };
        if (response.id === 'failure_dimensions' && response.type === 'matrix-checkbox') return { ...response, required: true, prompt: 'Question 2. Which aspects need improvement?', secondaryText: 'Check Looks fine if you see no issues across all eight aspects. Otherwise, mark any issues or aspects you cannot assess in the table; leave the other rows blank.' };
        if (response.id === 'comment' && response.type === 'longText') return { ...response, prompt: 'Comments', required: true, withDontKnow: true, placeholder: 'Please leave a short explanation of why you gave the rating above.' };
        return response;
      }) };
    }

    return null;
  }, [stepConfig, studyConfig, independentScroll]);

  const status = useStoredAnswer();

  const instruction = currentConfig?.instruction || '';
  const instructionLocation = useMemo(() => currentConfig?.instructionLocation ?? studyConfig.uiConfig.instructionLocation ?? 'sidebar', [currentConfig, studyConfig]);
  const instructionInSideBar = instructionLocation === 'sidebar';

  return currentConfig ? (
    <Box
      className="sidebar"
      bg="gray.1"
      display={sidebarOpen ? 'block' : 'none'}
      style={{
        marginBottom: bottom,
        marginTop: top,
        position: 'relative',
        zIndex: 0,
        ...(independentScroll ? { height: `calc(100dvh - ${top + bottom}px)`, overflowY: 'auto', overscrollBehavior: 'contain' } as const : {}),
      }}
      w={width}
      miw={width}
    >
      {instructionInSideBar && instruction !== '' && (independentScroll ? <Box p="md" pb={0}>
        <Text size="sm" mb="md">Thank you for sharing your expertise. Please rate how useful the visualization is for the request described below. This is the {ordinal} out of {items.length} visualizations we ask you to rate.</Text>
        <Divider mb="md" />
        <Text c="orange.8" fw={700} mb="sm">Imagine the following scenario:</Text>
        <Text fw={700} size="sm" mb="xs">The researcher wrote the following prompt:</Text>
        <Box component="blockquote" m={0} mb="md" p="sm" style={{ borderLeft: '3px solid var(--mantine-color-orange-5)', background: 'var(--mantine-color-gray-0)', borderRadius: 4 }}>
          <ReactMarkdownWrapper text={instruction} />
        </Box>
        <Text size="sm">And they got the visualization shown on the right. It is a live, interactive view. Try panning (drag) and zooming (scroll or pinch) where the visualization supports these interactions, and hover for tooltips.</Text>
      </Box> : <Box bg="gray.3" p="md"><Text span c="orange.8" fw={700} inherit>Task:</Text><ReactMarkdownWrapper text={instruction} /></Box>)}

      <Box p="md">
        <ResponseBlock
          key={`${currentComponent}-sidebar-response-block`}
          status={status}
          config={currentConfig}
          location="sidebar"
        />
      </Box>
    </Box>
  ) : null;
}

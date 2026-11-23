import { useState, useCallback, useEffect, useRef } from 'react';
import { useRecoilState } from 'recoil';
import { useToastContext } from '@librechat/client';
import { useGetCustomConfigSpeechQuery } from 'librechat-data-provider/react-query';
import SpeechRecognitionImport, { useSpeechRecognition } from 'react-speech-recognition';
import { useLocalize } from '~/hooks';
import store from '~/store';

/** `abortListening` stays optional: it is not part of what makes a module a
 *  usable controller, so a build without it must still count as supported. */
type SpeechRecognitionController = Pick<
  typeof SpeechRecognitionImport,
  'startListening' | 'stopListening'
> &
  Partial<Pick<typeof SpeechRecognitionImport, 'abortListening'>> & {
    getRecognition?: () => Partial<EventTarget> | null;
  };
type SpeechRecognitionModule = Partial<SpeechRecognitionController> & {
  default?: Partial<SpeechRecognitionController>;
};

const hasSpeechRecognitionController = (
  controller?: Partial<SpeechRecognitionController>,
): controller is SpeechRecognitionController =>
  typeof controller?.startListening === 'function' &&
  typeof controller.stopListening === 'function';

const speechRecognitionModule = SpeechRecognitionImport as SpeechRecognitionModule;
const SpeechRecognition = hasSpeechRecognitionController(speechRecognitionModule)
  ? speechRecognitionModule
  : speechRecognitionModule.default;

/**
 * The composer holding the page's recognizer. There is one microphone to listen to, so one
 * composer at a time: a second one that claimed it too would be handed the first one's words.
 */
let holder: object | null = null;

function recognitionErrorMessage(code?: string) {
  switch (code) {
    case 'not-allowed':
    case 'audio-capture':
      return 'com_ui_microphone_unavailable';
    case 'service-not-allowed':
      return 'com_ui_speech_browser_service_blocked';
    case 'network':
      return 'com_ui_speech_browser_network_error';
    case 'language-not-supported':
      return 'com_ui_speech_browser_language_not_supported';
    default:
      return 'com_ui_speech_transcription_failed';
  }
}

const useSpeechToTextBrowser = (
  setText: (text: string, takeId?: number) => void,
  onTranscriptionComplete: (text: string, takeId?: number) => void,
  onTranscriptionSettled: (takeId?: number) => void,
  autoSendText: number,
) => {
  const localize = useLocalize();
  const { showToast } = useToastContext();
  const { data: speechConfig } = useGetCustomConfigSpeechQuery({ enabled: true });
  const sttExternal = Boolean(speechConfig?.sttExternal);

  const lastTranscript = useRef('');
  const activeTakeIdRef = useRef<number | undefined>(undefined);
  const timeoutRef = useRef<NodeJS.Timeout | null>();
  const [languageSTT] = useRecoilState<string>(store.languageSTT);

  /**
   * Whether this composer asked for the take in progress. The page has one recognizer, and
   * every composer on it is told what it hears. Only the one that started the take collects its
   * transcript and shows itself listening, so a take in one composer is never written into
   * another, or sent from it.
   */
  const [owns, setOwnsState] = useState(false);
  /** Read where no render has caught up yet: a take started and the composer gone at once. */
  const ownsRef = useRef(false);
  const self = useRef({}).current;
  const setOwns = useCallback(
    (value: boolean) => {
      if (value) {
        holder = self;
      } else if (holder === self) {
        holder = null;
      }
      ownsRef.current = value;
      setOwnsState(value);
    },
    [self],
  );
  const {
    finalTranscript,
    resetTranscript,
    interimTranscript,
    isMicrophoneAvailable,
    browserSupportsSpeechRecognition,
  } = useSpeechRecognition({ transcribing: owns });
  const handleRecognitionFailure = useCallback(
    (takeId: number | undefined, code?: string) => {
      // In continuous mode the browser can end a quiet segment. The recognizer restarts it.
      if (code === 'no-speech' || !ownsRef.current || activeTakeIdRef.current !== takeId) {
        return;
      }
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      setOwns(false);
      onTranscriptionSettled(takeId);
      if (code !== 'aborted') {
        // Continuous browser recognition otherwise restarts after a terminal error.
        if (code && SpeechRecognition?.abortListening) {
          void Promise.resolve(SpeechRecognition.abortListening()).catch(() => undefined);
        }
        showToast({
          message: localize(recognitionErrorMessage(code)),
          status: 'error',
        });
      }
    },
    [localize, onTranscriptionSettled, setOwns, showToast],
  );

  useEffect(() => {
    const recognition = SpeechRecognition?.getRecognition?.();
    const onError = (event: Event) => {
      handleRecognitionFailure(
        activeTakeIdRef.current,
        (event as Event & { error?: string }).error,
      );
    };
    recognition?.addEventListener?.('error', onError);
    return () => recognition?.removeEventListener?.('error', onError);
  }, [handleRecognitionFailure]);

  const transcript = [finalTranscript, interimTranscript].filter(Boolean).join(' ');
  useEffect(() => {
    if (!owns || !transcript || lastTranscript.current === transcript) {
      return;
    }
    lastTranscript.current = transcript;
    setText(transcript, activeTakeIdRef.current);
  }, [owns, setText, transcript]);

  /**
   * The recognizer's final result lands in `useSpeechRecognition`'s reducer before
   * `stopListening` resolves, but reaches `setText` only through the effect above.
   * Settling from an effect declared after it, off a state update queued behind that
   * result, keeps the take busy until the final transcript is in the composer.
   */
  const [stoppedTake, setStoppedTake] = useState<{ takeId?: number } | null>(null);
  useEffect(() => {
    if (stoppedTake == null) {
      return;
    }
    setStoppedTake(null);
    onTranscriptionSettled(stoppedTake.takeId);
    setOwns(false);
    // An enabled auto-send delay starts at the user's stop, never at a pause between words.
    if (autoSendText > -1 && transcript) {
      timeoutRef.current = setTimeout(() => {
        timeoutRef.current = null;
        onTranscriptionComplete(transcript, stoppedTake.takeId);
      }, autoSendText * 1000);
    }
  }, [
    autoSendText,
    onTranscriptionComplete,
    onTranscriptionSettled,
    setOwns,
    stoppedTake,
    transcript,
  ]);

  const startRecording = useCallback(
    (takeId?: number) => {
      if (!browserSupportsSpeechRecognition) {
        showToast({
          message: sttExternal
            ? localize('com_ui_speech_not_supported_use_external')
            : localize('com_ui_speech_not_supported'),
          status: 'error',
        });
        return;
      }

      if (!isMicrophoneAvailable) {
        showToast({
          message: localize('com_ui_microphone_unavailable'),
          status: 'error',
        });
        return;
      }

      if (!hasSpeechRecognitionController(SpeechRecognition)) {
        showToast({
          message: sttExternal
            ? localize('com_ui_speech_not_supported_use_external')
            : localize('com_ui_speech_not_supported'),
          status: 'error',
        });
        return;
      }

      /** Another composer is recording. Its take is not this one's to share or to end. */
      if (holder != null) {
        if (holder !== self) {
          showToast({ message: localize('com_ui_speech_in_use'), status: 'warning' });
        }
        return;
      }

      // The library does not clear transcripts when starting continuous recognition.
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      activeTakeIdRef.current = takeId;
      lastTranscript.current = '';
      resetTranscript();
      setOwns(true);
      void Promise.resolve(
        SpeechRecognition.startListening({
          language: languageSTT || undefined,
          continuous: true,
        }),
      ).catch(() => handleRecognitionFailure(takeId));
    },
    [
      self,
      handleRecognitionFailure,
      setOwns,
      browserSupportsSpeechRecognition,
      isMicrophoneAvailable,
      languageSTT,
      localize,
      resetTranscript,
      showToast,
      sttExternal,
    ],
  );

  const stopRecording = useCallback(async () => {
    if (!ownsRef.current) {
      return;
    }
    const takeId = activeTakeIdRef.current;
    try {
      if (hasSpeechRecognitionController(SpeechRecognition)) {
        await SpeechRecognition.stopListening();
      }
    } finally {
      if (ownsRef.current && activeTakeIdRef.current === takeId) {
        setStoppedTake({ takeId });
      }
    }
  }, []);

  /**
   * Drops the take without emitting a transcript. `abortListening` discards the
   * recogniser's buffered result, and the pending auto-send timer is cleared so
   * a transcript that already landed cannot fire after the user cancelled.
   */
  const abortListening = useCallback(() => {
    if (timeoutRef.current) {
      clearTimeout(timeoutRef.current);
      timeoutRef.current = null;
    }
    lastTranscript.current = '';
    if (hasSpeechRecognitionController(SpeechRecognition)) {
      if (typeof SpeechRecognition.abortListening === 'function') {
        SpeechRecognition.abortListening();
      } else {
        SpeechRecognition.stopListening();
      }
    }
    resetTranscript();
    setOwns(false);
  }, [resetTranscript, setOwns]);

  /**
   * A composer that goes away while its take is running ends it: the recognizer is the page's,
   * and would otherwise keep the microphone open with no composer showing that it is, or
   * offering to stop it. A take another composer owns is not this one's to end.
   */
  useEffect(
    () => () => {
      if (timeoutRef.current) {
        clearTimeout(timeoutRef.current);
        timeoutRef.current = null;
      }
      if (!ownsRef.current) {
        return;
      }
      ownsRef.current = false;
      if (holder === self) {
        holder = null;
      }
      if (!hasSpeechRecognitionController(SpeechRecognition)) {
        return;
      }
      if (typeof SpeechRecognition.abortListening === 'function') {
        SpeechRecognition.abortListening();
      } else {
        SpeechRecognition.stopListening();
      }
    },
    [self],
  );

  return {
    isListening: owns,
    isLoading: false,
    startRecording,
    stopRecording,
    abortRecording: abortListening,
  };
};

export default useSpeechToTextBrowser;

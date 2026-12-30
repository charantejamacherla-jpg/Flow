
import numpy as np
import sounddevice as sd
from faster_whisper import WhisperModel


SAMPLE_RATE = 16000
MIC_DEVICE = 2

CHUNK_SECONDS = 0.2
SILENCE_SECONDS = 1.2
WAIT_FOR_SPEECH_SECONDS = 8
MAX_SPEECH_SECONDS = 12
VOICE_THRESHOLD = 0.015

_whisper_model = None


def get_whisper_model():
    global _whisper_model

    if _whisper_model is None:
        print("Loading Whisper base.en...")
        _whisper_model = WhisperModel(
            "base.en",
            device="cpu",
            compute_type="int8"
        )
        print("Whisper ready.")

    return _whisper_model


def record_audio():
    print("\nListening...")

    chunk_size = int(CHUNK_SECONDS * SAMPLE_RATE)
    audio_chunks = []

    waiting_time = 0
    silence_time = 0
    speech_time = 0
    speech_started = False

    with sd.InputStream(
        samplerate=SAMPLE_RATE,
        channels=1,
        dtype="float32",
        device=MIC_DEVICE,
        blocksize=chunk_size
    ) as stream:

        while True:
            chunk, overflowed = stream.read(chunk_size)
            chunk = chunk.flatten()

            volume = float(np.sqrt(np.mean(chunk ** 2)))

            if not speech_started:
                waiting_time += CHUNK_SECONDS

                if volume >= VOICE_THRESHOLD:
                    speech_started = True
                    print("Speech detected.")
                    audio_chunks.append(chunk.copy())
                    speech_time += CHUNK_SECONDS

                elif waiting_time >= WAIT_FOR_SPEECH_SECONDS:
                    print("No speech detected.")
                    return None

            else:
                audio_chunks.append(chunk.copy())
                speech_time += CHUNK_SECONDS

                if volume < VOICE_THRESHOLD:
                    silence_time += CHUNK_SECONDS
                else:
                    silence_time = 0

                if silence_time >= SILENCE_SECONDS:
                    break

                if speech_time >= MAX_SPEECH_SECONDS:
                    break

    if not audio_chunks:
        return None

    return np.concatenate(audio_chunks).astype(np.float32)


def transcribe(audio):
    model = get_whisper_model()

    segments, info = model.transcribe(
        audio,
        language="en",
        beam_size=5,
        best_of=5,
        vad_filter=False,
        temperature=0.0,
        initial_prompt="Flow, open YouTube, open Chrome, open Google, search the web."
    )

    return " ".join(
        segment.text.strip() for segment in segments
    ).strip().lower()


def listen():
    try:
        audio = record_audio()

        if audio is None:
            return ""

        command = transcribe(audio)

        if command:
            print("Recognized command:", command)

        return command

    except Exception as error:
        return f"error:{error}"

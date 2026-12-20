
import sounddevice as sd
import vosk
import json

MODEL_PATH = "models/vosk-model-small-en-us-0.15/vosk-model-small-en-us-0.15"


def listen():
    try:
        model = vosk.Model(MODEL_PATH)
        recognizer = vosk.KaldiRecognizer(model, 16000)

        print("Listening...")

        audio = sd.rec(
            int(6 * 16000),
            samplerate=16000,
            channels=1,
            dtype="int16"
        )
        sd.wait()

        recognizer.AcceptWaveform(audio.tobytes())
        result = json.loads(recognizer.FinalResult())

        return result.get("text", "").lower()

    except Exception as error:
        return f"error:{error}"

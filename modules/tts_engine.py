import pyttsx3
import config

def get_voice_engine():
    """Initializes a clean pyttsx3 engine instance."""
    try:
        engine = pyttsx3.init('sapi5')
    except Exception:
        engine = pyttsx3.init()
    
    # Configure speed and volume
    engine.setProperty('rate', getattr(config, 'SPEECH_RATE', 175))
    engine.setProperty('volume', getattr(config, 'VOLUME_LEVEL', 1.0))
    
    # Set requested system voice index
    voices = engine.getProperty('voices')
    voice_index = getattr(config, 'VOICE_INDEX', 0)
    
    if voices and 0 <= voice_index < len(voices):
        engine.setProperty('voice', voices[voice_index].id)
    
    return engine

def speak(text):
    """Converts input text to speech using the selected local voice."""
    print(f"\n[JARVIS]: {text}")
    try:
        engine = get_voice_engine()
        engine.say(text)
        engine.runAndWait()
        engine.stop()
    except Exception as e:
        print(f"[TTS Audio Error]: {e}")
    
"""In-memory, bounded, lazy local speech-to-text."""
import io, math, sys, threading
from pathlib import Path
from .. import config

_DEPS=config.ROOT/'vendor_stt'
if _DEPS.exists() and str(_DEPS) not in sys.path:sys.path.append(str(_DEPS))
_model=None
_model_name=None
_lock=threading.Lock()
MAX_SECONDS=15
MAX_BYTES=2*1024*1024
SAMPLE_RATE=16000

class VoiceError(Exception):pass
class AudioTooLong(VoiceError):pass
class VoiceBusy(VoiceError):pass
class VoiceUnavailable(VoiceError):pass

def model_path(name=None):
    name=name or config.STT_MODEL
    if name not in ('tiny.en','base.en','small.en'):return None
    root=config.DATA/'models'/'hub'/('models--Systran--faster-whisper-'+name)/'snapshots'
    try:
        options=sorted((p for p in root.iterdir() if (p/'model.bin').is_file() and (p/'config.json').is_file() and (p/'tokenizer.json').is_file()),key=lambda x:x.name)
    except OSError:return None
    return options[-1] if options else None

def available():
    from importlib.util import find_spec
    try:return bool(model_path() and find_spec('faster_whisper') and find_spec('av'))
    except (ValueError,ImportError):return False

def decode_audio(data):
    try:
        import av
        import numpy as np
    except ImportError as exc:
        raise VoiceUnavailable('Audio decoder is not installed on this server') from exc
    if not data:raise VoiceError('Empty audio')
    count=0;parts=[]
    try:
        with av.open(io.BytesIO(data),mode='r') as container:
            if not container.streams.audio:raise VoiceError('No audio stream')
            resampler=av.audio.resampler.AudioResampler(format='s16',layout='mono',rate=SAMPLE_RATE)
            for frame in container.decode(audio=0):
                frame.pts=None
                for sample in resampler.resample(frame):
                    arr=sample.to_ndarray().reshape(-1)
                    count+=len(arr)
                    if count>MAX_SECONDS*SAMPLE_RATE:raise AudioTooLong('Audio must be 15 seconds or shorter')
                    parts.append(arr.copy())
            for sample in resampler.resample(None):
                arr=sample.to_ndarray().reshape(-1);count+=len(arr)
                if count>MAX_SECONDS*SAMPLE_RATE:raise AudioTooLong('Audio must be 15 seconds or shorter')
                parts.append(arr.copy())
    except AudioTooLong:raise
    except VoiceError:raise
    except Exception as exc:raise VoiceError('Could not decode audio') from exc
    if not parts:raise VoiceError('No speech detected')
    return np.concatenate(parts).astype(np.float32)/32768.0

def transcribe(data):
    global _model,_model_name
    if not _lock.acquire(blocking=False):raise VoiceBusy('Speech recognition is busy')
    try:
        audio=decode_audio(data)
        if _model is None or _model_name!=config.STT_MODEL:
            path=model_path()
            if path is None:raise VoiceUnavailable('Local speech model is not installed')
            try:
                from faster_whisper import WhisperModel
                _model=WhisperModel(str(path),device='cpu',compute_type='int8',cpu_threads=2,num_workers=1,local_files_only=True)
                _model_name=config.STT_MODEL
            except Exception as exc:raise VoiceUnavailable('Local speech model could not be loaded') from exc
        try:
            segments,info=_model.transcribe(
                audio,language='en',beam_size=5,best_of=5,temperature=0.0,
                vad_filter=True,vad_parameters={'threshold':0.35,'min_speech_duration_ms':200,
                    'min_silence_duration_ms':400,'speech_pad_ms':300},
                condition_on_previous_text=False)
            segments=list(segments)
        except Exception as exc:raise VoiceError('Transcription failed') from exc
        text=' '.join(x.text.strip() for x in segments).strip()
        if not text:raise VoiceError('No speech detected')
        confidence=round(min(1,max(0,min(math.exp(x.avg_logprob) for x in segments))),3)
        return {'text':text,'language':'en','confidence':confidence,'model':_model_name}
    finally:_lock.release()

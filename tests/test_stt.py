import io,wave
import pytest
from fastapi.testclient import TestClient
import backend.app.main as main
from backend.app.voice import stt

@pytest.fixture
def client(monkeypatch):
 async def warm(*args,**kwargs):yield 'ready'
 monkeypatch.setattr(main,'stream_answer',warm)
 monkeypatch.setattr(main.config,'STT_BACKEND','server')
 monkeypatch.setattr(stt,'available',lambda:True)
 with TestClient(main.app) as c:
  main.limits.clear();main.stt_limits.clear();yield c

def test_stt_reads_audio_in_memory_and_returns_transcript(client,monkeypatch,caplog):
 seen=[]
 def transcribe(data):
  seen.append((type(data),bytes(data)))
  return {'text':'What material is this?','confidence':.9,'language':'en','model':'fake'}
 monkeypatch.setattr(stt,'transcribe',transcribe)
 result=client.post('/api/stt',content=b'synthetic audio',headers={'Content-Type':'audio/wav'})
 assert result.status_code==200 and result.json()['text']=='What material is this?'
 assert seen==[(bytearray,b'synthetic audio')]
 assert 'synthetic audio' not in caplog.text and 'What material is this?' not in caplog.text

def test_stt_limits_types_rates_and_backend(client,monkeypatch):
 monkeypatch.setattr(stt,'transcribe',lambda data:{'text':'ok','confidence':.9})
 assert client.post('/api/stt',content=b'x',headers={'Content-Type':'text/plain'}).status_code==415
 assert client.post('/api/stt',content=b'x'*(2*1024*1024+1),headers={'Content-Type':'audio/wav'}).status_code==413
 main.stt_limits.clear()
 for _ in range(10):assert client.post('/api/stt',content=b'x',headers={'Content-Type':'audio/wav'}).status_code==200
 assert client.post('/api/stt',content=b'x',headers={'Content-Type':'audio/wav'}).status_code==429
 main.stt_limits.clear();main.state['chat_active']=1
 assert client.post('/api/stt',content=b'x',headers={'Content-Type':'audio/wav'}).status_code==409
 main.state['chat_active']=0
 monkeypatch.setattr(main.config,'STT_BACKEND','browser')
 assert client.post('/api/stt',content=b'x',headers={'Content-Type':'audio/wav'}).status_code==404

def test_stt_refuses_oversized_duration(client):
 buf=io.BytesIO()
 with wave.open(buf,'wb') as f:f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(b'\0\0'*(16*16000))
 assert len(buf.getvalue())<stt.MAX_BYTES
 result=client.post('/api/stt',content=buf.getvalue(),headers={'Content-Type':'audio/wav'})
 assert result.status_code==413 and '15 seconds' in result.json()['detail']

def test_stt_no_speech_and_unavailable(client,monkeypatch):
 def fail(data):raise stt.VoiceError('No speech detected')
 monkeypatch.setattr(stt,'transcribe',fail)
 assert client.post('/api/stt',content=b'no-speech',headers={'Content-Type':'audio/webm'}).status_code==422
 monkeypatch.setattr(stt,'available',lambda:False)
 assert client.post('/api/stt',content=b'x',headers={'Content-Type':'audio/wav'}).status_code==503
 assert client.get('/api/voice/config').json()['server_available'] is False


def test_low_confidence_segment_prevents_high_overall_confidence(monkeypatch):
 import math
 from types import SimpleNamespace
 from backend.app import config
 class FakeModel:
  def transcribe(self,*args,**kwargs):
   return iter([SimpleNamespace(text='first',avg_logprob=math.log(.9)),SimpleNamespace(text='second',avg_logprob=math.log(.4))]),None
 monkeypatch.setattr(stt,'decode_audio',lambda data:object())
 monkeypatch.setattr(stt,'_model',FakeModel());monkeypatch.setattr(stt,'_model_name',config.STT_MODEL)
 result=stt.transcribe(b'synthetic')
 assert result['text']=='first second' and result['confidence']==.4


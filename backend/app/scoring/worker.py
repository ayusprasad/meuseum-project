"""A single low-priority worker, with no unbounded queue."""
import ctypes
import sys
import threading
from concurrent.futures import ThreadPoolExecutor


class ScoringWorker:
    def __init__(self):
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='answer-score')
        self.lock=threading.Lock();self.active=set()

    def submit(self,session,fn):
        with self.lock:
            if self.active:return None
            self.active.add(session)
        def run():
            try:
                if sys.platform=='win32':
                    kernel=ctypes.windll.kernel32
                    kernel.GetCurrentThread.restype=ctypes.c_void_p
                    kernel.SetThreadPriority.argtypes=[ctypes.c_void_p,ctypes.c_int]
                    kernel.SetThreadPriority(kernel.GetCurrentThread(),-1)
                return fn()
            finally:
                with self.lock:self.active.discard(session)
        try:return self.pool.submit(run)
        except RuntimeError:
            with self.lock:self.active.discard(session)
            return None

    def close(self):self.pool.shutdown(wait=False,cancel_futures=True)

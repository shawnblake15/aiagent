"""The graphics card is shared with everything else on the computer: a browser, a game, a render. Windows normally gives
each of them the same turn, and then a customer waits for somebody's video. Calls go first."""
import ctypes
import os


def goes_first(proc=None):
    """For the program that calls this, or for one we started."""
    if os.name != "nt":
        return
    windows = ctypes.windll.kernel32
    windows.GetCurrentProcess.restype = ctypes.c_void_p
    process = ctypes.c_void_p(int(proc._handle) if proc else windows.GetCurrentProcess())
    if ctypes.windll.gdi32.D3DKMTSetProcessSchedulingPriorityClass(process, 5):          # 5: before everybody else. 0 means done
        print("[gpu] Windows didn't let us go first on the graphics card", flush=True)

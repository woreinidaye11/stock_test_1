"""Best-effort one-shot wake for the next checkpoint on AC. No power-plan edits."""
import ctypes
import os


def create():
    if os.name != "nt":
        return None
    return Wake(ctypes.WinDLL("kernel32",use_last_error=True))


class Wake:
    def __init__(self, api):
        self.api = api
        self.at = 0
        self.status = "pending"
        api.CreateWaitableTimerW.restype = ctypes.c_void_p
        api.CreateWaitableTimerW.argtypes = (ctypes.c_void_p,ctypes.c_int,ctypes.c_wchar_p)
        api.SetWaitableTimer.argtypes = (ctypes.c_void_p,ctypes.POINTER(ctypes.c_longlong),
                                         ctypes.c_long,ctypes.c_void_p,ctypes.c_void_p,ctypes.c_int)
        api.CancelWaitableTimer.argtypes = (ctypes.c_void_p,)
        self.handle = api.CreateWaitableTimerW(None,0,None)
        if not self.handle:
            raise OSError("timer unavailable")

    def schedule(self,slot,now):
        # SYSTEM_POWER_STATUS is four BYTEs and two DWORDs. Unknown AC is not a reason to wake.
        status = (ctypes.c_ubyte*12)()
        powered = self.api.GetSystemPowerStatus(status) and status[0]==1
        if not powered:
            if self.at:
                self.api.CancelWaitableTimer(self.handle)
                self.at = 0
            self.status = "battery"
            return
        when = slot-30
        if when<=now or self.at==when:
            return
        # UTC FILETIME in 100-ns units since 1601. No repetition or callback. The process
        # owns the handle, so closing Kantu automatically releases the pending wake request.
        due = ctypes.c_longlong((when+11644473600)*10_000_000)
        ctypes.set_last_error(0)
        ok = self.api.SetWaitableTimer(self.handle,ctypes.byref(due),0,None,None,True)
        if not ok or ctypes.get_last_error()==50:  # ERROR_NOT_SUPPORTED
            raise OSError("resume timer unavailable")
        self.at = when
        self.status = "requested"

"""Static-file-derived Holtek M99 protocol. No vendor DLL execution."""
from pathlib import Path
import json, time
import os
from contextlib import contextmanager


@contextmanager
def control_transaction():
    """Prevent other M99 tools from overwriting a shared HID feature reply."""
    if os.name != 'nt':
        yield
        return
    import ctypes
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.WaitForSingleObject.restype = wintypes.DWORD
    kernel.ReleaseMutex.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    mutex = kernel.CreateMutexW(None, False, r'Local\M99-Octane-USB-Control')
    if not mutex:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if kernel.WaitForSingleObject(mutex, 10000) not in (0, 0x80):
            raise TimeoutError('M99 USB interface is busy')
        try:
            yield
        finally:
            kernel.ReleaseMutex(mutex)
    finally:
        kernel.CloseHandle(mutex)

KEY = b'\0' + b'64A3E2' + b'\0'
CONST = b'RoNgtEng'
def encode(data):
    b=bytearray(data)
    for a,c in [(0,5),(1,4),(2,7),(3,6)]: b[a],b[c]=b[c],b[a]
    for i in range(1,7): b[i]^=KEY[i]
    v=int.from_bytes(b,'big'); v=((v<<3)|(v>>61))&((1<<64)-1)
    return bytes((x+((c<<4|c>>4)&255))&255 for x,c in zip(v.to_bytes(8,'big'),CONST))
def decode(data):
    b=bytes((x-((c<<4|c>>4)&255))&255 for x,c in zip(data,CONST))
    v=int.from_bytes(b,'big');v=(v>>3|v<<61)&((1<<64)-1);b=bytearray(v.to_bytes(8,'big'))
    for i in range(1,7): b[i]^=KEY[i]
    for a,c in [(0,5),(1,4),(2,7),(3,6)]:b[a],b[c]=b[c],b[a]
    return bytes(b)
def packet(cmd,args=()):
    b=bytes([cmd,*args]);
    if len(b)>7:raise ValueError('Header exceeds seven bytes')
    b=b.ljust(7,b'\0');return b'\0'+encode(b+bytes([(~sum(b))&255]))
class Mouse:
    def __init__(self):
        import hid
        ds=[d for d in hid.enumerate(0x04d9,0xa09f) if d['usage_page']==0xff00 and d['usage']==0xff00]
        if len(ds)!=1:raise RuntimeError(f'Expected one M99 control interface; found {len(ds)}')
        self.dev=hid.device();self.dev.open_path(ds[0]['path']);self.log=[]
    def send(self,cmd,args=(),read=False,payload=None,*,settle=.02):
        with control_transaction():
            result = self._transfer(cmd, args, read, payload)
        if settle:time.sleep(settle)
        return result

    def _transfer(self,cmd,args,read,payload):
        tx=packet(cmd,args); n=self.dev.send_feature_report(tx)
        if n!=9:raise IOError(f'Short feature write: {n}')
        result=None
        if read:
            rx=bytes(self.dev.get_feature_report(0,9))
            if len(rx)!=9:raise IOError(f'Short feature reply: {rx.hex()}')
            result=decode(rx[1:]);
            if result[0] != cmd:raise IOError(f'Unexpected reply command: {result.hex()}')
        if payload is not None:
            for pos in range(0,len(payload),32):
                block=b'\0'+payload[pos:pos+32].ljust(32,b'\0')
                if self.dev.write(block)!=33:raise IOError('Short output write')
                time.sleep(.12)
        self.log.append(dict(command=hex(cmd),tx=tx.hex(),reply=result.hex() if result else None,payload=payload.hex() if payload is not None else None))
        return result
    def authenticate(self):
        challenge=bytes([0x39,0x72,0xa5,0xc1]);r=self.send(0,challenge,True)
        if r[1:5]!=challenge:raise IOError(f'Challenge mismatch: {r.hex()}')
    def close(self):self.dev.close()
if __name__=='__main__':
    m=Mouse()
    try:
        m.authenticate()
        for cmd in [0x83,0x8b]:
            print(hex(cmd),m.send(cmd,read=True).hex())
    finally:
        Path('analysis/probe.json').write_text(json.dumps(m.log,indent=2));m.close()

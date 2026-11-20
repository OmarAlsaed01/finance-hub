"""Save and load one secret (the SimpleFIN Access URL) using Windows DPAPI.

DPAPI encrypts with a key derived from the logged-in Windows user, so the file
can't be read by other Windows users or after copying it to another PC.
Any program running as this user can still decrypt it (spec section 6).
Windows only. Nothing here ever prints or logs the secret.
"""
import ctypes
from ctypes import wintypes
from pathlib import Path

# Extra "salt" so a program calling DPAPI with defaults can't decrypt our file.
_ENTROPY = b"finance-hub/access-url"
_NO_UI = 0x01  # CRYPTPROTECT_UI_FORBIDDEN: never show a dialog from a task


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _blob(data: bytes) -> _Blob:
    buf = ctypes.create_string_buffer(data, len(data))
    # Keep buf alive by attaching it to the struct.
    b = _Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    b._buf = buf
    return b


def _call(func_name: str, data: bytes) -> bytes:
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    func = getattr(crypt32, func_name)
    func.argtypes = [ctypes.POINTER(_Blob), ctypes.c_void_p, ctypes.POINTER(_Blob),
                     ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(_Blob)]
    src, entropy, out = _blob(data), _blob(_ENTROPY), _Blob()
    if not func(ctypes.byref(src), None, ctypes.byref(entropy), None, None, _NO_UI, ctypes.byref(out)):
        # Don't include the data in the message; just say which call failed.
        raise OSError(f"DPAPI {func_name} failed (error {ctypes.GetLastError()})")
    try:
        return ctypes.string_at(out.pbData, out.cbData)
    finally:
        kernel32.LocalFree(out.pbData)  # DPAPI allocates the output; we free it.


def save(path, secret: str) -> None:
    Path(path).write_bytes(_call("CryptProtectData", secret.encode("utf-8")))


def load(path) -> str:
    p = Path(path)
    if not p.exists():
        raise FileNotFoundError("No saved Access URL. Run claim_token.py first.")
    return _call("CryptUnprotectData", p.read_bytes()).decode("utf-8")

"""Per-user DPAPI archive. Only names and digests go into receipts."""

import base64
import csv
import ctypes as c
import hashlib
import json
import os
import subprocess as sp
import zlib
from ctypes import wintypes as w
from pathlib import Path

from inventory import ident, read_plain

NAME = "backup-v1.dpapi"
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"


def is_private(dest):
    script = r"""
$ErrorActionPreference='Stop'
$acl=[IO.Directory]::GetAccessControl($env:BRIDGE_NEW_PRIVATE_PATH)
$who=[Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$rules=$acl.GetAccessRules($true,$true,[Security.Principal.SecurityIdentifier])
if(-not $acl.AreAccessRulesProtected -or $rules.Count -ne 1){exit 1}
$r=$rules[0]
if ($r.IdentityReference.Value -ne $who -or $r.AccessControlType -ne 'Allow' -or $r.IsInherited -or
    $r.FileSystemRights -ne 'FullControl' -or [int]$r.InheritanceFlags -ne 3){exit 1}
"""
    return (
        sp.run(
            [
                SYSTEM / "WindowsPowerShell/v1.0/powershell.exe",
                "-NoLogo",
                "-NonInteractive",
                "-NoProfile",
                "-Command",
                script,
            ],
            check=False,
            capture_output=True,
            env=dict(os.environ, BRIDGE_NEW_PRIVATE_PATH=str(dest)),
            timeout=15,
        ).returncode
        == 0
    )


def private_dir(dest):
    ident(dest.parent)
    dest.mkdir(exist_ok=False)
    oid = ident(dest)
    sid = next(
        csv.reader(
            [
                sp.check_output([SYSTEM / "whoami.exe", "/user", "/fo", "csv", "/nh"], timeout=10)
                .decode("ascii", "replace")
                .strip()
            ]
        )
    )[-1]
    if not sid.startswith("S-1-"):
        raise ValueError("unidentified user")
    sp.run(
        [SYSTEM / "icacls.exe", dest, "/inheritance:r", "/grant:r", "*" + sid + ":(OI)(CI)F"],
        check=True,
        capture_output=True,
        timeout=10,
    )
    if ident(dest) != oid or not is_private(dest) or any(dest.iterdir()):
        raise ValueError("new directory not private")
    return oid


class Blob(c.Structure):
    _fields_ = [("size", w.DWORD), ("buf", c.c_void_p)]


def dpapi(payload, protect):
    api = c.WinDLL("crypt32", use_last_error=True)
    free = c.WinDLL("kernel32", use_last_error=True).LocalFree
    free.argtypes = [c.c_void_p]
    free.restype = c.c_void_p
    run = api.CryptProtectData if protect else api.CryptUnprotectData
    run.argtypes = [c.POINTER(Blob), c.c_void_p, c.c_void_p, c.c_void_p, c.c_void_p, w.DWORD, c.POINTER(Blob)]
    run.restype = w.BOOL
    buf = c.create_string_buffer(payload)
    src = Blob(len(payload), c.addressof(buf))
    result = Blob()
    if not run(c.byref(src), None, None, None, None, 1, c.byref(result)):
        raise ValueError("DPAPI failure")
    try:
        return c.string_at(result.buf, result.size)
    finally:
        c.memset(result.buf, 0, result.size)
        free(result.buf)


def encoded(data, convert):
    return json.dumps(
        dict(data, files={k: convert(v) for k, v in data["files"].items()}),
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf8")


def sha(buf):
    return hashlib.sha256(buf).hexdigest()


def fingerprint(data):
    return sha(encoded(data, sha))


def save(dest, data):
    payload = encoded(data, lambda v: base64.b64encode(v).decode("ascii"))
    protected = dpapi(zlib.compress(payload, 3), True)
    oid = private_dir(dest)
    if ident(dest) != oid:
        raise ValueError("directory changed")
    with (dest / NAME).open("xb") as f:
        f.write(protected)
        f.flush()
        os.fsync(f.fileno())
    pin = sha(protected)
    if open_backup(dest, pin) != data:
        raise ValueError("read after write failed")
    return pin


def open_backup(dest, pin):
    ident(dest)
    if not is_private(dest):
        raise ValueError("backup ACL changed")
    wire = read_plain(dest / NAME)
    if sha(wire) != pin:
        raise ValueError("backup digest mismatch")
    data = json.loads(zlib.decompress(dpapi(wire, False)))
    data["files"] = {k: base64.b64decode(v, validate=True) for k, v in data["files"].items()}
    return data

"""MikeTheTech VDD only. Inspection does not request elevation or modify state."""
import ctypes
from pathlib import Path
import re
import subprocess
import sys
import threading

_GATE = threading.Lock()
_ID = re.compile(r"[A-Za-z0-9_\\&.{}-]{1,256}")
_ERRORS = {
    10: "未找到 Root\\MttVDD 虚拟副屏。",
    11: "发现多个同型号设备，请先核对设备管理器。",
    12: "设备身份或硬件 ID 不明确，已停止。",
    13: "虚拟副屏状态异常，请在设备管理器检查设备。",
    14: "设备或状态已变化，请刷新后重试。",
    15: "未能确认设备已切换，请检查设备管理器后再试。",
    16: "未能获得管理员授权，可能已取消。",
    17: "设备操作失败，请在设备管理器核对实际状态。",
}


class Error(Exception):
    pass


# Reuse exactly the same guard in the unprivileged query and elevated operation.
# Do not use a friendly-name fallback or infer 'disabled' from a generic error.
_GUARD = r"""
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$env:PSModulePath=$PSHOME+'\Modules'
function Read-FlowDeckVdd {
    $rows=@(Get-WmiObject -Class Win32_PnPEntity -Filter 'PNPClass=''Display''' -ErrorAction Stop)
    $found=@()
    foreach($row in $rows) {
        if (!$row.HardwareID -or $row.PNPClass -ne 'Display') { exit 12 }
        if ($row.HardwareID -contains 'Root\MttVDD') {
            if ($row.HardwareID -contains 'Root\tdIdd') { exit 12 }
            $found += $row
        }
    }
    if (!$found.Count) { exit 10 }
    if ($found.Count -ne 1) { exit 11 }
    $d=$found[0]
    if (($d.Name,$d.Manufacturer,$d.Service,$d.DeviceID,($d.HardwareID -join ' ') -join ' ') -match 'ToDesk') { exit 12 }
    if ($d.DeviceID -notmatch '\A[A-Za-z0-9_\\&.{}-]{1,256}\z' -or $d.Present -ne $true) { exit 12 }
    if ($d.ConfigManagerErrorCode -eq 22) { $state='Disabled' }
    elseif ($d.ConfigManagerErrorCode -eq 0 -and $d.Status -eq 'OK') { $state='Enabled' }
    else { exit 13 }
    return @{Id=$d.DeviceID; State=$state}
}
"""
_READ = _GUARD + """
$d=Read-FlowDeckVdd
[Console]::WriteLine($d.State+'|'+$d.Id)
"""


def _powershell(script, timeout):
    if sys.platform != "win32":
        raise Error("仅支持 Windows。")
    path = ctypes.create_unicode_buffer(32768)
    if not 0 < ctypes.windll.kernel32.GetSystemDirectoryW(path, len(path)) < len(path):
        raise Error("无法定位 Windows 系统目录。")
    exe = Path(path.value) / "WindowsPowerShell/v1.0/powershell.exe"
    try:
        result = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=exe.parent, shell=False, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Error("等待设备响应超时。请先检查当前状态，不要立即重复操作。") from None
    except OSError:
        raise Error("无法启动系统 Windows PowerShell。") from None
    if result.returncode:
        raise Error(_ERRORS.get(result.returncode, "无法核对虚拟副屏，请查看设备管理器。"))
    return result.stdout.decode("ascii", errors="replace").strip()


def _wmi_state():
    state, sep, device = _powershell(_READ, 25).partition("|")
    if not sep or state not in ("Enabled", "Disabled") or not _ID.fullmatch(device):
        raise Error(_ERRORS[12])
    return state, device


def _select_display(rows):
    matches=[]
    for hardware,device,description,flags,problem in rows:
        ids={h.casefold() for h in hardware}
        if r"root\mttvdd" not in ids:
            continue
        if (not _ID.fullmatch(device) or "todesk" in (description+device).casefold()
                or r"root\tdidd" in ids or any("todesk" in h for h in ids)):
            raise Error(_ERRORS[12])
        if problem==22:  # CM_PROB_DISABLED
            state="Disabled"
        elif problem==0 and flags & 0x8 and not flags & 0x400:  # DN_STARTED, !DN_HAS_PROBLEM
            state="Enabled"
        else:
            raise Error(_ERRORS[13])
        matches.append((state,device))
    if len(matches)!=1:
        raise Error(_ERRORS[11 if matches else 10])
    return matches[0]


def _present_displays():
    """Read only present display adapters. No shell, WMI or elevation."""
    from ctypes import byref, c_uint32 as DWORD, c_void_p as PTR
    from uuid import UUID

    class Device(ctypes.Structure):
        _fields_=[("size",DWORD),("guid",ctypes.c_ubyte*16),("instance",DWORD),("reserved",PTR)]

    display=(ctypes.c_ubyte*16).from_buffer_copy(UUID("4d36e968-e325-11ce-bfc1-08002be10318").bytes_le)
    setup=ctypes.WinDLL("setupapi.dll",use_last_error=True,winmode=0x800)
    cfg=ctypes.WinDLL("cfgmgr32.dll",winmode=0x800)
    setup.SetupDiGetClassDevsW.restype=PTR
    setup.SetupDiGetClassDevsW.argtypes=[PTR,PTR,PTR,DWORD]
    setup.SetupDiEnumDeviceInfo.argtypes=[PTR,DWORD,PTR]
    setup.SetupDiGetDeviceRegistryPropertyW.argtypes=[PTR,PTR,DWORD,PTR,PTR,DWORD,PTR]
    setup.SetupDiGetDeviceInstanceIdW.argtypes=[PTR,PTR,PTR,DWORD,PTR]
    setup.SetupDiDestroyDeviceInfoList.argtypes=[PTR]
    cfg.CM_Get_DevNode_Status.argtypes=[PTR,PTR,DWORD,DWORD]
    handle=setup.SetupDiGetClassDevsW(byref(display),None,None,2)  # DIGCF_PRESENT
    if not handle or handle==PTR(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        info=Device()
        info.size=ctypes.sizeof(info)
        def prop(key,kind=1,optional=False):
            buf=ctypes.create_unicode_buffer(4096)
            actual,length=DWORD(),DWORD()
            if not setup.SetupDiGetDeviceRegistryPropertyW(handle,byref(info),key,
                    byref(actual),buf,ctypes.sizeof(buf),byref(length)):
                if optional and ctypes.get_last_error()==13:  # ERROR_INVALID_DATA, absent property
                    return ""
                raise Error(_ERRORS[12])
            if actual.value!=kind or length.value%2 or length.value>ctypes.sizeof(buf):
                raise Error(_ERRORS[12])
            return buf[:length.value//2].rstrip("\0")
        rows=[]
        index=0
        while setup.SetupDiEnumDeviceInfo(handle,index,byref(info)):
            index+=1
            hardware=prop(1,7).split("\0")  # SPDRP_HARDWAREID, REG_MULTI_SZ
            if not any(h.casefold()==r"root\mttvdd" for h in hardware):
                continue
            device=ctypes.create_unicode_buffer(512)
            if not setup.SetupDiGetDeviceInstanceIdW(handle,byref(info),device,len(device),None):
                raise Error(_ERRORS[12])
            description=" ".join([prop(0),prop(11),prop(12,optional=True),prop(4,optional=True)])
            flags,problem=DWORD(),DWORD()
            if cfg.CM_Get_DevNode_Status(byref(flags),byref(problem),info.instance,0):
                raise Error(_ERRORS[13])
            rows.append((hardware,device.value,description,flags.value,problem.value))
        if ctypes.get_last_error()!=259:  # ERROR_NO_MORE_ITEMS
            raise Error(_ERRORS[12])
        return rows
    finally:
        setup.SetupDiDestroyDeviceInfoList(handle)


def _state():
    if sys.platform!="win32":
        raise Error("仅支持 Windows。")
    try:
        return _select_display(_present_displays())
    except (AttributeError, OSError, ImportError):
        return _wmi_state()


def inspect_device():
    try:
        state, _ = _state()
        return "虚拟副屏驱动已启用" if state == "Enabled" else "虚拟副屏驱动已禁用"
    except Error as err:
        return str(err)


def _elevated(state, device):
    if not _ID.fullmatch(device) or state not in ("Enabled","Disabled"):
        raise Error(_ERRORS[12])
    enable = state == "Disabled"
    verb = "Enable-PnpDevice" if enable else "Disable-PnpDevice"
    expected = "Enabled" if enable else "Disabled"
    # Only the verified, restricted PnP ID and constant operations enter this script.
    # No temp script or execution policy change. Recheck after UAC and before writing.
    body = _GUARD + r"""
try {
    Import-Module ($PSHOME+'\Modules\PnpDevice\PnpDevice.psd1') -ErrorAction Stop
    $d=Read-FlowDeckVdd
    if ($d.Id -ne '@DEVICE@' -or $d.State -ne '@FROM@') { exit 14 }
    @VERB@ -InstanceId $d.Id -Confirm:$false -ErrorAction Stop | Out-Null
    for ($i=0; $i -lt 6; $i++) {
        Start-Sleep -Milliseconds 500
        $after=Read-FlowDeckVdd
        if ($after.Id -ne $d.Id) { exit 14 }
        if ($after.State -eq '@TO@') { exit 0 }
    }
    exit 15
} catch { exit 17 }
"""
    body = body.replace("@DEVICE@",device).replace("@FROM@",state).replace("@VERB@",verb).replace("@TO@",expected)
    child = "-NoProfile -NonInteractive -WindowStyle Hidden -Command " + body
    return r"""
$ErrorActionPreference='Stop'
$env:PSModulePath=$PSHOME+'\Modules'
try {
    $argsForVdd='""" + child.replace("'", "''") + r"""'
    $p=Start-Process -FilePath ($PSHOME+'\powershell.exe') -WorkingDirectory $PSHOME -WindowStyle Hidden -Verb RunAs -Wait -PassThru -ArgumentList $argsForVdd
    exit $p.ExitCode
} catch { exit 16 }
"""


def toggle():
    """Only call on an explicit user action. Do not retry failures automatically."""
    if not _GATE.acquire(blocking=False):
        raise Error("已有虚拟副屏操作正在进行。")
    try:
        state, device = _state()
        _powershell(_elevated(state, device), 120)
        expected = "Disabled" if state == "Enabled" else "Enabled"
        final, matched = _state()
        if matched.casefold() != device.casefold() or final != expected:
            raise Error(_ERRORS[15])
        return "虚拟副屏驱动已启用" if final == "Enabled" else "虚拟副屏驱动已禁用"
    finally:
        _GATE.release()

"""Windows 原生研究工具；消息回执不代表业务解析、编译或生产成功。

所有消息操作必须绑定 expected_pid。窗口枚举只读取指定 PID；文本有长度和时间上限。
"""
from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import os
import time

if os.name != 'nt':
    raise OSError('此模块仅支持 Windows')

UINT_PTR = C.c_size_t
LONG_PTR = C.c_ssize_t
LRESULT = LONG_PTR
ENUMPROC = C.WINFUNCTYPE(W.BOOL, W.HWND, LONG_PTR)
user32 = C.WinDLL('user32', use_last_error=True)
kernel32 = C.WinDLL('kernel32', use_last_error=True)

def _declare(dll, name, restype, *args):
    fn = getattr(dll, name)
    fn.argtypes = list(args)
    fn.restype = restype
    return fn

_declare(user32,'IsWindow',W.BOOL,W.HWND)
_declare(user32,'GetWindowThreadProcessId',W.DWORD,W.HWND,C.POINTER(W.DWORD))
_declare(user32,'EnumWindows',W.BOOL,ENUMPROC,LONG_PTR)
_declare(user32,'EnumChildWindows',W.BOOL,W.HWND,ENUMPROC,LONG_PTR)
_declare(user32,'GetParent',W.HWND,W.HWND)
_declare(user32,'GetWindow',W.HWND,W.HWND,W.UINT)
_declare(user32,'GetClassNameW',C.c_int,W.HWND,W.LPWSTR,C.c_int)
_declare(user32,'GetDlgCtrlID',C.c_int,W.HWND)
_declare(user32,'IsWindowVisible',W.BOOL,W.HWND)
_declare(user32,'IsWindowEnabled',W.BOOL,W.HWND)
_declare(user32,'GetWindowRect',W.BOOL,W.HWND,C.POINTER(W.RECT))
_declare(user32,'SendMessageTimeoutW',LRESULT,W.HWND,W.UINT,UINT_PTR,LONG_PTR,W.UINT,W.UINT,C.POINTER(UINT_PTR))
_declare(user32,'PostMessageW',W.BOOL,W.HWND,W.UINT,UINT_PTR,LONG_PTR)
_declare(kernel32,'OpenProcess',W.HANDLE,W.DWORD,W.BOOL,W.DWORD)
_declare(kernel32,'QueryFullProcessImageNameW',W.BOOL,W.HANDLE,W.DWORD,W.LPWSTR,C.POINTER(W.DWORD))
_declare(kernel32,'CloseHandle',W.BOOL,W.HANDLE)

class InvalidWindowError(ValueError):
    """句柄无效，或已在验证期间销毁。"""
class TargetMismatchError(ValueError):
    """句柄所属进程不匹配。"""
class MessageError(OSError):
    """有界窗口消息未完成；result 保留结构化结果。"""
    def __init__(self, result):
        self.result=result
        super().__init__(result['error'],result['status'])

class OperationTimeoutError(TimeoutError):
    """整轮预算已耗尽；没有完整结果，调用者不得使用部分窗口清单。"""

class _Budget:
    def __init__(self,timeout_ms,deadline=None):
        if not isinstance(timeout_ms,int) or not 1 <= timeout_ms <= 60000:
            raise ValueError('timeout_ms 必须在 1..60000')
        local=time.monotonic()+timeout_ms/1000
        self.deadline=min(local,deadline) if deadline is not None else local
    def remaining(self):
        left=self.deadline-time.monotonic()
        if left<=0:
            raise OperationTimeoutError('整轮窗口/文本读取预算耗尽；结果不完整')
        return max(1,int(left*1000))

def _target(hwnd: int, expected_pid: int) -> int:
    if not isinstance(expected_pid,int) or expected_pid <= 0:
        raise ValueError('expected_pid 必须为正整数')
    if not isinstance(hwnd,int) or not 0 < hwnd < (1 << (C.sizeof(C.c_void_p)*8)) or not user32.IsWindow(hwnd):
        raise InvalidWindowError(f'无效窗口句柄 {hwnd!r}')
    pid=W.DWORD()
    if not user32.GetWindowThreadProcessId(hwnd,C.byref(pid)):
        raise InvalidWindowError(f'窗口已销毁 {hwnd!r}')
    if pid.value != expected_pid:
        raise TargetMismatchError(f'窗口 PID {pid.value} 与 expected_pid {expected_pid} 不匹配')
    return pid.value

def send_timeout(hwnd: int, msg: int, wparam: int=0, lparam: int=0, *, expected_pid: int, timeout_ms: int=1000) -> dict:
    """仅调用一次。status 为 completed / timeout / api_error；不自动重试。"""
    _target(hwnd,expected_pid)
    if not isinstance(timeout_ms,int) or not 1 <= timeout_ms <= 60000:
        raise ValueError('timeout_ms 必须在 1..60000')
    if msg not in (0x000C, 0x000D, 0x000E, 0x00B0, 0x00F0, 0x0147):
        raise ValueError('此接口只支持普通控件的文本和选择状态')
    # 显式限制整数，避免 ctypes 静默截断跨位数的句柄或指针。
    bits=C.sizeof(C.c_void_p)*8
    if not 0 <= wparam < 1 << bits:
        raise ValueError('wparam 超出 UINT_PTR')
    if not -(1 << (bits-1)) <= lparam < 1 << bits:
        raise ValueError('lparam 超出指针宽度')
    result=UINT_PTR()
    C.set_last_error(0)
    ok=user32.SendMessageTimeoutW(hwnd,msg,wparam,lparam,0x23,timeout_ms,C.byref(result))
    error=0 if ok else C.get_last_error()
    return {'status':'completed' if ok else ('timeout' if error==1460 else 'api_error'),
            'lresult':LONG_PTR(result.value).value if ok else None,'error':error}

def _completed(result):
    if result['status'] != 'completed':
        raise MessageError(result)
    return result['lresult']

def get_text(hwnd: int, *, expected_pid: int, timeout_ms: int=500, max_chars: int=65535, deadline: float | None=None) -> str:
    budget=_Budget(timeout_ms,deadline)
    if not isinstance(max_chars,int) or not 1 <= max_chars <= 1048576:
        raise ValueError('max_chars 超出允许范围')
    length=_completed(send_timeout(hwnd,0x000E,expected_pid=expected_pid,timeout_ms=budget.remaining()))
    if length < 0 or length > max_chars:
        raise ValueError('窗口文本长度超出读取上限')
    buf=C.create_unicode_buffer(length+1)
    copied=_completed(send_timeout(hwnd,0x000D,length+1,C.addressof(buf),expected_pid=expected_pid,timeout_ms=budget.remaining()))
    budget.remaining()
    if copied < 0 or copied > length:
        raise ValueError('窗口返回文本长度异常')
    return buf[:copied]

def get_process_image(pid: int) -> str:
    if not isinstance(pid,int) or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError('pid 超出 DWORD')
    handle=kernel32.OpenProcess(0x1000,False,pid)
    if not handle:
        raise C.WinError(C.get_last_error())
    try:
        size=W.DWORD(32768)
        buf=C.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle,0,buf,C.byref(size)):
            raise C.WinError(C.get_last_error())
        return buf.value
    finally:
        kernel32.CloseHandle(handle)

def enumerate_windows(pid: int, *, timeout_ms: int=250, deadline: float | None=None) -> list[dict]:
    """timeout_ms是整轮总预算；耗尽抛OperationTimeoutError，绝不返回半清单。"""
    budget=_Budget(timeout_ms,deadline)
    if not isinstance(pid,int) or not 0 < pid <= 0xFFFFFFFF:
        raise ValueError('pid 超出 DWORD')
    handles=[]
    seen=set()
    def collect(hwnd,_):
        if time.monotonic()>=budget.deadline:
            return False
        p=W.DWORD()
        user32.GetWindowThreadProcessId(hwnd,C.byref(p))
        if p.value==pid and hwnd not in seen:
            seen.add(hwnd)
            handles.append(hwnd)
        return True
    cb=ENUMPROC(collect)
    top=[]
    def root(hwnd,_):
        if collect(hwnd,0) is False:
            return False
        if hwnd in seen:
            top.append(hwnd)
        return True
    enumerated=user32.EnumWindows(ENUMPROC(root),0)
    budget.remaining()
    if not enumerated:
        raise C.WinError(C.get_last_error())
    for hwnd in top:
        budget.remaining()
        user32.EnumChildWindows(hwnd,cb,0)
        budget.remaining()
    rows=[]
    for hwnd in handles:
        budget.remaining()
        try:
            _target(hwnd,pid)
            name=C.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd,name,len(name))
            rect=W.RECT()
            rect_ok=user32.GetWindowRect(hwnd,C.byref(rect))
            row={'hwnd':hwnd,'pid':pid,'parent':user32.GetParent(hwnd) or 0,
                 'owner':user32.GetWindow(hwnd,4) or 0,'class_name':name.value,
                 'control_id':user32.GetDlgCtrlID(hwnd),'visible':bool(user32.IsWindowVisible(hwnd)),
                 'enabled':bool(user32.IsWindowEnabled(hwnd)),
                 'rect':[rect.left,rect.top,rect.right,rect.bottom] if rect_ok else None}
            try:
                row['text']=get_text(hwnd,expected_pid=pid,timeout_ms=budget.remaining(),deadline=budget.deadline)
            except (MessageError,ValueError) as exc:
                if isinstance(exc,MessageError) and exc.result.get('status')=='timeout':
                    raise OperationTimeoutError('窗口文本等待耗尽整轮预算；不返回半清单') from exc
                budget.remaining()
                row['text']=None
                row['text_error']=str(exc)
            rows.append(row)
        except InvalidWindowError:
            continue
    budget.remaining()
    return rows

def post_message(hwnd: int, msg: int, wparam: int=0, lparam: int=0, *, expected_pid: int) -> dict:
    """仅投递整数参数；posted 不保证接收方处理。禁止异步标准指针消息。"""
    _target(hwnd,expected_pid)
    bits=C.sizeof(C.c_void_p)*8
    if not 0 <= msg <= 0xFFFFFFFF or not 0 <= wparam < 1 << bits or not -(1 << (bits-1)) <= lparam < 1 << bits:
        raise ValueError('消息参数超出原生宽度')
    if msg != 0x0111 or wparam not in (1,3173):
        raise ValueError('仅支持另存与确认按钮的 WM_COMMAND')
    _target(lparam,expected_pid)
    C.set_last_error(0)
    ok=user32.PostMessageW(hwnd,msg,wparam,lparam)
    return {'status':'posted' if ok else 'api_error','error':0 if ok else C.get_last_error()}

def set_text(hwnd: int, text: str, *, expected_pid: int, timeout_ms: int=1000, max_chars: int=65535) -> dict:
    if not isinstance(text,str) or '\0' in text:
        raise ValueError('text 必须为不含 NUL 的字符串')
    # WM_SETTEXT 的单位是 UTF-16 WCHAR。
    if not isinstance(max_chars,int) or not 1 <= max_chars <= 1048576 or len(text.encode('utf-16-le'))//2 > max_chars:
        raise ValueError('text 超出设置上限')
    buf=C.create_unicode_buffer(text)
    return send_timeout(hwnd,0x000C,0,C.addressof(buf),expected_pid=expected_pid,timeout_ms=timeout_ms)

def inspect_control(hwnd: int, *, expected_pid: int, timeout_ms: int=500, read_selection: bool=True, deadline: float | None=None) -> dict:
    budget=_Budget(timeout_ms,deadline)
    _target(hwnd,expected_pid)
    name=C.create_unicode_buffer(256)
    if not user32.GetClassNameW(hwnd,name,len(name)):
        raise C.WinError(C.get_last_error())
    result={'hwnd':hwnd,'pid':expected_pid,'class_name':name.value,
            'text':get_text(hwnd,expected_pid=expected_pid,timeout_ms=budget.remaining(),deadline=budget.deadline)}
    kind=name.value.casefold()
    if kind=='button':
        result['check_state']=_completed(send_timeout(hwnd,0xF0,expected_pid=expected_pid,timeout_ms=budget.remaining()))
    elif kind=='combobox' and read_selection:
        result['selection_index']=_completed(send_timeout(hwnd,0x147,expected_pid=expected_pid,timeout_ms=budget.remaining()))
    elif kind=='edit' and read_selection:
        packed=_completed(send_timeout(hwnd,0xB0,expected_pid=expected_pid,timeout_ms=budget.remaining()))
        result['selection']=None if packed & 0xFFFFFFFF==0xFFFFFFFF else [packed & 0xFFFF,(packed >> 16) & 0xFFFF]
        result['selection_overflow']=result['selection'] is None
    budget.remaining()
    return result

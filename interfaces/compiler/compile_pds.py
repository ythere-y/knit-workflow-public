"""用本机恒强 Compile.dll 的 CP_3 编译实验副本。由独立的 64 位 Python 进程运行。"""
import argparse
import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys


EXPECTED_SHA256 = "f29fcb8e05888685d5ebc98df88c003c29c06a506ae938b858dac989e73df3a0"


class GdiStartupInput(C.Structure):
    _fields_ = [
        ("version", W.UINT),
        ("callback", C.c_void_p),
        ("suppress_thread", W.BOOL),
        ("suppress_codecs", W.BOOL),
    ]


def compile_copy(install, source, output_dir):
    if os.name != "nt" or C.sizeof(C.c_void_p) != 8:
        raise ValueError("需要 Windows x64 和 64 位 Python")
    dll_file = (install / "Compile.dll").resolve(strict=True)
    if hashlib.sha256(dll_file.read_bytes()).hexdigest() != EXPECTED_SHA256:
        raise ValueError("Compile.dll 版本与已验证的实验版本不同")
    source = source.resolve(strict=True)
    if not source.is_file() or source.suffix.lower() != ".pds":
        raise ValueError("输入应为现有 PDS 文件")
    work = output_dir.resolve()
    work.mkdir(exist_ok=False)
    staged = work / source.name
    shutil.copyfile(source, staged)
    for suffix in (".CXC", ".COP"):
        companion = source.with_suffix(suffix)
        if companion.is_file():
            shutil.copyfile(companion, work / companion.name)

    # 厂商编译器在当前目录中生成配套文件。
    os.chdir(work)
    with os.add_dll_directory(str(dll_file.parent)):
        gdip = C.WinDLL("gdiplus", winmode=0x800)  # LOAD_LIBRARY_SEARCH_SYSTEM32
        gdip.GdiplusStartup.argtypes = [C.POINTER(C.c_size_t), C.POINTER(GdiStartupInput), C.c_void_p]
        gdip.GdiplusStartup.restype = C.c_int
        gdip.GdiplusShutdown.argtypes = [C.c_size_t]
        gdip.GdiplusShutdown.restype = None
        token = C.c_size_t()
        config = GdiStartupInput(1, None, False, False)
        status = gdip.GdiplusStartup(C.byref(token), C.byref(config), None)
        if status:
            raise OSError(f"GdiplusStartup 返回 {status}")
        try:
            dll = C.WinDLL(str(dll_file))
            cp3 = dll.CP_3
            cp3.argtypes = [W.LPCWSTR]
            cp3.restype = C.c_int
            returned = cp3(str(staged))
        finally:
            gdip.GdiplusShutdown(token)
    hcd = staged.with_suffix(".HCD")
    return {"return_value": returned, "hcd_bytes": hcd.stat().st_size if hcd.is_file() else 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", type=Path, required=True, help="包含 Compile.dll 的恒强安装目录")
    parser.add_argument("--out", type=Path, required=True, help="本次实验要创建的新目录")
    parser.add_argument("pds", type=Path)
    args = parser.parse_args()
    try:
        result = compile_copy(args.install, args.pds, args.out)
    except (OSError, ValueError, AttributeError) as exc:
        parser.exit(2, f"{exc}\n")
    print(json.dumps(result))
    return 0 if result["return_value"] == 1 and result["hcd_bytes"] > 0 else 1


if __name__ == "__main__":
    sys.exit(main())

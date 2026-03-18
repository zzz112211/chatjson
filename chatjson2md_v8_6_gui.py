import tkinter as tk
from tkinter import filedialog, messagebox
import traceback
import sys, os
import subprocess
import importlib.util
from pathlib import Path
import uuid
from urllib.parse import urlparse, unquote

if sys.platform.startswith("win"):
    import ctypes

    class GUID(ctypes.Structure):
        _fields_ = [
            ("Data1", ctypes.c_uint32),
            ("Data2", ctypes.c_uint16),
            ("Data3", ctypes.c_uint16),
            ("Data4", ctypes.c_uint8 * 8),
        ]


    class VARIANT_UNION(ctypes.Union):
        _fields_ = [
            ("llVal", ctypes.c_longlong),
            ("lVal", ctypes.c_long),
            ("bVal", ctypes.c_byte),
            ("iVal", ctypes.c_short),
            ("fltVal", ctypes.c_float),
            ("dblVal", ctypes.c_double),
            ("boolVal", ctypes.c_short),
            ("scode", ctypes.c_long),
            ("cyVal", ctypes.c_longlong),
            ("date", ctypes.c_double),
            ("bstrVal", ctypes.c_void_p),
            ("punkVal", ctypes.c_void_p),
            ("pdispVal", ctypes.c_void_p),
            ("parray", ctypes.c_void_p),
            ("pbVal", ctypes.POINTER(ctypes.c_byte)),
            ("piVal", ctypes.POINTER(ctypes.c_short)),
            ("plVal", ctypes.POINTER(ctypes.c_long)),
            ("pllVal", ctypes.POINTER(ctypes.c_longlong)),
            ("pboolVal", ctypes.POINTER(ctypes.c_short)),
            ("pscode", ctypes.POINTER(ctypes.c_long)),
            ("pvarVal", ctypes.c_void_p),
            ("byref", ctypes.c_void_p),
            ("cVal", ctypes.c_char),
            ("uiVal", ctypes.c_ushort),
            ("ulVal", ctypes.c_ulong),
            ("ullVal", ctypes.c_ulonglong),
            ("intVal", ctypes.c_int),
            ("uintVal", ctypes.c_uint),
        ]


    class VARIANT(ctypes.Structure):
        _anonymous_ = ("value",)
        _fields_ = [
            ("vt", ctypes.c_ushort),
            ("wReserved1", ctypes.c_ushort),
            ("wReserved2", ctypes.c_ushort),
            ("wReserved3", ctypes.c_ushort),
            ("value", VARIANT_UNION),
        ]


    class DISPPARAMS(ctypes.Structure):
        _fields_ = [
            ("rgvarg", ctypes.POINTER(VARIANT)),
            ("rgdispidNamedArgs", ctypes.POINTER(ctypes.c_long)),
            ("cArgs", ctypes.c_uint),
            ("cNamedArgs", ctypes.c_uint),
        ]


    class EXCEPINFO(ctypes.Structure):
        _fields_ = [
            ("wCode", ctypes.c_ushort),
            ("wReserved", ctypes.c_ushort),
            ("bstrSource", ctypes.c_void_p),
            ("bstrDescription", ctypes.c_void_p),
            ("bstrHelpFile", ctypes.c_void_p),
            ("dwHelpContext", ctypes.c_ulong),
            ("pvReserved", ctypes.c_void_p),
            ("pfnDeferredFillIn", ctypes.c_void_p),
            ("scode", ctypes.c_long),
        ]


    class _COMObject(ctypes.Structure):
        _fields_ = [("lpVtbl", ctypes.POINTER(ctypes.c_void_p))]


    def _guid_from_string(value: str) -> GUID:
        u = uuid.UUID(value)
        data = u.bytes_le
        guid = GUID()
        guid.Data1 = int.from_bytes(data[0:4], "little")
        guid.Data2 = int.from_bytes(data[4:6], "little")
        guid.Data3 = int.from_bytes(data[6:8], "little")
        for i in range(8):
            guid.Data4[i] = data[8 + i]
        return guid


    _IID_NULL = GUID()
    _CLSID_SHELL_WINDOWS = _guid_from_string("9BA05972-F6A8-11CF-A442-00A0C90A8F39")
    _IID_ISHELLWINDOWS = _guid_from_string("85CB6900-4D95-11CF-960C-0080C7F4EE85")

    _DISPATCH_METHOD = 0x1
    _DISPATCH_PROPERTYGET = 0x2

    _VT_EMPTY = 0
    _VT_I4 = 3
    _VT_BSTR = 8
    _VT_DISPATCH = 9
    _VT_I8 = 20

    _CLSCTX_SERVER = 5
    _COINIT_APARTMENTTHREADED = 0x2
    _RPC_E_CHANGED_MODE = 0x80010106

    _SW_SHOW = 5
    _SW_RESTORE = 9

    _ole32 = ctypes.OleDLL("ole32")
    _oleaut32 = ctypes.OleDLL("oleaut32")
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.IsWindowVisible.argtypes = [ctypes.c_void_p]
    _user32.IsWindowVisible.restype = ctypes.c_bool
    _user32.IsIconic.argtypes = [ctypes.c_void_p]
    _user32.IsIconic.restype = ctypes.c_bool
    _user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
    _user32.ShowWindow.restype = ctypes.c_bool
    _user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
    _user32.SetForegroundWindow.restype = ctypes.c_bool

    _oleaut32.VariantInit.argtypes = [ctypes.POINTER(VARIANT)]
    _oleaut32.VariantInit.restype = None
    _oleaut32.VariantClear.argtypes = [ctypes.POINTER(VARIANT)]
    _oleaut32.VariantClear.restype = ctypes.c_long


    def _com_get_vtable_func(ptr: ctypes.c_void_p, index: int, restype, *argtypes):
        obj = ctypes.cast(ptr, ctypes.POINTER(_COMObject)).contents
        func_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
        return func_type(obj.lpVtbl[index])


    def _dispatch_get_dispid(dispatch: ctypes.c_void_p, name: str):
        names = (ctypes.c_wchar_p * 1)(name)
        dispid = (ctypes.c_long * 1)()
        func = _com_get_vtable_func(
            dispatch,
            5,
            ctypes.c_long,
            ctypes.POINTER(GUID),
            ctypes.POINTER(ctypes.c_wchar_p),
            ctypes.c_uint,
            ctypes.c_uint,
            ctypes.POINTER(ctypes.c_long),
        )
        hr = func(dispatch, ctypes.byref(_IID_NULL), names, 1, 0, dispid)
        if hr < 0:
            raise OSError(hr, "GetIDsOfNames failed")
        return dispid[0]


    def _dispatch_invoke(dispatch: ctypes.c_void_p, dispid: int, flags: int, args=None):
        if args is None:
            args = []
        disp_params = DISPPARAMS()
        arg_array = None
        if args:
            arg_array = (VARIANT * len(args))()
            for idx, value in enumerate(reversed(args)):
                _oleaut32.VariantInit(ctypes.byref(arg_array[idx]))
                if isinstance(value, int):
                    arg_array[idx].vt = _VT_I4
                    arg_array[idx].lVal = int(value)
                else:
                    raise TypeError("Unsupported argument type for dispatch call")
            disp_params.cArgs = len(args)
            disp_params.rgvarg = ctypes.cast(arg_array, ctypes.POINTER(VARIANT))
        invoke = _com_get_vtable_func(
            dispatch,
            6,
            ctypes.c_long,
            ctypes.c_long,
            ctypes.POINTER(GUID),
            ctypes.c_uint,
            ctypes.c_ushort,
            ctypes.POINTER(DISPPARAMS),
            ctypes.POINTER(VARIANT),
            ctypes.POINTER(EXCEPINFO),
            ctypes.POINTER(ctypes.c_uint),
        )
        result = VARIANT()
        _oleaut32.VariantInit(ctypes.byref(result))
        try:
            hr = invoke(
                dispatch,
                dispid,
                ctypes.byref(_IID_NULL),
                0,
                flags,
                ctypes.byref(disp_params),
                ctypes.byref(result),
                None,
                None,
            )
            if hr < 0:
                _oleaut32.VariantClear(ctypes.byref(result))
                raise OSError(hr, "Invoke failed")
            return result
        finally:
            if arg_array is not None:
                for idx in range(len(args)):
                    _oleaut32.VariantClear(ctypes.byref(arg_array[idx]))


    def _dispatch_get_property(dispatch: ctypes.c_void_p, name: str):
        dispid = _dispatch_get_dispid(dispatch, name)
        result = _dispatch_invoke(dispatch, dispid, _DISPATCH_PROPERTYGET)
        try:
            if result.vt == _VT_BSTR and result.bstrVal:
                value = ctypes.wstring_at(result.bstrVal)
            elif result.vt == _VT_DISPATCH:
                value = ctypes.c_void_p(result.pdispVal)
            elif result.vt == _VT_I4:
                value = int(result.lVal)
            elif result.vt == _VT_I8:
                value = int(result.llVal)
            else:
                value = None
            return value
        finally:
            _oleaut32.VariantClear(ctypes.byref(result))


    def _dispatch_call_method(dispatch: ctypes.c_void_p, name: str, *args):
        dispid = _dispatch_get_dispid(dispatch, name)
        result = _dispatch_invoke(dispatch, dispid, _DISPATCH_METHOD, list(args))
        return result


    def _co_init():
        hr = _ole32.CoInitializeEx(None, _COINIT_APARTMENTTHREADED)
        return hr


    def _co_uninit(hr):
        if hr in (0, 1):
            _ole32.CoUninitialize()


    def _enumerate_explorer_windows():
        init_hr = _co_init()
        if init_hr == _RPC_E_CHANGED_MODE:
            init_hr = None
        elif init_hr not in (0, 1):
            return []
        shell_windows = ctypes.c_void_p()
        try:
            hr = _ole32.CoCreateInstance(
                ctypes.byref(_CLSID_SHELL_WINDOWS),
                None,
                _CLSCTX_SERVER,
                ctypes.byref(_IID_ISHELLWINDOWS),
                ctypes.byref(shell_windows),
            )
            if hr < 0:
                return []

            get_count = _com_get_vtable_func(
                shell_windows,
                7,
                ctypes.c_long,
                ctypes.POINTER(ctypes.c_long),
            )
            count = ctypes.c_long()
            if get_count(shell_windows, ctypes.byref(count)) < 0 or count.value <= 0:
                return []

            windows = []
            for idx in range(count.value):
                try:
                    item_result = _dispatch_call_method(shell_windows, "Item", idx)
                except OSError:
                    continue

                try:
                    if item_result.vt != _VT_DISPATCH or not item_result.pdispVal:
                        continue
                    window_disp = ctypes.c_void_p(item_result.pdispVal)
                    # AddRef before clearing result to keep pointer alive.
                    add_ref = _com_get_vtable_func(window_disp, 1, ctypes.c_ulong)
                    add_ref(window_disp)
                finally:
                    _oleaut32.VariantClear(ctypes.byref(item_result))

                try:
                    url = _dispatch_get_property(window_disp, "LocationURL")
                    hwnd_value = _dispatch_get_property(window_disp, "HWND")
                except OSError:
                    release = _com_get_vtable_func(window_disp, 2, ctypes.c_ulong)
                    release(window_disp)
                    continue

                release = _com_get_vtable_func(window_disp, 2, ctypes.c_ulong)
                release(window_disp)

                if not hwnd_value:
                    continue
                hwnd = ctypes.c_void_p(hwnd_value)

                if not url:
                    continue
                parsed = urlparse(url)
                if parsed.scheme.lower() != "file":
                    continue
                raw_path = unquote(parsed.path or "")
                if parsed.netloc:
                    raw_path = f"//{parsed.netloc}{raw_path}"
                elif raw_path.startswith("/") and len(raw_path) > 2 and raw_path[2] == ":":
                    raw_path = raw_path[1:]
                if not raw_path:
                    continue
                windows.append((hwnd, raw_path))

            return windows
        finally:
            if shell_windows:
                release = _com_get_vtable_func(shell_windows, 2, ctypes.c_ulong)
                release(shell_windows)
            if init_hr in (0, 1):
                _co_uninit(init_hr)


    def _normalize_win_path(path: Path) -> str:
        return os.path.normcase(os.path.normpath(str(path)))


    def _find_explorer_window(path: Path):
        norm_target = _normalize_win_path(path)
        try:
            windows = _enumerate_explorer_windows()
        except Exception:
            return None

        for hwnd, raw_path in windows:
            try:
                norm_current = _normalize_win_path(Path(raw_path))
            except Exception:
                continue
            if norm_current == norm_target:
                is_visible = bool(_user32.IsWindowVisible(hwnd))
                is_minimized = bool(_user32.IsIconic(hwnd))
                return hwnd, is_visible, is_minimized
        return None


    def _focus_window(hwnd, restore: bool):
        if not isinstance(hwnd, ctypes.c_void_p):
            hwnd = ctypes.c_void_p(int(hwnd))
        if restore:
            _user32.ShowWindow(hwnd, _SW_RESTORE)
        else:
            _user32.ShowWindow(hwnd, _SW_SHOW)
        _user32.SetForegroundWindow(hwnd)

# ========== 全局异常钩子：即使 --noconsole 也能记录并弹窗 ==========
def _excepthook(exc_type, exc, tb):
    try:
        out_path = Path.home() / "Desktop" / "chatjson_md_output"
        out_path.mkdir(parents=True, exist_ok=True)
        log = out_path / "chatjson2md_error.log"
        log.write_text("".join(traceback.format_exception(exc_type, exc, tb)), encoding="utf-8")
        try:
            _tmp = tk._default_root
            if _tmp is None:
                _tmp = tk.Tk()
                _tmp.withdraw()
                messagebox.showerror("启动失败", f"{exc}\n\n详情见：{log}")
                _tmp.destroy()
            else:
                messagebox.showerror("启动失败", f"{exc}\n\n详情见：{log}")
        except Exception:
            pass
    finally:
        print("".join(traceback.format_exception(exc_type, exc, tb)), file=sys.stderr)

sys.excepthook = _excepthook


# ========== 延迟导入后端，确保即使后端语法错误也能弹窗/写日志 ==========
_BACKEND = {"ok": False, "err": None}
def _ensure_backend():
    if _BACKEND["ok"]:
        return True
    try:
        global convert_one_json, convert_recursive
        from chatjson2md_v8_6_patched import convert_one_json, convert_recursive
        _BACKEND["ok"] = True
        return True
    except Exception:
        pass

    # —— 若直接导入失败，在 PyInstaller 单文件模式中回退到显式加载 ——
    try:
        meipass = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
        candidate = meipass / "chatjson2md_v8_6_patched.py"
        if candidate.exists():
            spec = importlib.util.spec_from_file_location(
                "chatjson2md_v8_6_patched", candidate
            )
            if spec and spec.loader:
                module = importlib.util.module_from_spec(spec)
                sys.modules.setdefault("chatjson2md_v8_6_patched", module)
                spec.loader.exec_module(module)  # type: ignore[attr-defined]
                convert_one_json = getattr(module, "convert_one_json")
                convert_recursive = getattr(module, "convert_recursive")
                _BACKEND["ok"] = True
                return True
    except Exception as e:
        _BACKEND["err"] = e
    else:
        _BACKEND["err"] = ImportError("未能找到 chatjson2md_v8_6_patched 模块")

    if not _BACKEND["ok"]:
        try:
            out_path = Path.home() / "Desktop" / "chatjson_md_output"
            out_path.mkdir(parents=True, exist_ok=True)
            log = out_path / "chatjson2md_error.log"
            err = _BACKEND["err"]
            log.write_text(
                "\n".join(
                    traceback.format_exception(
                        type(err), err, getattr(err, "__traceback__", None)
                    )
                ),
                encoding="utf-8",
            )
            r = tk.Tk(); r.withdraw()
            messagebox.showerror("后端加载失败", f"{_BACKEND['err']}\n\n详情见：{log}")
            r.destroy()
        except Exception:
            pass
        return False


# ========== 小工具：打开文件夹并聚焦单个窗口 ==========
_OPENED_NON_WIN_DIRS = set()


def _get_desktop_directory() -> Path:
    if sys.platform.startswith("win"):
        user_profile = os.environ.get("USERPROFILE")
        if user_profile:
            candidate = Path(user_profile) / "Desktop"
            try:
                return candidate.resolve()
            except Exception:
                pass
    try:
        return (Path.home() / "Desktop").resolve()
    except Exception:
        return Path.home() / "Desktop"


def _is_desktop_directory(path: Path) -> bool:
    try:
        return path.resolve() == _get_desktop_directory()
    except Exception:
        return False


def _determine_directory_action(window_found: bool, is_visible: bool, is_minimized: bool) -> str:
    """Return how to handle the output directory window.

    Args:
        window_found: Whether an Explorer/Finder window for the directory exists.
        is_visible: Whether the window is already visible to the user.
        is_minimized: Whether the window exists but is minimized/hidden.

    Returns:
        One of "open", "focus", or "restore" to describe the desired action.
    """

    if not window_found:
        return "open"
    if is_minimized:
        return "restore"
    if is_visible:
        return "focus"
    return "open"


def _open_folder_cross_platform(path: Path) -> None:
    try:
        if hasattr(os, "startfile"):
            os.startfile(str(path))
        elif sys.platform.startswith("darwin"):
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception:
        pass


def _focus_or_open_directory(path: Path) -> None:
    target = Path(path).resolve()
    if sys.platform.startswith("win"):
        info = None
        try:
            info = _find_explorer_window(target)
        except Exception:
            info = None

        if info:
            hwnd, is_visible, is_minimized = info
            action = _determine_directory_action(True, is_visible, is_minimized)
            if action in ("focus", "restore"):
                try:
                    _focus_window(hwnd, action == "restore")
                    return
                except Exception:
                    pass

        _open_folder_cross_platform(target)
        return

    norm = str(target)
    if norm not in _OPENED_NON_WIN_DIRS:
        _open_folder_cross_platform(target)
        _OPENED_NON_WIN_DIRS.add(norm)


def run_single(out_dir, o):
    if not _ensure_backend():
        return
    p = filedialog.askopenfilename(title="选择一个 JSON 聊天文件", filetypes=[("JSON files","*.json")])
    if not p:
        return
    out_path = Path(out_dir or (Path.home()/ "Desktop" / "chatjson_md_output"))
    out_path.mkdir(parents=True, exist_ok=True)
    try:
        md = convert_one_json(Path(p), out_path, **o)
        messagebox.showinfo("完成", f"已转换：\n{md}")
        if not _is_desktop_directory(out_path):
            _focus_or_open_directory(out_path)
    except Exception as e:
        log = out_path / "chatjson2md_error.log"
        try:
            log.write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        messagebox.showerror("错误", f"转换失败：{e}\n\n已尝试写入日志：{log}")


def run_batch(out_dir, o):
    if not _ensure_backend():
        return
    d = filedialog.askdirectory(title="选择一个包含 JSON 的文件夹（递归转换）")
    if not d:
        return
    out_path = Path(out_dir or (Path.home()/ "Desktop" / "chatjson_md_output"))
    out_path.mkdir(parents=True, exist_ok=True)
    try:
        outs = convert_recursive(Path(d), out_path, **o)
        messagebox.showinfo("完成", f"共转换 {len(outs)} 个文件。\n输出目录：{out_path}")
        if not _is_desktop_directory(out_path):
            _focus_or_open_directory(out_path)
    except Exception as e:
        log = out_path / "chatjson2md_error.log"
        try:
            log.write_text(traceback.format_exc(), encoding="utf-8")
        except Exception:
            pass
        messagebox.showerror("错误", f"批量转换失败：{e}\n\n已尝试写入日志：{log}")


def main():
    _ensure_backend()
    root = tk.Tk()
    root.title("ChatJSON → Markdown v8.6 GUI")

    # ===== 尺寸/位置工具：支持“居中”或“保持当前位置”两种锚点 =====
    def _apply_geometry(need_w: int, need_h: int, anchor: str = "topleft"):
        # 当前窗口左上角坐标
        cur_x, cur_y = root.winfo_x(), root.winfo_y()
        scr_w, scr_h = root.winfo_screenwidth(), root.winfo_screenheight()

        if anchor == "center":
            x = max(0, (scr_w - need_w) // 2)
            y = max(0, (scr_h - need_h) // 3)
        else:  # "topleft"：尽量保持当前位置不动
            x = max(0, min(cur_x, scr_w - need_w))
            y = max(0, min(cur_y, scr_h - need_h))

        root.minsize(need_w, need_h)  # 允许内容变大/变小时更新最小尺寸
        root.geometry(f"{need_w}x{need_h}+{x}+{y}")

    def _auto_resize(anchor: str = "topleft"):
        root.update_idletasks()
        need_w = root.winfo_reqwidth() + 6
        need_h = root.winfo_reqheight() + 6
        _apply_geometry(need_w, need_h, anchor=anchor)

    # ===== 顶部容器与显示选项区域 =====
    top = tk.Frame(root)
    top.pack(fill="both", expand=True, padx=8, pady=6)

    frame = tk.LabelFrame(top, text="显示与引用选项", padx=8, pady=6)
    frame.pack(fill="both", expand=True)

    frame.grid_rowconfigure(2, weight=1)

    # ===== 变量 =====
    refs_at_end    = tk.BooleanVar(master=root, value=True)
    show_queries   = tk.BooleanVar(master=root, value=False)
    show_results   = tk.BooleanVar(master=root, value=False)
    show_citations = tk.BooleanVar(master=root, value=True)
    show_time      = tk.BooleanVar(master=root, value=False)
    mainline_only  = tk.BooleanVar(master=root, value=True)
    inline_direct  = tk.BooleanVar(master=root, value=False)
    keep_last_assistant_only = tk.BooleanVar(master=root, value=True)
    show_prompt_layers = tk.BooleanVar(master=root, value=False)
    strip_marks = tk.BooleanVar(master=root, value=False)
    embed_hint_enabled = tk.BooleanVar(master=root, value=True)

    refs_at_end_disabled = False
    inline_direct_disabled = False

    # ===== 主区网格列配置 =====
    for c in range(3):
        frame.grid_columnconfigure(c, weight=1, uniform="optcols")

    # 第一行：引用布局与“行内直链”
    cb_refs_at_end = tk.Checkbutton(frame, text="文末汇总链接", variable=refs_at_end)
    cb_refs_at_end.grid(row=0, column=0, sticky="w", padx=6, pady=3)

    cb_mainline_top = tk.Checkbutton(frame, text="隐藏分支对话", variable=mainline_only)
    cb_mainline_top.grid(row=0, column=1, sticky="w", padx=6, pady=3)

    # 第二行：保留“引用来源”在表层
    tk.Checkbutton(frame, text="引用来源", variable=show_citations)\
        .grid(row=1, column=0, sticky="w", padx=6, pady=3)

    # ===== 更多选项（折叠区） =====
    advanced_lf = tk.LabelFrame(frame, text="更多选项", padx=6, pady=6)
    advanced_visible = False  # 初始收起

    for c in range(2):
        advanced_lf.grid_columnconfigure(c, weight=1, uniform="advcols")

    cb_show_queries = tk.Checkbutton(advanced_lf, text="搜索请求", variable=show_queries)
    cb_show_results = tk.Checkbutton(advanced_lf, text="搜索结果", variable=show_results)
    cb_keep_last    = tk.Checkbutton(advanced_lf, text="关闭思考链路", variable=keep_last_assistant_only)
    cb_show_prompt  = tk.Checkbutton(advanced_lf, text="开启 Prompt", variable=show_prompt_layers)
    cb_show_time    = tk.Checkbutton(advanced_lf, text="聊天时间戳", variable=show_time)
    cb_inline_direct = tk.Checkbutton(advanced_lf, text="在原文位置插入引用链接", variable=inline_direct)

    cb_show_queries.grid(row=0, column=0, sticky="w", padx=6, pady=3)
    cb_show_results.grid(row=0, column=1, sticky="w", padx=6, pady=3)
    cb_keep_last.grid(   row=1, column=0, sticky="w", padx=6, pady=3)
    cb_show_prompt.grid( row=1, column=1, sticky="w", padx=6, pady=3)
    cb_show_time.grid(   row=2, column=0, sticky="w", padx=6, pady=3)
    cb_inline_direct.grid(row=2, column=1, sticky="w", padx=6, pady=3)

    embed_row = tk.Frame(advanced_lf)
    embed_row.grid(row=3, column=0, columnspan=2, sticky="w", padx=4, pady=3)
    tk.Checkbutton(embed_row, text="内嵌文件提示", variable=embed_hint_enabled).pack(side="left")

    def _toggle_advanced():
        nonlocal advanced_visible
        if advanced_visible:
            advanced_lf.grid_forget()
            btn_more.config(text="更多选项 ▾")
        else:
            advanced_lf.grid(row=2, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
            btn_more.config(text="收起选项 ▴")
        advanced_visible = not advanced_visible
        _auto_resize(anchor="topleft")  # 只调整尺寸，不再居中跳动

    btn_more = tk.Button(frame, text="更多选项 ▾", command=_toggle_advanced)
    btn_more.grid(row=1, column=1, sticky="w", padx=6, pady=6)

    # ===== 联动逻辑 =====
    def _sync_inline_state(*_):
        nonlocal inline_direct_disabled
        disabled = strip_marks.get() or refs_at_end_disabled or (not refs_at_end.get())
        inline_direct_disabled = disabled
        if disabled:
            cb_inline_direct.config(state="disabled")
        else:
            cb_inline_direct.config(state="normal")

    def _sync_strip_marks(*_):
        nonlocal refs_at_end_disabled
        auto = not (show_queries.get() or show_results.get() or show_citations.get())
        strip_marks.set(auto)
        refs_at_end_disabled = auto
        if auto:
            cb_refs_at_end.config(state="disabled")
        else:
            cb_refs_at_end.config(state="normal")
        _sync_inline_state()

    def _sync_prompt_state(*_):
        state = "disabled" if keep_last_assistant_only.get() else "normal"
        cb_show_prompt.config(state=state)

        _sync_inline_state()

    _sync_strip_marks()
    for v in (show_queries, show_results, show_citations):
        v.trace_add("write", lambda *_: (_sync_strip_marks(), _auto_resize(anchor="topleft")))

    refs_at_end.trace_add("write", _sync_inline_state)
    keep_last_assistant_only.trace_add("write", lambda *_: (_sync_prompt_state(),))
    _sync_inline_state()
    _sync_prompt_state()

    # ===== 输出目录 =====
    out_bar = tk.Frame(root)
    out_bar.pack(fill="x", padx=8, pady=6)
    tk.Label(out_bar, text="输出目录：").pack(side="left")
    out_var = tk.StringVar(master=root, value=str((Path.home() / "Desktop" / "chatjson_md_output")))
    tk.Entry(out_bar, textvariable=out_var).pack(side="left", fill="x", expand=True, padx=6)
    tk.Button(out_bar, text="浏览…",
              command=lambda: out_var.set(filedialog.askdirectory() or out_var.get()))\
        .pack(side="left")

    # ===== 选项打包 =====
    def opts():
        return dict(
            refs_at_end=(not refs_at_end_disabled) and refs_at_end.get(),
            show_queries=show_queries.get(),
            show_results=show_results.get(),
            show_citations=show_citations.get(),
            show_time=show_time.get(),
            mark_branches = (not mainline_only.get()),
            mainline_only=mainline_only.get(),
            inline_direct=(not inline_direct_disabled) and inline_direct.get(),
            map_bracket_num_to_group=False,
            inline_max_links=999999,
            strip_marks=strip_marks.get(),
            show_prompt_layers=show_prompt_layers.get(),
            keep_last_assistant_only=keep_last_assistant_only.get(),
            embed_hint=dict(
                enabled=embed_hint_enabled.get(),
            ),
        )

    # ===== 操作按钮 =====
    btns = tk.Frame(root)
    btns.pack(fill="x", padx=8, pady=6)
    btns.grid_columnconfigure(0, weight=1, uniform="btns")
    btns.grid_columnconfigure(1, weight=1, uniform="btns")
    btns.grid_columnconfigure(2, weight=0)

    tk.Button(btns, text="单个转换（选 JSON）",
              command=lambda: run_single(out_var.get(), opts()))\
        .grid(row=0, column=0, padx=6, pady=4, sticky="ew")
    tk.Button(btns, text="批量转换（递归文件夹）",
              command=lambda: run_batch(out_var.get(), opts()))\
        .grid(row=0, column=1, padx=6, pady=4, sticky="ew")
    tk.Button(btns, text="打开输出目录",
              command=lambda: _focus_or_open_directory(Path(out_var.get())))\
        .grid(row=0, column=2, padx=6, pady=4, sticky="ew")

    # 初次布局：只在第一次居中一下，之后不动位置
    root.update_idletasks()
    need_w = root.winfo_reqwidth() + 6
    need_h = root.winfo_reqheight() + 6
    _apply_geometry(need_w, need_h, anchor="center")

    root.mainloop()


if __name__ == "__main__":
    main()

"""macOS 固有の処理: .app の解決、実行形式の確認、保存場所、PlayerPrefs、権限確認。"""

from __future__ import annotations

import ctypes
import os
import plistlib
import re
import struct
import subprocess
from pathlib import Path

from ..sensors.screen import Shot
from ..sensors.window import ScreenRect, WindowInfo
from . import ExecCheck, GameIdentity

_CPU_ARM64 = 0x0100000C
_CPU_X86_64 = 0x01000007
_CPU_NAMES = {_CPU_ARM64: "arm64", _CPU_X86_64: "x86_64"}

HOME = Path.home()

# 権限名 → (システム設定の URL のアンカー, 設定画面での表示名)
_PERMISSION_PANES = {
    "画面収録": ("Privacy_ScreenCapture", "画面収録とシステム音声録音"),
    "アクセシビリティ": ("Privacy_Accessibility", "アクセシビリティ"),
}


def parse_lsappinfo_pid(out: str) -> int | None:
    """`lsappinfo info -only pid <ASN>` の出力から pid を取り出す。

    macOS 26 では `"pid"=12345`、macOS 27 では `pid = 12345 !cgsConnection ...` の形で出る。"""
    m = re.search(r'(?<!\w)"?pid"?\s*=\s*(\d+)', out)
    return int(m.group(1)) if m else None


def parse_lsappinfo_app(out: str) -> str | None:
    """`lsappinfo info -only name,bundleid <ASN>` の出力から、アプリの名前とバンドル ID を「名前（バンドル ID）」にする。

    macOS 26 では `"LSDisplayName"="メモ"`・`"CFBundleIdentifier"="com.apple.Notes"`、macOS 27 では先頭の行の
    `"メモ" ASN:...`・`bundleID="com.apple.Notes"` の形で出る。どちらも分からなければ None。"""
    name = re.search(r'"LSDisplayName"\s*=\s*"([^"]*)"', out) or re.search(r'^\s*"([^"]*)"\s+ASN:', out, re.M)
    bundle = re.search(r'"CFBundleIdentifier"\s*=\s*"([^"]*)"', out) or re.search(r'bundleID\s*=\s*"([^"]*)"', out)
    n, b = (name.group(1) if name else None), (bundle.group(1) if bundle else None)
    if n and b:
        return f"{n}（{b}）"
    return n or b


def parse_screen_lock(out: str) -> str | None:
    """sysadminctl -screenLock status の出力から、ロックまでの時間を読む。"""
    m = re.search(r"screenLock delay is (immediate|\d+ seconds)", out)
    if m:
        return m.group(1)
    if re.search(r"screenLock is off", out):
        return "off"
    return None


# NSProcessInfo.thermalState の値 → 名前（DESIGN.md §10「パフォーマンス」）
THERMAL_NAMES = ("nominal", "fair", "serious", "critical")
# kern.memorystatus_vm_pressure_level の値 → 名前
PRESSURE_NAMES = {1: "normal", 2: "warning", 4: "critical"}


def _plist_entries(plist: bytes) -> list | None:
    try:
        entries = plistlib.loads(plist)
    except (plistlib.InvalidFileException, ValueError):
        return None
    return entries if isinstance(entries, list) else None


def parse_gpu_time(plist: bytes, pid: int) -> int | None:
    """`ioreg -r -c AGXDeviceUserClient -d 1 -a` の出力から、pid が GPU を使った累計時間（ns）を足し合わせる。"""
    return gpu_time(_plist_entries(plist), pid)


def parse_gpu_device(plist: bytes) -> float | None:
    """`ioreg -r -c IOAccelerator -d 1 -a` の出力から、GPU 全体の使用率（%）。"""
    return gpu_device(_plist_entries(plist))


def gpu_time(entries: list | None, pid: int) -> int | None:
    """GPU のユーザークライアント（AGXDeviceUserClient）の属性の並びから、pid が GPU を使った累計時間（ns）を足し合わせる。
    pid の項目がなければ None（GPU をまだ使っていない、または Apple の GPU でない）。"""
    total, found = 0, False
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        m = re.match(r"pid (\d+),", str(e.get("IOUserClientCreator", "")))
        if not m or int(m.group(1)) != pid:
            continue
        found = True
        total += sum(int(u.get("accumulatedGPUTime", 0)) for u in e.get("AppUsage") or [])
    return total if found else None


def gpu_device(entries: list | None) -> float | None:
    """GPU（IOAccelerator）の属性の並びから、GPU 全体の使用率（%）。"""
    vals = [e.get("PerformanceStatistics", {}).get("Device Utilization %")
            for e in entries or [] if isinstance(e, dict)]
    vals = [float(v) for v in vals if v is not None]
    return max(vals) if vals else None


# GPU の使用率とメモリの逼迫度は、ゲームの見張りが数秒ごとに測る。外のコマンド（ioreg・sysctl）を子プロセスで起こすと、
# 9 時間のランで数万回の fork になる。GPU を使うハーネスを fork した子プロセスが、引き継いだファイルを閉じる close() で
# OS の中に入ったまま戻らず、見張りが止まって、閉じたゲームを起動し直さなかった。子プロセスを起こさず、IOKit と
# sysctlbyname を直接呼ぶ（ioreg と同じ値を読む）
_IOKIT: ctypes.CDLL | None = None
_CF: ctypes.CDLL | None = None
_LIBC: ctypes.CDLL | None = None


def _iokit() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    global _IOKIT, _CF
    if _IOKIT is None or _CF is None:
        io = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/IOKit.framework/IOKit")
        cf = ctypes.cdll.LoadLibrary("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        io.IOServiceMatching.restype = ctypes.c_void_p
        io.IOServiceMatching.argtypes = [ctypes.c_char_p]
        io.IOServiceGetMatchingServices.argtypes = [ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_uint32)]
        io.IOIteratorNext.restype = ctypes.c_uint32
        io.IOIteratorNext.argtypes = [ctypes.c_uint32]
        io.IORegistryEntryCreateCFProperties.argtypes = [ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p),
                                                         ctypes.c_void_p, ctypes.c_uint32]
        io.IORegistryEntryGetChildIterator.argtypes = [ctypes.c_uint32, ctypes.c_char_p, ctypes.POINTER(ctypes.c_uint32)]
        io.IOObjectConformsTo.argtypes = [ctypes.c_uint32, ctypes.c_char_p]
        io.IOObjectRelease.argtypes = [ctypes.c_uint32]
        cf.CFRelease.argtypes = [ctypes.c_void_p]
        _IOKIT, _CF = io, cf
    return _IOKIT, _CF


def _to_py(o):
    from Foundation import NSArray, NSDictionary, NSNumber, NSString

    if isinstance(o, NSDictionary):
        return {str(k): _to_py(v) for k, v in o.items()}
    if isinstance(o, NSArray):
        return [_to_py(v) for v in o]
    if isinstance(o, NSNumber):
        f = float(o)
        return int(o) if f.is_integer() else f
    if isinstance(o, NSString):
        return str(o)
    return o


def _iterate(io: ctypes.CDLL, it: int):
    while obj := io.IOIteratorNext(it):
        yield obj


def _properties(io: ctypes.CDLL, cf: ctypes.CDLL, obj: int) -> dict:
    import objc

    p = ctypes.c_void_p()
    if io.IORegistryEntryCreateCFProperties(obj, ctypes.byref(p), None, 0) != 0 or not p.value:
        return {}
    try:
        d = _to_py(objc.objc_object(c_void_p=p.value))
        return d if isinstance(d, dict) else {}
    finally:
        cf.CFRelease(p)


def ioreg_entries(cls: str, child: str | None = None) -> list[dict] | None:
    """IOKit のクラス cls の項目の属性（`ioreg -r -c cls -d 1 -a` と同じもの）。child を渡すと、cls の項目の子のうち
    child のクラスのもの（ユーザークライアントは照合で探せないので、GPU の子をたどる）。読めなければ None。"""
    try:
        import objc

        io, cf = _iokit()
        it = ctypes.c_uint32()
        # 照合の辞書は IOServiceGetMatchingServices が手放す
        if io.IOServiceGetMatchingServices(0, io.IOServiceMatching(cls.encode()), ctypes.byref(it)) != 0:
            return None
        out: list[dict] = []
        with objc.autorelease_pool():
            for obj in _iterate(io, it.value):
                try:
                    if child is None:
                        out.append(_properties(io, cf, obj))
                        continue
                    kids = ctypes.c_uint32()
                    if io.IORegistryEntryGetChildIterator(obj, b"IOService", ctypes.byref(kids)) != 0:
                        continue
                    for k in _iterate(io, kids.value):
                        if io.IOObjectConformsTo(k, child.encode()):
                            out.append(_properties(io, cf, k))
                        io.IOObjectRelease(k)
                    io.IOObjectRelease(kids.value)
                finally:
                    io.IOObjectRelease(obj)
        io.IOObjectRelease(it.value)
        return out
    except Exception:
        return None


def sysctl_int(name: str) -> int | None:
    """sysctlbyname で整数の値を読む（`sysctl -n name` と同じ）。読めなければ None。"""
    global _LIBC
    try:
        if _LIBC is None:
            _LIBC = ctypes.CDLL("/usr/lib/libSystem.B.dylib")
        val, size = ctypes.c_int64(0), ctypes.c_size_t(ctypes.sizeof(ctypes.c_int64))
        if _LIBC.sysctlbyname(name.encode(), ctypes.byref(val), ctypes.byref(size), None, ctypes.c_size_t(0)) != 0:
            return None
        if size.value == 4:
            return ctypes.c_int32(val.value & 0xFFFFFFFF).value
        return val.value
    except Exception:
        return None


def app_bundle_of(exe: str) -> str | None:
    """実行ファイルのパスから、いちばん外側の .app を返す（VS Code の Helper.app などは外側のアプリにまとめる）。"""
    head, sep, _ = exe.partition(".app/")
    return head + ".app" if sep else None


def read_info_plist(app: Path) -> dict:
    with (app / "Contents" / "Info.plist").open("rb") as fp:
        return plistlib.load(fp)


def macho_archs(exe: Path) -> list[str] | None:
    """Mach-O なら含まれるアーキテクチャ名の一覧を返す。Mach-O でなければ None。"""
    with exe.open("rb") as fp:
        head = fp.read(8)
        if len(head) < 8:
            return None
        magic_be = struct.unpack(">I", head[:4])[0]
        if magic_be in (0xCAFEBABE, 0xCAFEBABF):  # fat / fat64（ビッグエンディアン）
            n = struct.unpack(">I", head[4:8])[0]
            size = 20 if magic_be == 0xCAFEBABE else 32
            archs = []
            for _ in range(n):
                ent = fp.read(size)
                cpu = struct.unpack(">i", ent[:4])[0] & 0xFFFFFFFF
                archs.append(_CPU_NAMES.get(cpu, hex(cpu)))
            return archs
        magic_le = struct.unpack("<I", head[:4])[0]
        if magic_le in (0xFEEDFACF, 0xFEEDFACE):
            cpu = struct.unpack("<i", head[4:8])[0] & 0xFFFFFFFF
            return [_CPU_NAMES.get(cpu, hex(cpu))]
    return None


class MacPlatform:
    name = "mac"

    def resolve_executable(self, build_path: Path) -> Path:
        if build_path.suffix == ".app":
            info = read_info_plist(build_path)
            exe_name = info.get("CFBundleExecutable")
            if not exe_name:
                raise ValueError(f"{build_path} の Info.plist に CFBundleExecutable がありません")
            return build_path / "Contents" / "MacOS" / exe_name
        return build_path

    def check_executable(self, exe: Path) -> ExecCheck:
        msgs: list[tuple[str, str]] = []
        if not exe.is_file():
            return ExecCheck(False, [("error", f"実行ファイルがありません: {exe}")])
        if not os.access(exe, os.X_OK):
            return ExecCheck(False, [("error", f"実行権限がありません: {exe}")])
        archs = macho_archs(exe)
        if archs is None:
            with exe.open("rb") as fp:
                if fp.read(2) == b"#!":
                    msgs.append(("warn", "Mach-O ではなくスクリプトです（モックゲーム等）"))
                    return ExecCheck(True, msgs)
            return ExecCheck(False, [("error", "macOS で実行できる形式（Mach-O）ではありません")])
        if "arm64" in archs:
            msgs.append(("ok", f"Mach-O ({', '.join(archs)})"))
        elif "x86_64" in archs:
            msgs.append(("warn", "x86_64 のみのビルドです。Rosetta で動きます"))
        else:
            return ExecCheck(False, [("error", f"未対応のアーキテクチャです: {archs}")])
        return ExecCheck(True, msgs)

    def guess_identity(self, build_path: Path) -> GameIdentity:
        if build_path.suffix != ".app":
            return GameIdentity(None, None)
        try:
            info = read_info_plist(build_path)
        except (OSError, plistlib.InvalidFileException):
            return GameIdentity(None, None)
        bundle_id = info.get("CFBundleIdentifier")
        product = info.get("CFBundleName")
        company = None
        if bundle_id:
            parts = bundle_id.split(".")
            if len(parts) >= 3:
                company = parts[1]
                product = product or parts[-1]
        return GameIdentity(company, product, bundle_id)

    def default_save_dir(self, ident: GameIdentity) -> Path | None:
        # ビルドはバンドルID形式を使う。Company/Product 形式はエディタ側のもので、
        # バンドルIDが分からないときの予備としてだけ使う
        base = HOME / "Library" / "Application Support"
        if ident.bundle_id:
            return base / ident.bundle_id
        if ident.company and ident.product:
            return base / ident.company / ident.product
        return None

    def default_prefs_domain(self, ident: GameIdentity) -> str | None:
        # ビルドの PlayerPrefs はバンドルID。unity.<company>.<product> はエディタ側のもの
        if ident.bundle_id:
            return ident.bundle_id
        if ident.company and ident.product:
            return f"unity.{ident.company}.{ident.product}"
        return None

    def crash_dir(self) -> Path:
        return HOME / "Library" / "Logs" / "DiagnosticReports"

    def crash_suffixes(self) -> tuple[str, ...]:
        return (".ips", ".crash")

    def prefs_export(self, domain: str, dest: Path) -> bool:
        """PlayerPrefs を書き出す。ドメインが存在しなければ False。

        cfprefsd がキャッシュを持つため plist ファイルを直接コピーせず defaults を使う。
        """
        r = subprocess.run(["defaults", "export", domain, str(dest)], capture_output=True)
        if r.returncode != 0:
            return False
        # 存在しないドメインでも終了コード0で空の plist を書き出すため、中身で判定する
        try:
            with dest.open("rb") as fp:
                empty = not plistlib.load(fp)
        except (OSError, plistlib.InvalidFileException):
            empty = True
        if empty:
            dest.unlink(missing_ok=True)
            return False
        return True

    def prefs_replace(self, domain: str, src: Path | None) -> None:
        subprocess.run(["defaults", "delete", domain], capture_output=True)
        if src is not None:
            subprocess.run(["defaults", "import", domain, str(src)], check=True, capture_output=True)

    def check_permissions(self) -> dict[str, bool | None]:
        res: dict[str, bool | None] = {"画面収録": None, "アクセシビリティ": None}
        try:
            cg = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
            )
            cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
            res["画面収録"] = bool(cg.CGPreflightScreenCaptureAccess())
        except (OSError, AttributeError):
            pass
        try:
            ax = ctypes.cdll.LoadLibrary(
                "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
            )
            ax.AXIsProcessTrusted.restype = ctypes.c_bool
            res["アクセシビリティ"] = bool(ax.AXIsProcessTrusted())
        except (OSError, AttributeError):
            pass
        return res

    def permission_host(self) -> str | None:
        """権限を付ける対象のアプリ（yomawari を起動したターミナルなど）。親プロセスをたどって最初の .app。"""
        import psutil

        try:
            proc: psutil.Process | None = psutil.Process()
            while proc is not None:
                try:
                    app = app_bundle_of(proc.exe())
                except psutil.Error:
                    app = None
                if app is not None:
                    return app
                proc = proc.parent()
        except psutil.Error:
            pass
        return None

    def permission_help(self, missing: list[str]) -> list[str]:
        host = self.permission_host()
        target = f"「{Path(host).stem}」（{host}）" if host else "yomawari を実行しているターミナルアプリ"
        lines = [f"権限を付ける対象: {target}"]
        for perm in missing:
            pane = _PERMISSION_PANES[perm][1]
            lines.append(
                f"システム設定 → プライバシーとセキュリティ →（下にスクロール）{pane} を開き、{target} をオンにする"
                "（一覧になければ、一覧の下の「＋」で追加）"
            )
        lines.append("付けたあと、そのアプリを ⌘Q で終了して起動し直す（権限は起動時に読み込まれる）")
        lines.append("tmux や VS Code などの中で実行している場合も、対象は外側のアプリ")
        return lines

    def request_permissions(self, missing: list[str]) -> None:
        """OS の確認ダイアログを出し（設定の一覧に対象のアプリが載る）、設定画面を開く。"""
        if "アクセシビリティ" in missing:
            try:
                import objc
                from Foundation import NSDictionary

                ax = ctypes.cdll.LoadLibrary(
                    "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
                )
                ax.AXIsProcessTrustedWithOptions.argtypes = [ctypes.c_void_p]
                ax.AXIsProcessTrustedWithOptions.restype = ctypes.c_bool
                opts = NSDictionary.dictionaryWithObject_forKey_(True, "AXTrustedCheckOptionPrompt")
                ax.AXIsProcessTrustedWithOptions(objc.pyobjc_id(opts))
            except (ImportError, OSError, AttributeError):
                pass
        if "画面収録" in missing:
            try:
                import Quartz

                Quartz.CGRequestScreenCaptureAccess()
            except (ImportError, AttributeError):
                pass
        for perm in missing:
            subprocess.run(
                ["open", f"x-apple.systempreferences:com.apple.preference.security?{_PERMISSION_PANES[perm][0]}"],
                check=False,
            )

    def open_file(self, path: Path) -> None:
        subprocess.run(["open", str(path)], check=False)

    # --- ウィンドウ（pyobjc。テストや権限のない環境でも import だけで落ちないよう、使うときに読み込む） ---

    def visible_area(self, rect: ScreenRect) -> ScreenRect | None:
        """rect といちばん重なるディスプレイの、メニューバーと Dock を除いた見える範囲（ポイント、メインディスプレイの
        左上原点）。分からなければ None。"""
        try:
            from AppKit import NSScreen
        except ImportError:
            return None
        screens = list(NSScreen.screens() or [])
        if not screens:
            return None
        primary_h = float(screens[0].frame().size.height)  # AppKit の座標は、最初の画面の左下が原点で上向き

        def flip(f) -> ScreenRect:
            return ScreenRect(float(f.origin.x), primary_h - float(f.origin.y) - float(f.size.height),
                              float(f.size.width), float(f.size.height))

        def overlap(s) -> float:
            a = flip(s.frame())
            w = min(a.x + a.w, rect.x + rect.w) - max(a.x, rect.x)
            h = min(a.y + a.h, rect.y + rect.h) - max(a.y, rect.y)
            return max(w, 0.0) * max(h, 0.0)

        return flip(max(screens, key=overlap).visibleFrame())

    def window_info(self, pid: int) -> WindowInfo | None:
        """pid の通常ウィンドウ（レイヤー0）のうち、画面に出ているものを優先していちばん大きいもの。
        外枠はポイント単位、メインディスプレイの左上原点。

        Unity のゲームは、本体のほかに画面外の隠れたウィンドウ（500x500 など）を持つことがあり、
        大きさだけで選ぶと本体より大きくて取り違える。
        """
        import Quartz

        infos = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionAll | Quartz.kCGWindowListExcludeDesktopElements,
            Quartz.kCGNullWindowID,
        ) or []
        best: WindowInfo | None = None
        for w in infos:
            if w.get(Quartz.kCGWindowOwnerPID) != pid or w.get(Quartz.kCGWindowLayer) != 0:
                continue
            b = w.get(Quartz.kCGWindowBounds) or {}
            rect = ScreenRect(float(b.get("X", 0)), float(b.get("Y", 0)), float(b.get("Width", 0)), float(b.get("Height", 0)))
            if rect.w <= 1 or rect.h <= 1:
                continue
            info = WindowInfo(pid, rect, bool(w.get(Quartz.kCGWindowIsOnscreen, False)))
            if best is None or (info.on_screen, rect.w * rect.h) > (best.on_screen, best.bounds.w * best.bounds.h):
                best = info
        return best

    def capture(self, rect: ScreenRect) -> Shot | None:
        """画面の rect（ポイント、メインディスプレイの左上原点）を撮る。画面収録の権限がなければ None。

        ピクセルは Retina の倍率ぶん大きく撮れる。並びは BGRA（32 ビット、リトルエンディアン）。
        """
        import Quartz

        img = Quartz.CGWindowListCreateImage(
            Quartz.CGRectMake(rect.x, rect.y, rect.w, rect.h),
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID, Quartz.kCGWindowImageDefault,
        )
        if img is None or Quartz.CGImageGetBitsPerPixel(img) != 32:
            return None
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(img))
        return Shot(
            Quartz.CGImageGetWidth(img), Quartz.CGImageGetHeight(img), Quartz.CGImageGetBytesPerRow(img), bytes(data),
        )

    def capture_thumb(self, rect: ScreenRect, w: int, h: int, smooth: bool = False) -> Shot | None:
        """画面の rect を、w x h ピクセルに縮めて撮る。並びは BGRA。縮めるのは CoreGraphics に任せる（Python で
        全部のピクセルを見ないため。この Mac で 1 回 40 ms ほど）。画面収録の権限がなければ None。
        ふだんは点を間引いて縮める（速いが、細い文字は消えることがある）。smooth なら、なめらかに縮める。"""
        import Quartz

        img = Quartz.CGWindowListCreateImage(
            Quartz.CGRectMake(rect.x, rect.y, rect.w, rect.h),
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID, Quartz.kCGWindowImageNominalResolution,
        )
        if img is None:
            return None
        ctx = Quartz.CGBitmapContextCreate(
            None, w, h, 8, w * 4, Quartz.CGColorSpaceCreateDeviceRGB(),
            Quartz.kCGImageAlphaPremultipliedFirst | Quartz.kCGBitmapByteOrder32Little,
        )
        if ctx is None:
            return None
        Quartz.CGContextSetInterpolationQuality(
            ctx, Quartz.kCGInterpolationHigh if smooth else Quartz.kCGInterpolationLow)
        Quartz.CGContextDrawImage(ctx, Quartz.CGRectMake(0, 0, w, h), img)
        out = Quartz.CGBitmapContextCreateImage(ctx)
        if out is None:
            return None
        data = Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(out))
        return Shot(w, h, Quartz.CGImageGetBytesPerRow(out), bytes(data))

    def shrink_png(self, path: Path, max_side: int) -> bytes | None:
        """sips（macOS 標準）で、長い辺を max_side ピクセルに縮める。"""
        import tempfile

        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "s.png"
            try:
                r = subprocess.run(["sips", "-Z", str(max_side), str(path), "--out", str(out)],
                                   capture_output=True, timeout=30)
                return out.read_bytes() if r.returncode == 0 else None
            except (OSError, subprocess.TimeoutExpired):
                return None

    def read_text(self, shot: Shot) -> list[tuple[str, float, tuple[float, float, float, float]]] | None:
        """Vision（macOS 標準の文字認識）で、撮った画像の文字を読む。ネットワークには出さない。"""
        try:
            import Quartz
            import Vision
        except ImportError:
            return None
        if shot.order != "BGRA":
            return None
        provider = Quartz.CGDataProviderCreateWithData(None, shot.data, len(shot.data), None)
        img = Quartz.CGImageCreate(
            shot.width, shot.height, 8, 32, shot.bytes_per_row, Quartz.CGColorSpaceCreateDeviceRGB(),
            Quartz.kCGBitmapByteOrder32Little | Quartz.kCGImageAlphaPremultipliedFirst, provider, None, False,
            Quartz.kCGRenderingIntentDefault,
        )
        if img is None:
            return None
        req = Vision.VNRecognizeTextRequest.alloc().init()
        req.setRecognitionLevel_(Vision.VNRequestTextRecognitionLevelAccurate)
        req.setRecognitionLanguages_(["ja-JP", "en-US"])
        req.setUsesLanguageCorrection_(True)
        handler = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(img, None)
        ok, _err = handler.performRequests_error_([req], None)
        if not ok:
            return None
        out = []
        for obs in req.results() or []:
            cands = obs.topCandidates_(1)
            if not cands:
                continue
            bb = obs.boundingBox()  # 0〜1、原点は左下
            x0, y0 = float(bb.origin.x), 1.0 - float(bb.origin.y + bb.size.height)
            out.append((str(cands[0].string()), float(cands[0].confidence()),
                        (x0, y0, x0 + float(bb.size.width), y0 + float(bb.size.height))))
        return out

    def frontmost_pid(self) -> int | None:
        """前面のアプリの pid。"""
        return self._frontmost("pid")[0]

    def _frontmost(self, only: str) -> tuple[int | None, str]:
        """前面のアプリの pid と、`lsappinfo info -only <only>` の出力。

        NSWorkspace.frontmostApplication は、イベントループを回していないプロセス（このハーネス）では
        起動時の値のまま更新されないので使わない。LaunchServices に lsappinfo で聞く。
        """
        try:
            asn = subprocess.run(["lsappinfo", "front"], capture_output=True, text=True, timeout=5).stdout.strip()
            out = subprocess.run(
                ["lsappinfo", "info", "-only", only, asn], capture_output=True, text=True, timeout=5
            ).stdout
        except (OSError, subprocess.SubprocessError):
            return None, ""
        return parse_lsappinfo_pid(out), out

    def screen_locked(self) -> bool | None:
        try:
            import Quartz

            d = Quartz.CGSessionCopyCurrentDictionary()
        except Exception:
            return None
        if d is None:
            return None
        return bool(d.get("CGSSessionScreenIsLocked", False))

    def keep_awake(self, pid: int) -> subprocess.Popen[bytes] | None:
        # -d 画面 / -i アイドル / -m ディスク / -s AC 電源時のシステム / -u ユーザーが操作している扱い。
        # -w で、pid のプロセス（ハーネス）が終われば caffeinate も終わる
        try:
            return subprocess.Popen(["caffeinate", "-dimsu", "-w", str(pid)],
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError:
            return None

    def display_off(self) -> bool:
        try:
            return subprocess.run(["pmset", "displaysleepnow"], capture_output=True, timeout=10).returncode == 0
        except (OSError, subprocess.SubprocessError):
            return False

    def screen_lock_delay(self) -> str | None:
        """`sysadminctl -screenLock status` の「screenLock delay is immediate」などから読む。"""
        try:
            r = subprocess.run(["sysadminctl", "-screenLock", "status"], capture_output=True, text=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_screen_lock(r.stdout + r.stderr)

    def machine(self) -> str:
        """機種名（MacBookPro18,3 など）。前回までのランと比べるときに、同じマシンかを見る。"""
        try:
            return subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=5).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    def perf_stats(self, pid: int) -> dict:
        """パフォーマンスの判定に使う、ゲームの GPU とマシンの状態（DESIGN.md §10「パフォーマンス」）。sudo は要らない。

        - gpu_ns: ゲームが GPU を使った累計時間（ioreg の AGXDeviceUserClient の accumulatedGPUTime）
        - gpu_device: GPU 全体の使用率（%）
        - thermal: 熱の状態（nominal / fair / serious / critical）
        - pressure: メモリの逼迫度（normal / warning / critical）
        - asleep: 画面が消えている / locked: 画面がロックされている
        - front: ゲームが前面にある / front_app: ゲームが前面にないとき、前面にいるアプリ（「名前（バンドル ID）」）。
          OS のダイアログ（認証など）が前に出たのか、ほかのアプリなのかを V-03 で切り分ける / on_screen: ゲームのウィンドウが画面に出ている（最小化・隠れていない）
        - window: ゲームのウィンドウの外枠 [x, y, w, h]（ポイント） / backing: そのウィンドウがあるディスプレイの倍率
          （1 ポイントあたりのピクセル数。Retina なら 2）。V-04 が resolution と比べる
        分からない値は None。
        """
        out: dict = {
            "gpu_ns": gpu_time(ioreg_entries("IOAccelerator", "AGXDeviceUserClient"), pid),
            "gpu_device": gpu_device(ioreg_entries("IOAccelerator")),
            "thermal": None, "pressure": None, "asleep": None, "locked": self.screen_locked(),
            "front": None, "on_screen": None,
        }
        try:
            from Foundation import NSProcessInfo

            state = int(NSProcessInfo.processInfo().thermalState())
            out["thermal"] = THERMAL_NAMES[state] if 0 <= state < len(THERMAL_NAMES) else None
        except Exception:
            pass
        level = sysctl_int("kern.memorystatus_vm_pressure_level")
        out["pressure"] = PRESSURE_NAMES.get(level) if level is not None else None
        try:
            import Quartz

            out["asleep"] = bool(Quartz.CGDisplayIsAsleep(Quartz.CGMainDisplayID()))
        except Exception:
            pass
        front, info = self._frontmost("pid,name,bundleid")
        out["front"] = None if front is None else front == pid
        if out["front"] is False:
            out["front_app"] = parse_lsappinfo_app(info)
        try:
            win = self.window_info(pid)
            out["on_screen"] = None if win is None else win.on_screen
            if win is not None:
                b = win.bounds
                out["window"] = [b.x, b.y, b.w, b.h]
                out["backing"] = self.display_scale(b)
        except Exception:
            pass
        return out

    def display_scale(self, rect: ScreenRect) -> float | None:
        """rect の中心があるディスプレイの倍率（1 ポイントあたりのピクセル数）。分からなければ None。"""
        try:
            import Quartz

            center = Quartz.CGPointMake(rect.x + rect.w / 2, rect.y + rect.h / 2)
            err, ids, n = Quartz.CGGetDisplaysWithPoint(center, 1, None, None)
            if err or not n:
                return None
            mode = Quartz.CGDisplayCopyDisplayMode(ids[0])
            width = Quartz.CGDisplayModeGetWidth(mode)
            return float(Quartz.CGDisplayModeGetPixelWidth(mode)) / width if width else None
        except Exception:
            return None

    def activate(self, pid: int) -> None:
        from AppKit import NSApplicationActivateAllWindows, NSRunningApplication

        app = NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        if app is not None:
            app.activateWithOptions_(NSApplicationActivateAllWindows)

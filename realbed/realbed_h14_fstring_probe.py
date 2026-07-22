#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H14 — PYTHON=ON 재빌드 검증: FString 포매터 요약 복원 + PYTHON 상주 RSS 델타 (judge C4).

PYTHON=ON lldb-dap 로 AdePoc 에디터 attach → ①lldb-dap RSS 기록(PYTHON=OFF 계보 attach ~6.76GB 대비 델타)
②TICKBP 정지 후 FString "Note"(="tick") 값을 **UE 포매터 로드 전/후로 읽어** 요약 복원 실증:
  before(포매터無)=FString 타입명/미요약 → command script import UEDataFormatters_2ByteChars.py → after=문자열 요약.

판정선(리드 선고정): FString 요약 성공 = H14 참 / PYTHON=ON 동작하나 포매터 부재·실패 = "스크립팅 가용·요약 미복원" 부분.
attachCommands only·guard 2.0·force-kill 정리만. card ade-32gb / 워커 ade4-h2."""
import subprocess, json, os, sys, time, re, threading, ctypes
ADE = r"C:\Users\user\ade-poc"
os.environ.setdefault("ADE_LLDB_DAP", r"D:\llvm-rnd\build\bin\lldb-dap.exe")
sys.path.insert(0, ADE)
import ade_dap as D
D.LLDB_DAP = os.environ["ADE_LLDB_DAP"]
UE_ROOT = os.environ.get("ADE_UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8")
UE_GUI = os.path.join(UE_ROOT, r"Engine\Binaries\Win64\UnrealEditor.exe")
UPROJECT = os.path.join(ADE, r"ue\AdePoc\AdePoc.uproject")
SRC = os.path.join(ADE, r"ue\AdePoc\Source\AdePoc\AdePoc.cpp")
LOG = os.path.join(ADE, r"ue\AdePoc\Saved\Logs\AdePoc.log")
FORMATTER = "C:/Program Files/Epic Games/UE_5.8/Engine/Extras/LLDBDataFormatters/UEDataFormatters_2ByteChars.py"
TAG = "realbed_h14_fstring"
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
ATTACH_TIMEOUT = 450
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
PYOFF_ATTACH_RSS = 6.76  # PYTHON=OFF 계보 attach lldb RSS (H17 실측) — 델타 기준


class MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def sysmem():
    m = MEMSTAT(); m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return round(m.ullAvailPhys / (1024.0 ** 3), 2)


def rss_gb(image):
    try:
        out = subprocess.run(["tasklist", "/fi", f"imagename eq {image}", "/fo", "csv", "/nh"],
                             capture_output=True, text=True, timeout=10).stdout
        tot = 0.0
        for line in out.splitlines():
            m = re.search(r'"([\d.,]+) K"\s*$', line.strip())
            if m: tot += float(m.group(1).replace(",", "").replace(".", "")) / (1024.0 * 1024.0)
        return round(tot, 2)
    except Exception:
        return None


def pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return str(pid) in out and "No tasks" not in out
    except Exception:
        return False


def tick_count():
    try: return open(LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except Exception: return -1


def drive_to_bp(dap, timeout_s):
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try: ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=max(1, dl - time.monotonic()))
        except TimeoutError: return None
        if "breakpoint" in (ev.get("body", {}).get("reason") or ""): return ev
        t0 = ev.get("body", {}).get("threadId")
        try: dap.request("continue", {"threadId": t0} if t0 else {"threadId": 0}, timeout=30)
        except TimeoutError: return None
    return None


def read_locals_map(dap, tid):
    frames = dap.request("stackTrace", {"threadId": tid, "levels": 5}).get("body", {}).get("stackFrames", [])
    if not frames: return {}, None
    fid = frames[0]["id"]
    scopes = dap.request("scopes", {"frameId": fid}).get("body", {}).get("scopes", [])
    lref = None
    for s in scopes:
        if s.get("name", "").lower().startswith("local") or s.get("presentationHint") == "locals":
            lref = s.get("variablesReference"); break
    if lref is None and scopes: lref = scopes[0].get("variablesReference")
    out = {}
    for v in (D.read_children(dap, lref) if lref else []):
        out[(v.get("name") or "").split(" @ ")[0].strip()] = {"value": v.get("value"), "type": v.get("type")}
    return out, fid


def repl(dap, expr, fid=None, timeout=30):
    args = {"expression": expr, "context": "repl"}
    if fid is not None: args["frameId"] = fid
    try:
        r = dap.request("evaluate", args, timeout=timeout)
        return {"ok": r.get("success"), "result": (r.get("body", {}) or {}).get("result"), "msg": r.get("message")}
    except Exception as e:
        return {"ok": False, "result": None, "msg": f"{type(e).__name__}: {e}"}


def main():
    res = {"gate": "H14-fstring-formatter+rss-delta", "lldb_dap": D.LLDB_DAP, "bp_line": TICKBP,
           "formatter": FORMATTER, "pyoff_attach_rss_baseline_gb": PYOFF_ATTACH_RSS, "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    stop = threading.Event(); rows = []
    csv_fh = open(CSV, "w", encoding="utf-8"); csv_fh.write("t_s,phase,avail_phys_gb,editor_rss_gb,lldb_rss_gb,tick_count\n"); csv_fh.flush()
    t_start = time.monotonic(); _phase = {"v": "launch"}

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1); av = sysmem()
            ed = rss_gb("UnrealEditor.exe"); ld = rss_gb("lldb-dap.exe"); tc = tick_count()
            rows.append({"t_s": el, "phase": _phase["v"], "avail": av, "ed": ed, "ld": ld, "tc": tc})
            csv_fh.write(f"{el},{_phase['v']},{av},{ed},{ld},{tc}\n"); csv_fh.flush()
            if av is not None and av < GUARD_GB:
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"): subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(3)

    threading.Thread(target=sampler, daemon=True).start()
    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = ue.pid; res["evidence"]["launched_pid"] = pid
    dap = None
    try:
        tdl = time.monotonic() + 480
        while time.monotonic() < tdl:
            if tick_count() >= 8: break
            if not pid_alive(pid): raise RuntimeError("editor exited pre-attach")
            if stop.is_set(): raise RuntimeError("guard fired pre-attach")
            time.sleep(3)
        time.sleep(20)
        _phase["v"] = "attaching"
        init_cmds = ["settings set symbols.load-on-demand true", "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h14", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_at = time.monotonic()
        aseq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                       "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=120)
        dap.request("configurationDone", timeout=60)
        try: dap.wait_response(aseq, timeout=ATTACH_TIMEOUT)
        except TimeoutError: pass
        res["evidence"]["attach_duration_s"] = round(time.monotonic() - t_at, 1)
        _phase["v"] = "bp"

        # Python 스크립팅 가용 확인 (재빌드 실증)
        res["evidence"]["py_scripting"] = repl(dap, "script print('PYON', 6*7)")

        ev = drive_to_bp(dap, 200)
        if ev is None: raise RuntimeError("no bp hit after attach")
        tid = ev["body"].get("threadId") or 1

        # ── BEFORE 포매터: FString "Note" 읽기 ──
        loc_before, fid = read_locals_map(dap, tid)
        note_before = loc_before.get("Note")
        res["evidence"]["counter_at_bp"] = (loc_before.get("Counter") or {}).get("value")
        res["evidence"]["fstring_Note_before"] = note_before

        # ── 포매터 로드 ──
        imp = repl(dap, f'command script import "{FORMATTER}"', fid=fid, timeout=60)
        res["evidence"]["formatter_import"] = imp
        # 포매터 등록 확인
        res["evidence"]["type_summary_has_FString"] = repl(dap, "type summary list FString", fid=fid)

        # ── AFTER 포매터: 같은 bp 재정지 후 FString "Note" 재읽기 ──
        try: dap.request("continue", {"threadId": tid}, timeout=15)
        except Exception: pass
        ev2 = drive_to_bp(dap, 120)
        loc_after = {}
        if ev2 is not None:
            tid2 = ev2["body"].get("threadId") or 1
            loc_after, _ = read_locals_map(dap, tid2)
        note_after = loc_after.get("Note")
        res["evidence"]["fstring_Note_after"] = note_after
        # 보조: repl 로 Note 직접 평가 (frame variable)
        res["evidence"]["fstring_Note_repl"] = repl(dap, "frame variable Note", fid=None)

        # ── FString 요약 판정 ──
        def summarized(nv):
            if not nv: return False
            v = str(nv.get("value") or "")
            # PYTHON=OFF: value=="FString"(타입명). 요약되면 "tick" 문자열 포함/따옴표.
            return ("tick" in v) or (v.strip().startswith('"') and len(v.strip()) > 2 and v.strip() != "FString")
        res["evidence"]["fstring_summarized_before"] = summarized(note_before)
        res["evidence"]["fstring_summarized_after"] = summarized(note_after)

        # ── RSS 델타 (steady lldb RSS) ──
        time.sleep(3)
        ld_steady = rss_gb("lldb-dap.exe")
        res["evidence"]["lldb_rss_steady_gb"] = ld_steady
        if ld_steady:
            res["evidence"]["lldb_rss_delta_vs_pyoff_gb"] = round(ld_steady - PYOFF_ATTACH_RSS, 2)

        # detach
        _phase["v"] = "detach"
        try: dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"}, "breakpoints": [], "sourceModified": False}, timeout=60)
        except Exception: pass
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        try: dap.request("disconnect", {"terminateDebuggee": False}, timeout=90); res["evidence"]["detach_ok"] = True
        except TimeoutError: res["evidence"]["detach_ok"] = False
        try: dap.t.kill()
        except Exception: pass
        time.sleep(5)
        res["evidence"]["editor_alive_after"] = pid_alive(pid)

        # verdict
        af = res["evidence"]["fstring_summarized_after"]; bf = res["evidence"]["fstring_summarized_before"]
        if af and not bf:
            res["verdict"] = "H14 참: FString 요약 복원 — 포매터 로드 후 native 미요약→문자열 요약 전환(PYTHON=ON 실증)"
        elif af:
            res["verdict"] = "H14 참(요약 성공, before도 요약): FString 요약 표시"
        elif res["evidence"]["py_scripting"].get("ok") and res["evidence"]["formatter_import"].get("ok"):
            res["verdict"] = "부분: PYTHON=ON 스크립팅·포매터 로드 가용하나 FString 요약 미표시(포매터 매칭/DAP value 경로 확인 필요)"
        else:
            res["verdict"] = "부분: PYTHON=ON 스크립팅 가용·요약 미복원"
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
    finally:
        stop.set(); time.sleep(0.3); csv_fh.close()
        if rows: res["evidence"]["min_avail_phys_gb"] = min((r["avail"] for r in rows if r["avail"] is not None), default=None)
        if dap:
            try: dap.t.kill()
            except Exception: pass
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "CrashReportClientEditor.exe", "CrashReportClient.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
        json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        log_fh.close()
    print(json.dumps({"verdict": res.get("verdict"),
                      "py_scripting": res["evidence"].get("py_scripting"),
                      "fstring_Note_before": res["evidence"].get("fstring_Note_before"),
                      "fstring_Note_after": res["evidence"].get("fstring_Note_after"),
                      "fstring_summarized_before": res["evidence"].get("fstring_summarized_before"),
                      "fstring_summarized_after": res["evidence"].get("fstring_summarized_after"),
                      "formatter_import_ok": (res["evidence"].get("formatter_import") or {}).get("ok"),
                      "lldb_rss_steady_gb": res["evidence"].get("lldb_rss_steady_gb"),
                      "lldb_rss_delta_vs_pyoff_gb": res["evidence"].get("lldb_rss_delta_vs_pyoff_gb"),
                      "attach_duration_s": res["evidence"].get("attach_duration_s"),
                      "editor_alive_after": res["evidence"].get("editor_alive_after"),
                      "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

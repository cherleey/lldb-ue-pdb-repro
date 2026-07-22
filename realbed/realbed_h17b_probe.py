#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H17-b — Niagara-open attach wedge 재현 + H9 계측 스위트 (기전 동일성 판별).

H17 에서 attach 중 Niagara open → tick 영구 freeze(H17ctl 로 lldb-유발 확증). 이 wedge 가 launch wedge
(H8/H9: 타깃 self-Wait·디버그루프 NtWaitForDebugEvent idle·예외 라운드트립 해소)와 **동일 기전인지** 판별.

구성: H17 attach + Niagara 드라이버(스킵 안 함) + H9 lldb 로그채널(process/state/thread/event + windows/
event/exception) 로 재현. stall(gap>20) 탐지 시 → wedge 마커 파일 기록 + **wedge 홀드**(detach 안 하고
attach 유지, orchestrator 가 cdb -pv 로 lldb-dap 전스레드 스택 ×2 + 에디터 WaitReason 샘플). 홀드 후 detach.

판정선(선고정·리드): lldb-dap 디버그루프 NtWaitForDebugEvent parked(idle) + 에디터 Suspended=0·self-Wait +
예외 라운드트립 해소 = **동일 계열 확정** → 업스트림 launch-wedge 이슈에 attach 재발절 추가 /
다른 패턴(디버그루프 활동중·이벤트 폭주·Suspended>0) = 별개 기전 신규등재. c5 교훈: 실관측·자기주석 금지.
guard 2.0. attachCommands only. card ade-32gb / 워커 ade4-h2."""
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
FLAG = os.path.join(ADE, "realbed_h17_attach_done.flag")        # 드라이버가 대기하는 동일 FLAG
DRVSTATUS = os.path.join(ADE, "realbed_h17_driver_status.txt")  # 드라이버가 쓰는 동일 status
WEDGE_FLAG = os.path.join(ADE, "realbed_h17b_wedge.flag")       # orchestrator 트리거
TAG = "realbed_h17b"
LLDBLOG_FWD = "C:/Users/user/ade-poc/realbed_h17b_lldb.txt"   # H9 채널
WINLOG_FWD = "C:/Users/user/ade-poc/realbed_h17b_windows.txt"  # H9 windows 채널(judge 누락지적 채널)
SYMLOG_FWD = "C:/Users/user/ade-poc/realbed_h17b_symbol.txt"   # H17 fidelity (H17 이 이 채널로 wedge)
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
ATTACH_TIMEOUT = int(os.environ.get("ADE_M_ATTACH_TIMEOUT", "450"))
TICK_DEADLINE = int(os.environ.get("ADE_M_TICK_DEADLINE", "480"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
SCENARIO_WINDOW = int(os.environ.get("ADE_M_SCENARIO_S", "60"))     # wedge 탐지까지(niagara t+3 후 빠름)
WEDGE_HOLD_S = int(os.environ.get("ADE_M_WEDGE_HOLD_S", "150"))     # orchestrator cdb ×2 + WaitReason 샘플 여유
_phase = {"v": "launch"}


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
            if m:
                tot += float(m.group(1).replace(",", "").replace(".", "")) / (1024.0 * 1024.0)
        return round(tot, 2)
    except Exception:
        return None


def pid_alive(pid):
    try:
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return str(pid) in out and "No tasks" not in out
    except Exception:
        return False


def lldbdap_alive():
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq lldb-dap.exe", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return "lldb-dap.exe" in out
    except Exception:
        return False


def lldbdap_pid():
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq lldb-dap.exe", "/FO", "csv", "/NH"], capture_output=True, text=True, timeout=15).stdout
        m = re.search(r'"lldb-dap\.exe","(\d+)"', out)
        return int(m.group(1)) if m else None
    except Exception:
        return None


def tick_count():
    try: return open(LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except Exception: return -1


def read_driver_status():
    try: return open(DRVSTATUS, encoding="utf-8", errors="replace").read().strip().splitlines()
    except Exception: return []


def drive_to_bp(dap, timeout_s):
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try:
            ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=max(1, dl - time.monotonic()))
        except TimeoutError:
            return None
        if "breakpoint" in (ev.get("body", {}).get("reason") or ""):
            return ev
        t0 = ev.get("body", {}).get("threadId")
        try: dap.request("continue", {"threadId": t0} if t0 else {"threadId": 0}, timeout=30)
        except TimeoutError: return None
    return None


def read_counter(dap, tid):
    frames = dap.request("stackTrace", {"threadId": tid, "levels": 5}).get("body", {}).get("stackFrames", [])
    if not frames: return None
    scopes = dap.request("scopes", {"frameId": frames[0]["id"]}).get("body", {}).get("scopes", [])
    lref = None
    for s in scopes:
        if s.get("name", "").lower().startswith("local") or s.get("presentationHint") == "locals":
            lref = s.get("variablesReference"); break
    if lref is None and scopes: lref = scopes[0].get("variablesReference")
    for v in (D.read_children(dap, lref) if lref else []):
        if (v.get("name") or "").split(" @ ")[0].strip() == "Counter":
            return v.get("value")
    return None


def set_bp(dap, on):
    dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                   "breakpoints": ([{"line": TICKBP}] if on else []), "sourceModified": False}, timeout=120)


def main():
    for f in (FLAG, DRVSTATUS, WEDGE_FLAG, os.path.join(ADE, "realbed_h17b_lldb.txt"), os.path.join(ADE, "realbed_h17b_windows.txt")):
        try: os.remove(f)
        except Exception: pass
    stop = threading.Event(); rows = []
    csv_fh = open(CSV, "w", encoding="utf-8")
    csv_fh.write("t_s,phase,avail_phys_gb,editor_rss_gb,lldb_rss_gb,tick_count\n"); csv_fh.flush()
    t_start = time.monotonic()

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1); av = sysmem()
            ed = rss_gb("UnrealEditor.exe"); ld = rss_gb("lldb-dap.exe"); tc = tick_count()
            rows.append({"t_s": el, "phase": _phase["v"], "avail_phys_gb": av, "editor_rss_gb": ed, "lldb_rss_gb": ld, "tick_count": tc})
            csv_fh.write(f"{el},{_phase['v']},{av},{ed},{ld},{tc}\n"); csv_fh.flush()
            if av < GUARD_GB:
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"):
                    subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(3)

    threading.Thread(target=sampler, daemon=True).start()

    res = {"gate": "H17-b-niagara-attach-wedge-mechanism", "lldb_dap": D.LLDB_DAP, "bp_line": TICKBP, "guard_gb": GUARD_GB,
           "purpose": "Niagara-open attach wedge 재현 + H9 계측 → launch wedge(H8/H9)와 동일 기전인지 판별",
           "h9_reference_pattern": {"lldb_debug_loop": "thread parked at ntdll!NtWaitForDebugEvent (idle)",
                                    "editor_waitreason": "Suspended=0, all self-Wait (UserRequest/ExecutionDelay)",
                                    "exceptions": "round-trip resolved (waiting==got)"},
           "checks": {k: {"pass": False, "detail": ""} for k in ("attach_healthy", "wedge_reproduced", "survives_detach")},
           "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass
    env = dict(os.environ); env["ADE_H16"] = "1"; env["ADE_BLOAT_GB"] = "0"   # Niagara NOT skipped → wedge 재현
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    pid = ue.pid; res["evidence"]["launched_pid"] = pid
    dap = None
    try:
        tdl = time.monotonic() + TICK_DEADLINE
        while time.monotonic() < tdl:
            if tick_count() >= 5: break
            if not pid_alive(pid): res["errors"].append("editor exited before tick"); break
            if stop.is_set(): break
            time.sleep(3)
        time.sleep(15)
        init_cmds = ["settings set symbols.load-on-demand true",
                     "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false",
                     f"log enable -T -f {SYMLOG_FWD} lldb symbol",  # H17 fidelity (repro 확률)
                     f"log enable -T -f {LLDBLOG_FWD} lldb process state thread event",
                     f"log enable -T -f {WINLOG_FWD} windows event exception process thread break"]
        _phase["v"] = "attaching"
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h17b", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_at = time.monotonic()
        aseq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        set_bp(dap, True); dap.request("configurationDone", timeout=60)
        try: dap.wait_response(aseq, timeout=ATTACH_TIMEOUT)
        except TimeoutError: pass
        res["evidence"]["attach_duration_s"] = round(time.monotonic() - t_at, 1)
        res["evidence"]["lldb_dap_pid"] = lldbdap_pid()
        ev = drive_to_bp(dap, 200)
        if ev is None: raise RuntimeError("no bp hit after attach")
        tid = ev["body"].get("threadId") or 1
        c0 = read_counter(dap, tid)
        res["checks"]["attach_healthy"]["pass"] = c0 is not None and bool(re.search(r"\d", str(c0)))
        res["evidence"]["counter_at_attach"] = c0
        set_bp(dap, False)
        try: dap.request("continue", {"threadId": tid}, timeout=15)
        except Exception: pass

        # ── FLAG → Niagara open(t+3) → wedge 탐지 ──
        _phase["v"] = "scenarios"
        tick_at_flag = tick_count()
        res["evidence"]["tick_at_flag"] = tick_at_flag
        res["evidence"]["editor_rss_at_flag_gb"] = rss_gb("UnrealEditor.exe")
        res["evidence"]["lldb_rss_at_flag_gb"] = rss_gb("lldb-dap.exe")
        log_fh.write(f"### FLAG_MARKER tick={tick_at_flag}\n"); log_fh.flush()
        with open(FLAG, "w", encoding="utf-8") as f: f.write("go")

        win_end = time.monotonic() + SCENARIO_WINDOW
        last_tick = tick_at_flag; last_grow = time.monotonic(); max_stall = 0.0; wedged = False
        while time.monotonic() < win_end and not stop.is_set():
            try:
                sev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=2)
                ts = sev.get("body", {}).get("threadId")
                try: dap.request("continue", {"threadId": ts} if ts else {"threadId": 0}, timeout=30)
                except TimeoutError: break
            except TimeoutError:
                pass
            if not lldbdap_alive() or not pid_alive(pid): break
            tc = tick_count()
            if tc > last_tick: last_tick = tc; last_grow = time.monotonic()
            else:
                gap = time.monotonic() - last_grow; max_stall = max(max_stall, gap)
                if gap > 20:
                    wedged = True; break
        res["evidence"]["max_tick_stall_at_detect_s"] = round(max_stall, 1)
        res["evidence"]["tick_at_wedge"] = tick_count()
        res["evidence"]["driver_status_at_wedge"] = read_driver_status()
        res["checks"]["wedge_reproduced"]["pass"] = wedged
        res["checks"]["wedge_reproduced"]["detail"] = f"tick froze at {tick_count()} (gap>{20}s)" if wedged else f"no wedge (max_gap={round(max_stall,1)}s)"

        # ── wedge 홀드: orchestrator 가 cdb/WaitReason 샘플 (detach 안 함) ──
        if wedged:
            with open(WEDGE_FLAG, "w", encoding="utf-8") as f:
                json.dump({"editor_pid": pid, "lldb_dap_pid": res["evidence"].get("lldb_dap_pid"),
                           "tick_at_wedge": res["evidence"]["tick_at_wedge"], "t_rel_s": round(time.monotonic() - t_start, 1)},
                          f, ensure_ascii=False)
            log_fh.write(f"### WEDGE_MARKER written, holding {WEDGE_HOLD_S}s for instrumentation\n"); log_fh.flush()
            _phase["v"] = "wedge-hold"
            hold_end = time.monotonic() + WEDGE_HOLD_S
            frozen_ticks = []
            while time.monotonic() < hold_end and not stop.is_set():
                if not lldbdap_alive(): res["errors"].append("lldb-dap died during hold (AV?)"); break
                if not pid_alive(pid): res["errors"].append("editor died during hold"); break
                # 예외 stop 이 오면 pump (wedge 유지) — 정상은 timeout
                try:
                    sev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=3)
                    ts = sev.get("body", {}).get("threadId")
                    try: dap.request("continue", {"threadId": ts} if ts else {"threadId": 0}, timeout=15)
                    except Exception: pass
                except TimeoutError:
                    pass
                frozen_ticks.append(tick_count())
            res["evidence"]["ticks_during_hold_min"] = min(frozen_ticks) if frozen_ticks else None
            res["evidence"]["ticks_during_hold_max"] = max(frozen_ticks) if frozen_ticks else None
            res["evidence"]["tick_recovered_during_hold"] = (max(frozen_ticks) - min(frozen_ticks)) > 3 if len(frozen_ticks) >= 2 else None

        # ── detach + survives ──
        _phase["v"] = "detach"
        try: set_bp(dap, False)
        except Exception: pass
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        time.sleep(2)
        try: dap.request("disconnect", {"terminateDebuggee": False}, timeout=90); res["evidence"]["detach_ok"] = True
        except TimeoutError: res["evidence"]["detach_ok"] = False
        try: dap.t.kill()
        except Exception: pass
        time.sleep(6)
        res["checks"]["survives_detach"]["pass"] = pid_alive(pid)
        # detach 후 tick 회복(=wedge 가 lldb 연결에 의존했는지)
        t_after = tick_count(); time.sleep(6); t_after2 = tick_count()
        res["evidence"]["tick_recovered_after_detach"] = (t_after2 - t_after) > 3
        res["evidence"]["tick_after_detach_delta"] = t_after2 - t_after
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
    finally:
        stop.set(); time.sleep(0.2); csv_fh.close()
        if dap:
            try: dap.t.kill()
            except Exception: pass
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "CrashReportClientEditor.exe", "CrashReportClient.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
        try: os.remove(WEDGE_FLAG)
        except Exception: pass
        log_fh.close()

    if rows:
        res["evidence"]["min_avail_phys_gb"] = min(r["avail_phys_gb"] for r in rows)
        res["evidence"]["peak_lldb_rss_gb"] = max((r["lldb_rss_gb"] or 0) for r in rows)
    res["evidence"]["guard_killed"] = any(r["avail_phys_gb"] < GUARD_GB for r in rows)
    res["summary"] = {
        "attach_duration_s": res["evidence"].get("attach_duration_s"),
        "wedge_reproduced": res["checks"]["wedge_reproduced"]["pass"],
        "wedge_detail": res["checks"]["wedge_reproduced"]["detail"],
        "tick_at_flag": res["evidence"].get("tick_at_flag"),
        "tick_at_wedge": res["evidence"].get("tick_at_wedge"),
        "tick_recovered_during_hold": res["evidence"].get("tick_recovered_during_hold"),
        "tick_recovered_after_detach": res["evidence"].get("tick_recovered_after_detach"),
        "survives_detach": res["checks"]["survives_detach"]["pass"],
        "lldb_dap_pid": res["evidence"].get("lldb_dap_pid"),
        "min_avail_phys_gb": res["evidence"].get("min_avail_phys_gb"),
        "driver_status_at_wedge": res["evidence"].get("driver_status_at_wedge"),
        "errors": res["errors"],
        "note": "기전 판정(NtWaitForDebugEvent idle·Suspended0·예외해소 vs 별개)은 orchestrator cdb/WaitReason 산출물 + realbed_h17b_windows.txt 로 — 리드 판정",
    }
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps(res["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

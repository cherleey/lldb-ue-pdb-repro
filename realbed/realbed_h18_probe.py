#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H18 — cold-start → 첫 게임코드 bp hit 총시간 (attach 하이브리드, 판정조건2 실질등가 검증).

launch usability(판정조건2: tick≤300s)는 wedge 로 FAIL. attach 하이브리드가 실사용상 등가인지 측정:
  풀 GUI 에디터 스폰 t0 → 부팅완료 감지(tick 시작) → 패치 lldb attach(PYTHON=ON bin 그대로) → bp set →
  첫 게임코드 bp hit 까지 **총 wall-clock**. + 미니스모크(bp_hit·counter_readable·stack·step).

판정선(리드 선고정): 총≤300s + hit + 스모크 PASS = 판정조건2 실질 등가 충족 / >300s = 경계 등재.
env: ADE_H18_RUN(run1/run2). n=2. guard 2.0. attachCommands only. card ade-32gb / 워커 ade4-h2."""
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
RUN = os.environ.get("ADE_H18_RUN", "run1")
TAG = f"realbed_h18_{RUN}"
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
ATTACH_TIMEOUT = 450
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
BOOT_TICKS = int(os.environ.get("ADE_M_BOOT_TICKS", "5"))   # 부팅완료 감지 = tick 시작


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


def read_counter_and_stack(dap, tid):
    frames = dap.request("stackTrace", {"threadId": tid, "levels": 5}).get("body", {}).get("stackFrames", [])
    names = [f.get("name", "") for f in frames]
    counter = None
    if frames:
        scopes = dap.request("scopes", {"frameId": frames[0]["id"]}).get("body", {}).get("scopes", [])
        lref = None
        for s in scopes:
            if s.get("name", "").lower().startswith("local") or s.get("presentationHint") == "locals":
                lref = s.get("variablesReference"); break
        if lref is None and scopes: lref = scopes[0].get("variablesReference")
        for v in (D.read_children(dap, lref) if lref else []):
            if (v.get("name") or "").split(" @ ")[0].strip() == "Counter":
                counter = v.get("value")
    return counter, names, (frames[0].get("line") if frames else None)


def main():
    res = {"gate": "H18-cold-start-to-first-bphit", "run": RUN, "lldb_dap": D.LLDB_DAP, "bp_line": TICKBP,
           "prefixed_line": "total<=300s + hit + smoke = 판정조건2 실질등가 / >300s = 경계",
           "checks": {k: {"pass": False} for k in ("bp_hit", "counter_readable", "stack_TickProbe", "step_advances")},
           "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    stop = threading.Event(); rows = []
    csv_fh = open(CSV, "w", encoding="utf-8"); csv_fh.write("t_s,phase,avail_phys_gb,editor_rss_gb,lldb_rss_gb,tick_count\n"); csv_fh.flush()
    _phase = {"v": "cold-launch"}

    def sampler(t0):
        while not stop.is_set():
            el = round(time.monotonic() - t0, 1); av = sysmem()
            ed = rss_gb("UnrealEditor.exe"); ld = rss_gb("lldb-dap.exe"); tc = tick_count()
            rows.append({"t_s": el, "phase": _phase["v"], "avail": av, "ed": ed, "ld": ld, "tc": tc})
            csv_fh.write(f"{el},{_phase['v']},{av},{ed},{ld},{tc}\n"); csv_fh.flush()
            if av is not None and av < GUARD_GB:
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"): subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(3)

    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass

    # ── t0 = cold editor spawn ──
    t0 = time.monotonic()
    threading.Thread(target=sampler, args=(t0,), daemon=True).start()
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = ue.pid; res["evidence"]["launched_pid"] = pid
    dap = None
    try:
        # ── 부팅완료 감지 = tick 시작 ──
        tdl = t0 + 480
        while time.monotonic() < tdl:
            if tick_count() >= BOOT_TICKS: break
            if not pid_alive(pid): raise RuntimeError("editor exited pre-boot")
            if stop.is_set(): raise RuntimeError("guard fired pre-boot")
            time.sleep(2)
        t_boot = time.monotonic()
        res["evidence"]["t_boot_detected_s"] = round(t_boot - t0, 1)

        # ── attach (패치 PYTHON=ON lldb) ──
        _phase["v"] = "attaching"
        init_cmds = ["settings set symbols.load-on-demand true", "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h18", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_at = time.monotonic()
        aseq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        # ── bp set ──
        dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                       "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=120)
        dap.request("configurationDone", timeout=60)
        try: dap.wait_response(aseq, timeout=ATTACH_TIMEOUT)
        except TimeoutError: pass
        t_attach_ready = time.monotonic()
        res["evidence"]["attach_duration_s"] = round(t_attach_ready - t_at, 1)

        # ── 첫 게임코드 bp hit ──
        _phase["v"] = "first-bp"
        ev = drive_to_bp(dap, 200)
        t_first_hit = time.monotonic()
        if ev is None: raise RuntimeError("no bp hit after attach")
        res["checks"]["bp_hit"]["pass"] = (ev["body"].get("reason") == "breakpoint")
        tid = ev["body"].get("threadId") or 1

        # ── ★ 총 wall-clock (cold start → 첫 hit) ──
        total = round(t_first_hit - t0, 1)
        res["evidence"]["total_cold_to_first_hit_s"] = total
        res["evidence"]["t_first_hit_after_attachready_s"] = round(t_first_hit - t_attach_ready, 1)

        # ── 미니스모크 ──
        counter, names, line_before = read_counter_and_stack(dap, tid)
        res["evidence"]["counter_at_hit"] = counter
        res["evidence"]["stack_top"] = names[:3]
        res["checks"]["counter_readable"]["pass"] = counter is not None and bool(re.search(r"\d", str(counter)))
        res["checks"]["stack_TickProbe"]["pass"] = any("TickProbe" in (n or "") for n in names)
        # step
        try:
            dap.request("next", {"threadId": tid}, timeout=30)
            st2 = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=60)
            _, _, line_after = read_counter_and_stack(dap, st2["body"].get("threadId") or tid)
            res["checks"]["step_advances"]["pass"] = (line_after is not None and line_after != line_before)
            res["evidence"]["step"] = {"before": line_before, "after": line_after}
        except Exception as e:
            res["errors"].append(f"step: {type(e).__name__}: {e}")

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
        time.sleep(4)
        res["evidence"]["editor_alive_after"] = pid_alive(pid)

        # verdict
        smoke = all(res["checks"][k]["pass"] for k in ("bp_hit", "counter_readable", "stack_TickProbe", "step_advances"))
        res["evidence"]["smoke_pass"] = smoke
        if total <= 300 and res["checks"]["bp_hit"]["pass"] and smoke:
            res["verdict"] = f"★판정조건2 실질 등가 충족: cold→첫 hit {total}s(≤300)+hit+스모크4/4 (attach 하이브리드)"
        elif total <= 300 and res["checks"]["bp_hit"]["pass"]:
            res["verdict"] = f"등가(스모크 부분): total {total}s≤300+hit, 스모크 {sum(res['checks'][k]['pass'] for k in res['checks'])}/4"
        else:
            res["verdict"] = f"경계: cold→첫 hit {total}s(>300) or hit 실패 — 경계 등재"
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
    print(json.dumps({"run": RUN, "verdict": res.get("verdict"),
                      "total_cold_to_first_hit_s": res["evidence"].get("total_cold_to_first_hit_s"),
                      "t_boot_detected_s": res["evidence"].get("t_boot_detected_s"),
                      "attach_duration_s": res["evidence"].get("attach_duration_s"),
                      "checks": {k: res["checks"][k]["pass"] for k in res["checks"]},
                      "counter_at_hit": res["evidence"].get("counter_at_hit"),
                      "min_avail_phys_gb": res["evidence"].get("min_avail_phys_gb"),
                      "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""vs1: cppvsdbg (Concord/vsdbg via OpenDebugAD7) attach baseline vs patched lldb22.

G1 smoke + G2 attach total-fit in one run, mirroring the lldb H5/H18 shape:
  spawn UnrealEditor-Cmd (nullrhi) -> boot detect (tick log) -> DAP attach ->
  tick-bp hit -> frame vars (Counter/S/Note/Doubled) -> continue -> 2nd hit ->
  clear bp -> disconnect(terminateDebuggee=false) -> UE survival check.
RSS sampler thread tracks OpenDebugAD7.exe + vsdbg.exe (+UE) throughout.
Zero human input; stdlib only. Run: python vs1_probe.py
"""
import json, os, subprocess, sys, threading, time

sys.path.insert(0, r"D:\ade-poc")
from ade_dap import Dap, bp_line  # transport supplied locally (different adapter exe)


def wait_event_or_none(dap, pred, timeout):
    try:
        return dap.wait_event(pred, timeout=timeout)
    except TimeoutError:
        return None

ADE = r"D:\ade-poc"
OUT = os.path.join(ADE, "vs1_result.json")
TS_CSV = os.path.join(ADE, "vs1_timeseries.csv")
DAPLOG = os.path.join(ADE, "vs1_dap_log.txt")
UE_LOG = os.path.join(ADE, "vs1_ue_stdout.txt")

# cppvsdbg adapter = vsdbg.exe itself in DAP mode (OpenDebugAD7 is cppdbg/MIEngine-only —
# it dies looking for cppvsdbg.ad7Engine.json which does not ship)
AD7 = r"C:\Users\user\.vscode\extensions\ms-vscode.cpptools-1.32.2-win32-x64\debugAdapters\vsdbg\bin\vsdbg.exe"
UE_EXE = r"C:\Program Files\Epic Games\UE_5.8\Engine\Binaries\Win64\UnrealEditor-Cmd.exe"
UPROJ = r"D:\ade-poc\ue\AdePoc\AdePoc.uproject"
SRC = r"D:\ade-poc\ue\AdePoc\Source\AdePoc\AdePoc.cpp"
ADEPOC_LOG = r"D:\ade-poc\ue\AdePoc\Saved\Logs\AdePoc.log"  # UE runtime log (stdout only carries UBT trace)

res = {"probe": "vs1_cppvsdbg_attach", "adapter": AD7, "steps": []}


def step(name, ok, **kw):
    d = {"name": name, "ok": bool(ok), "t": round(time.monotonic() - T0, 1)}
    d.update(kw)
    res["steps"].append(d)
    print(f"[{d['t']:7.1f}] {'OK ' if ok else 'FAIL'} {name} {kw if kw else ''}", flush=True)


class Ad7Transport:
    """vsdbg.exe --interpreter=vscode over stdio (same wire protocol as lldb-dap PipeTransport)."""
    def __init__(self):
        self.proc = subprocess.Popen([AD7, "--interpreter=vscode"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=open(os.path.join(ADE, "vs1_adapter_stderr.txt"), "w"),
                                     bufsize=0)
    def read(self, n):
        return self.proc.stdout.read(n)
    def write(self, b):
        self.proc.stdin.write(b); self.proc.stdin.flush()
    def kill(self):
        try: self.proc.kill()
        except Exception: pass


# ---------- RSS sampler ----------
samp_stop = threading.Event()
def sampler(ue_pid, ad7_pid):
    import ctypes, ctypes.wintypes as wt
    psapi = ctypes.WinDLL("psapi"); k32 = ctypes.WinDLL("kernel32")
    class PMC(ctypes.Structure):
        _fields_ = [("cb", wt.DWORD), ("PageFaultCount", wt.DWORD)] + \
                   [(n, ctypes.c_size_t) for n in
                    ("PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage",
                     "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage",
                     "PagefileUsage", "PeakPagefileUsage")]
    def rss_priv(pid):
        h = k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h: return None, None
        try:
            pmc = PMC(); pmc.cb = ctypes.sizeof(PMC)
            if psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize, pmc.PagefileUsage
            return None, None
        finally:
            k32.CloseHandle(h)
    def find_vsdbg():
        # vsdbg.exe is spawned as a child at attach time; find by image name via toolhelp
        out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq vsdbg.exe", "/FO", "CSV", "/NH"],
                             capture_output=True, text=True).stdout
        pids = []
        for ln in out.splitlines():
            p = ln.split('","')
            if len(p) > 2 and "vsdbg.exe" in p[0]:
                try: pids.append(int(p[1].strip('"')))
                except ValueError: pass
        return pids
    with open(TS_CSV, "w", encoding="utf-8") as f:
        f.write("t,ad7_ws_gb,ad7_priv_gb,vsdbg_ws_gb,vsdbg_priv_gb,ue_ws_gb,avail_phys_gb\n")
        vs_pids = []
        while not samp_stop.is_set():
            t = round(time.monotonic() - T0, 1)
            if not vs_pids:
                vs_pids = find_vsdbg()
            a_ws, a_pv = rss_priv(ad7_pid)
            v_ws = v_pv = 0
            dead = []
            for vp in vs_pids:
                w, p = rss_priv(vp)
                if w is None: dead.append(vp); continue
                v_ws += w; v_pv += p
            for d in dead: vs_pids.remove(d)
            u_ws, _ = rss_priv(ue_pid)
            # available physical
            class MSX(ctypes.Structure):
                _fields_ = [("dwLength", wt.DWORD), ("dwMemoryLoad", wt.DWORD)] + \
                           [(n, ctypes.c_uint64) for n in
                            ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
                             "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
            m = MSX(); m.dwLength = ctypes.sizeof(MSX)
            k32.GlobalMemoryStatusEx(ctypes.byref(m))
            g = lambda x: round((x or 0) / 2**30, 3)
            f.write(f"{t},{g(a_ws)},{g(a_pv)},{g(v_ws)},{g(v_pv)},{g(u_ws)},{g(m.ullAvailPhys)}\n")
            f.flush()
            time.sleep(1.0)


T0 = time.monotonic()

# ---------- 1. spawn UE ----------
try:
    os.remove(ADEPOC_LOG)  # stale ticks from a prior run would fake boot detection
except OSError:
    pass
ue_out = open(UE_LOG, "w", encoding="utf-8", errors="replace")
ue = subprocess.Popen([UE_EXE, UPROJ, "-nullrhi", "-unattended", "-nosound", "-NOSPLASH"],
                      stdout=ue_out, stderr=subprocess.STDOUT)
step("ue_spawn", True, pid=ue.pid)

# ---------- 2. boot detect: wait for AdePoc tick log ----------
def tick_count():
    try:
        return open(ADEPOC_LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except OSError:
        return 0

boot_ok = False
deadline = time.monotonic() + 300
while time.monotonic() < deadline:
    if ue.poll() is not None:
        break
    if tick_count() >= 5:
        boot_ok = True; break
    time.sleep(1.0)
t_boot = round(time.monotonic() - T0, 1)
step("boot_tick_detected", boot_ok, t_boot_s=t_boot)
if not boot_ok:
    res["outcome"] = "BOOT_FAIL"
    json.dump(res, open(OUT, "w"), indent=1)
    ue.kill(); sys.exit(1)

# ---------- 3. DAP attach ----------
tr = Ad7Transport()
dap = Dap(tr, open(DAPLOG, "w", encoding="utf-8", errors="replace"))
threading.Thread(target=sampler, args=(ue.pid, tr.proc.pid), daemon=True).start()

t_attach0 = time.monotonic()
r = dap.request("initialize", {"adapterID": "cppvsdbg", "pathFormat": "path",
                               "linesStartAt1": True, "columnsStartAt1": True,
                               "supportsRunInTerminalRequest": False})
step("initialize", r.get("success"))

# cppvsdbg attach: processId + symbol options (no MS symbol server -> no network skew)
r = dap.request("attach", {
    "type": "cppvsdbg", "request": "attach", "name": "vs1-attach",
    "processId": ue.pid,
    "symbolOptions": {"searchMicrosoftSymbolServer": False},
    "logging": {"engineLogging": False},
}, timeout=300)
step("attach_response", r.get("success"), msg=r.get("message"))

# initialized event -> setBreakpoints -> configurationDone
ok_init = wait_event_or_none(dap, lambda e: e.get("event") == "initialized", 300) is not None
step("initialized_event", ok_init)

line = bp_line(SRC, ">>>TICKBP<<<")
r = dap.request("setBreakpoints", {"source": {"path": SRC},
                                   "breakpoints": [{"line": line}]}, timeout=120)
bps = r.get("body", {}).get("breakpoints", [])
step("setBreakpoints", r.get("success"), line=line, verified=[b.get("verified") for b in bps])

r = dap.request("configurationDone", timeout=60)
step("configurationDone", r.get("success"))
t_attach_done = round(time.monotonic() - t_attach0, 1)

# ---------- 4. first bp hit ----------
evt = wait_event_or_none(dap, lambda e: e.get("event") == "stopped"
                         and e.get("body", {}).get("reason") in ("breakpoint", "step", "exception"),
                         300)
t_hit1 = round(time.monotonic() - t_attach0, 1)
hit_ok = evt is not None and evt["body"]["reason"] == "breakpoint"
step("bp_hit_1", hit_ok, attach_setup_s=t_attach_done, attach_to_hit_s=t_hit1,
     reason=evt and evt["body"].get("reason"))

vars_out = {}
if hit_ok:
    tid = evt["body"].get("threadId")
    r = dap.request("stackTrace", {"threadId": tid, "levels": 5})
    frames = r.get("body", {}).get("stackFrames", [])
    top = frames[0] if frames else {}
    step("stackTrace", bool(frames), top_name=top.get("name"))
    if frames:
        r = dap.request("scopes", {"frameId": top["id"]})
        scopes = r.get("body", {}).get("scopes", [])
        for sc in scopes:
            r2 = dap.request("variables", {"variablesReference": sc["variablesReference"]})
            for v in r2.get("body", {}).get("variables", []):
                if v.get("name") in ("Counter", "Doubled", "Note", "S", "DeltaTime"):
                    vars_out[v["name"]] = v.get("value")
        step("frame_vars", bool(vars_out), vars=vars_out)

# ---------- 5. continue -> 2nd hit ----------
if hit_ok:
    dap.request("continue", {"threadId": evt["body"].get("threadId")})
    evt2 = wait_event_or_none(dap, lambda e: e.get("event") == "stopped"
                              and e.get("body", {}).get("reason") == "breakpoint", 120)
    step("bp_hit_2", evt2 is not None)
    if evt2:
        # settle window for RSS plateau while stopped at bp
        time.sleep(20)
        # clear bp then continue (detach hygiene per lldb H10 lesson)
        r = dap.request("setBreakpoints", {"source": {"path": SRC}, "breakpoints": []})
        step("bp_clear", r.get("success"))
        dap.request("continue", {"threadId": evt2["body"].get("threadId")})

# ---------- 6. detach ----------
t_det0 = time.monotonic()
r = dap.request("disconnect", {"terminateDebuggee": False}, timeout=150)
t_det = round(time.monotonic() - t_det0, 1)
step("disconnect", r.get("success"), detach_s=t_det)

# ---------- 7. UE survival ----------
tc0 = tick_count()
time.sleep(8)
alive = ue.poll() is None
tc1 = tick_count()
step("ue_survives_detach", alive and tc1 > tc0, ticks_before=tc0, ticks_after=tc1)

res["outcome"] = "PASS" if all(s["ok"] for s in res["steps"]) else "PARTIAL"
res["boot_s"] = t_boot
res["attach_setup_s"] = t_attach_done
res["attach_to_first_hit_s"] = t_hit1 if hit_ok else None
json.dump(res, open(OUT, "w"), indent=1)
print("OUTCOME:", res["outcome"], flush=True)

samp_stop.set(); time.sleep(1.5)
tr.kill()
subprocess.run(["taskkill", "/F", "/T", "/PID", str(ue.pid)], capture_output=True)

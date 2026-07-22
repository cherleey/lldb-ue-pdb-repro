#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H3 — 헤드리스 launch 총합 계측 (portable m_probe 적응: 이 머신 경로 + 패치 lldb22 + configurable bp timeout).
64GB대 4.03(no-bp)/6.34GB(bp) 비교가능 재현. UnrealEditor-Cmd -nullrhi 를 패치 lldb-dap 아래 launch, 5s 샘플 CSV(flush).
env: ADE_M_TAG / ADE_M_BP(dap|none|shlib) / ADE_M_SETTINGS(JSON, LOD ON) / ADE_M_SETTLE_S / ADE_M_BP_TIMEOUT
card: ade-32gb-realbed-validate / worker ade3."""
import subprocess, json, os, sys, time, re, threading, ctypes
ADE = r"C:\Users\user\ade-poc"
os.environ.setdefault("ADE_LLDB_DAP", r"D:\llvm-rnd\build\bin\lldb-dap.exe")
sys.path.insert(0, ADE)
import ade_dap as D
D.LLDB_DAP = os.environ["ADE_LLDB_DAP"]

UE_ROOT = os.environ.get("ADE_UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8")
UE_CMD = os.path.join(UE_ROOT, r"Engine\Binaries\Win64\UnrealEditor-Cmd.exe")
UPROJECT = os.path.join(ADE, r"ue\AdePoc\AdePoc.uproject")
SRC = os.path.join(ADE, r"ue\AdePoc\Source\AdePoc\AdePoc.cpp")
UE_ARGS = [UPROJECT, "-nullrhi", "-unattended", "-nosound", "-NOSPLASH"]
TAG = os.environ.get("ADE_M_TAG", "realbed_h3_dap")
try:
    SETTINGS = json.loads(os.environ.get("ADE_M_SETTINGS", "[]"))
except Exception:
    SETTINGS = []
RESULT = os.path.join(ADE, f"{TAG}_result.json")
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
BP_TIMEOUT = int(os.environ.get("ADE_M_BP_TIMEOUT", "300"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "4.0"))


class MEMSTAT(ctypes.Structure):
    _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def sysmem():
    m = MEMSTAT(); m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    GB = 1024.0 ** 3
    return {"load_pct": m.dwMemoryLoad, "avail_phys_gb": round(m.ullAvailPhys / GB, 2),
            "avail_pagefile_gb": round(m.ullAvailPageFile / GB, 2),
            "total_pagefile_gb": round(m.ullTotalPageFile / GB, 2)}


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


def main():
    stop = threading.Event()
    rows = []
    csv_fh = open(CSV, "w", encoding="utf-8")
    csv_fh.write("t_s,load_pct,avail_phys_gb,avail_pagefile_gb,ue_rss_gb,lldbdap_rss_gb\n"); csv_fh.flush()
    t_start = time.monotonic()

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1)
            s = sysmem()
            ue = rss_gb("UnrealEditor-Cmd.exe")
            ld = rss_gb("lldb-dap.exe")
            rows.append({"t_s": el, **s, "ue_rss_gb": ue, "lldbdap_rss_gb": ld})
            csv_fh.write(f"{el},{s['load_pct']},{s['avail_phys_gb']},{s['avail_pagefile_gb']},{ue},{ld}\n")
            csv_fh.flush()
            # 가드: avail<4GB 시 probe 프로세스만 kill (가드 발동 = fit-FAIL 신호)
            if s["avail_phys_gb"] < GUARD_GB:
                for nm in ("UnrealEditor-Cmd.exe", "UnrealEditor.exe", "lldb-dap.exe"):
                    subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(5)

    th = threading.Thread(target=sampler, daemon=True); th.start()

    res = {"tag": TAG, "settings": SETTINGS, "bp_line": TICKBP, "lldb_dap": D.LLDB_DAP,
           "outcome": None, "seconds": None, "checks": {}, "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    dap = None
    log_fh = open(os.path.join(ADE, f"{TAG}_log.txt"), "w", encoding="utf-8")
    try:
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_lldbdap_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-m", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        BP_MODE = os.environ.get("ADE_M_BP", "dap")
        SHLIB = os.environ.get("ADE_M_SHLIB", "UnrealEditor-AdePoc.dll")
        launch_args = {"program": UE_CMD, "args": UE_ARGS, "cwd": os.path.dirname(UE_CMD),
                       "stopOnEntry": False, "initCommands": SETTINGS}
        if BP_MODE == "shlib":
            launch_args["preRunCommands"] = [f'breakpoint set --file AdePoc.cpp --line {TICKBP} --shlib {SHLIB}']
        lseq = dap.send("launch", launch_args)
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=600)
        res["evidence"]["reached_initialized_s"] = round(time.monotonic() - t_start, 1)
        if BP_MODE == "dap":
            dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                           "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=60)
        dap.request("configurationDone", timeout=60)
        try: dap.wait_response(lseq, timeout=600)
        except TimeoutError: pass
        if BP_MODE == "none":
            settle_s = int(os.environ.get("ADE_M_SETTLE_S", "200"))
            time.sleep(settle_s)
            if dap.alive:
                res["outcome"] = "NO_BP_PLATEAU"
            else:
                res["outcome"] = "DIED_during_settle"
                res["errors"].append("adapter not alive after settle window")
            res["seconds"] = round(time.monotonic() - t_start, 1)
        else:
            st = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=BP_TIMEOUT)
            res["outcome"] = "SURVIVED_to_bp"
            res["seconds"] = round(time.monotonic() - t_start, 1)
            res["evidence"]["tick_reached_s"] = res["seconds"]
            tid = st["body"].get("threadId") or 1
            fr = dap.request("stackTrace", {"threadId": tid, "levels": 3}).get("body", {}).get("stackFrames", [])
            res["evidence"]["stack_top"] = [(f.get("name"), f.get("line")) for f in fr[:2]]
            res["checks"]["bp_hit"] = bool(st["body"].get("reason") == "breakpoint")
        try: dap.request("disconnect", {"terminateDebuggee": True}, timeout=30)
        except TimeoutError: pass
    except Exception as e:
        res["outcome"] = res["outcome"] or ("DIED:" + type(e).__name__)
        res["seconds"] = round(time.monotonic() - t_start, 1)
        res["errors"].append(f"{type(e).__name__}: {e}")
        try:
            res["evidence"]["lldbdap_stderr_tail"] = open(os.path.join(ADE, f"{TAG}_lldbdap_stderr.txt"),
                                                          encoding="utf-8", errors="replace").read()[-800:]
        except Exception:
            pass
    finally:
        stop.set(); time.sleep(0.2); csv_fh.close()
        if dap:
            try: dap.t.kill()
            except Exception: pass
        for nm in ("UnrealEditor-Cmd.exe", "UnrealEditor.exe", "CrashReportClient.exe", "lldb-dap.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)

    if rows:
        res["evidence"]["min_avail_phys_gb"] = min(r["avail_phys_gb"] for r in rows)
        res["evidence"]["min_avail_pagefile_gb"] = min(r["avail_pagefile_gb"] for r in rows)
        res["evidence"]["max_load_pct"] = max(r["load_pct"] for r in rows)
        res["evidence"]["last_rows"] = rows[-4:]
        res["evidence"]["peak_lldbdap_rss_gb"] = max((r["lldbdap_rss_gb"] or 0) for r in rows)
        res["evidence"]["peak_ue_rss_gb"] = max((r["ue_rss_gb"] or 0) for r in rows)
        # steady lldb RSS = 마지막 40s 평균 (플래토)
        tail = [r for r in rows if r["t_s"] >= (rows[-1]["t_s"] - 40)]
        vals = [r["lldbdap_rss_gb"] for r in tail if r["lldbdap_rss_gb"]]
        res["evidence"]["steady_lldbdap_rss_gb"] = round(sum(vals) / len(vals), 2) if vals else None
    res["evidence"]["sample_count"] = len(rows)
    res["evidence"]["guard_gb"] = GUARD_GB
    res["evidence"]["guard_killed"] = any(r["avail_phys_gb"] < GUARD_GB for r in rows)
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log_fh.close()
    print(json.dumps({"tag": TAG, "outcome": res["outcome"], "seconds": res["seconds"],
                      "checks": res["checks"],
                      "reached_initialized_s": res["evidence"].get("reached_initialized_s"),
                      "tick_reached_s": res["evidence"].get("tick_reached_s"),
                      "peak_lldbdap_rss_gb": res["evidence"].get("peak_lldbdap_rss_gb"),
                      "steady_lldbdap_rss_gb": res["evidence"].get("steady_lldbdap_rss_gb"),
                      "peak_ue_rss_gb": res["evidence"].get("peak_ue_rss_gb"),
                      "min_avail_phys_gb": res["evidence"].get("min_avail_phys_gb"),
                      "guard_killed": res["evidence"].get("guard_killed"),
                      "errors": res["errors"][:2]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

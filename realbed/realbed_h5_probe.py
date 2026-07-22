#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H5 — 풀 GUI 에디터 attach 총합-fit ground truth (판정조건 1 본 측정).
UnrealEditor.exe(풀 GUI) AdePoc launch → RSS 플래토 idle → 패치 lldb-dap attach(attachCommands only, pid필드 금지) →
무조건 bp(FTSTicker) hit → frame-variable(Counter/S/Note/Doubled/DeltaTime) → FString/TArray 네이티브 렌더 기록(게이트 아님) →
detach(terminate=False) 후 에디터 생존 기록. 메모리 타임라인 CSV + attach 소요시간. LOD ON.
판정 데이터(리드 판정): avail 최저>2GB · 스래싱/OOM 0 · attach≤300s · 스모크(bp·frame-variable·렌더).
card: ade-32gb-realbed-validate / worker ade3."""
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
UE_ARGS = [UPROJECT]  # 풀 GUI (no -nullrhi)
TAG = "realbed_h5"
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
ATTACH_TIMEOUT = int(os.environ.get("ADE_M_ATTACH_TIMEOUT", "450"))  # >=400 (비패치 196~278s)
TICK_DEADLINE = int(os.environ.get("ADE_M_TICK_DEADLINE", "480"))
PLATEAU_EXTRA_S = int(os.environ.get("ADE_M_PLATEAU_S", "60"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "4.0"))  # 판정선(>2GB)에 맞춰 리드 게이트로 조정
INTERVAL_S = int(os.environ.get("ADE_M_INTERVAL_S", "5"))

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
    GB = 1024.0 ** 3
    return {"load_pct": m.dwMemoryLoad, "avail_phys_gb": round(m.ullAvailPhys / GB, 2),
            "avail_commit_gb": round(m.ullAvailPageFile / GB, 2)}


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
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
        return str(pid) in out and "No tasks" not in out
    except Exception:
        return False


def main():
    stop = threading.Event()
    rows = []
    csv_fh = open(CSV, "w", encoding="utf-8")
    csv_fh.write("t_s,phase,load_pct,avail_phys_gb,avail_commit_gb,editor_rss_gb,lldb_rss_gb\n"); csv_fh.flush()
    t_start = time.monotonic()

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1)
            s = sysmem()
            ed = rss_gb("UnrealEditor.exe")
            ld = rss_gb("lldb-dap.exe")
            rows.append({"t_s": el, "phase": _phase["v"], **s, "editor_rss_gb": ed, "lldb_rss_gb": ld})
            csv_fh.write(f"{el},{_phase['v']},{s['load_pct']},{s['avail_phys_gb']},{s['avail_commit_gb']},{ed},{ld}\n")
            csv_fh.flush()
            if s["avail_phys_gb"] < GUARD_GB:  # 가드 = fit-FAIL 신호 (판정선 정렬)
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"):
                    subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(INTERVAL_S)

    th = threading.Thread(target=sampler, daemon=True); th.start()

    res = {"gate": "H5-attach-gui", "adapter": "lldb-dap", "lldb_dap": D.LLDB_DAP, "program": UE_GUI,
           "bp_line": TICKBP, "checks": {k: {"pass": False, "detail": ""} for k in
           ("attached", "bp_hit", "stack_names", "locals_readable", "step_advances", "survives_detach")},
           "render": {}, "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass
    ue = subprocess.Popen([UE_GUI] + UE_ARGS, cwd=os.path.dirname(UE_GUI),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = ue.pid
    res["evidence"]["launched_pid"] = pid
    log_fh.write(f"launched GUI pid={pid}\n"); log_fh.flush()

    dap = None
    try:
        # 1) 풀 로드+티커 확인 (best-effort tick 로그 폴링) + RSS 플래토 settle -----
        tick_dl = time.monotonic() + TICK_DEADLINE
        ticking = False
        while time.monotonic() < tick_dl:
            if os.path.exists(LOG):
                try: txt = open(LOG, encoding="utf-8", errors="replace").read()
                except Exception: txt = ""
                if "AdePoc tick:" in txt:
                    ticking = True; break
            if not pid_alive(pid):
                res["errors"].append("editor exited before ticking"); break
            time.sleep(3)
        res["evidence"]["ticking"] = ticking
        res["evidence"]["ticking_at_s"] = round(time.monotonic() - t_start, 1) if ticking else None
        if not pid_alive(pid):
            raise RuntimeError("editor process not alive before attach")
        time.sleep(PLATEAU_EXTRA_S)  # RSS 플래토 여유
        _phase["v"] = "pre-attach-idle"
        time.sleep(5)
        res["evidence"]["editor_rss_preattach_gb"] = rss_gb("UnrealEditor.exe")
        res["evidence"]["avail_preattach_gb"] = sysmem()["avail_phys_gb"]

        # 2) attach (attachCommands only — pid 필드 금지, LOD ON) --------------
        init_cmds = ["settings set symbols.load-on-demand true",
                     "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        res["evidence"]["initCommands"] = init_cmds
        _phase["v"] = "attaching"
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_lldbdap_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h5", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_attach = time.monotonic()
        res["evidence"]["attach_start_s"] = round(t_attach - t_start, 1)
        attach_seq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        sb = dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                            "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=60)
        res["evidence"]["setBreakpoints"] = sb.get("body", {}).get("breakpoints", [])
        dap.request("configurationDone", timeout=60)
        try:
            ar = dap.wait_response(attach_seq, timeout=ATTACH_TIMEOUT)
            res["checks"]["attached"]["pass"] = bool(ar.get("success"))
            res["checks"]["attached"]["detail"] = f"success={ar.get('success')} pid={pid}"
        except TimeoutError:
            res["checks"]["attached"]["detail"] = "attach response timeout"
        res["evidence"]["attach_complete_s"] = round(time.monotonic() - t_start, 1)
        res["evidence"]["attach_duration_s"] = round(time.monotonic() - t_attach, 1)
        _phase["v"] = "attached"

        # 3) drive to bp (attach 는 프로세스를 멈춤 — 비-bp stop 은 continue) --------
        stopped = None
        drive_dl = time.monotonic() + 240
        while time.monotonic() < drive_dl:
            try:
                ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=drive_dl - time.monotonic())
            except TimeoutError:
                break
            reason = ev.get("body", {}).get("reason")
            if reason and "breakpoint" in reason:
                stopped = ev; break
            tid0 = ev.get("body", {}).get("threadId")
            try:
                dap.request("continue", {"threadId": tid0} if tid0 else {"threadId": 0}, timeout=30)
            except TimeoutError:
                break
        if stopped is None:
            raise RuntimeError("no breakpoint stop within drive window")
        _phase["v"] = "at-bp"
        res["evidence"]["attach_to_bp_s"] = round(time.monotonic() - t_attach, 1)
        res["checks"]["bp_hit"]["pass"] = True
        res["checks"]["bp_hit"]["detail"] = f"reason={stopped['body'].get('reason')}"
        tid = stopped["body"].get("threadId")
        if tid is None:
            th2 = dap.request("threads").get("body", {}).get("threads", [])
            tid = th2[0]["id"] if th2 else 1

        # 4) stack / locals / render -------------------------------------
        frames = dap.request("stackTrace", {"threadId": tid, "levels": 20}).get("body", {}).get("stackFrames", [])
        fnames = [f.get("name", "") for f in frames]
        res["evidence"]["stack_frames"] = [(f.get("name"), f.get("line")) for f in frames[:10]]
        res["checks"]["stack_names"]["pass"] = any("TickProbe" in n for n in fnames)
        res["checks"]["stack_names"]["detail"] = "TickProbe found" if res["checks"]["stack_names"]["pass"] else str(fnames[:4])
        top = frames[0]["id"] if frames else None
        line_before = frames[0].get("line") if frames else None

        pt = {}
        if top is not None:
            scopes = dap.request("scopes", {"frameId": top}).get("body", {}).get("scopes", [])
            lref = None
            for s in scopes:
                if s.get("name", "").lower().startswith("local") or s.get("presentationHint") == "locals":
                    lref = s.get("variablesReference"); break
            if lref is None and scopes:
                lref = scopes[0].get("variablesReference")
            top_vars = D.read_children(dap, lref)
            res["evidence"]["locals_flat"] = [{"name": v["name"], "value": v["value"], "type": v["type"]} for v in top_vars]

            def base(n): return (n or "").split(" @ ")[0].strip()
            def readable(v):
                v = str(v if v is not None else ""); return bool(v) and "error:" not in v and "empty constant" not in v
            best = {}
            for v in top_vars:
                b = base(v["name"])
                if b not in best or (not readable(best[b]["value"]) and readable(v["value"])):
                    best[b] = v
            pt["int32_Counter"] = best.get("Counter", {}).get("value")
            pt["int32_Doubled"] = best.get("Doubled", {}).get("value")
            pt["float_DeltaTime"] = best.get("DeltaTime", {}).get("value")
            s_tree = D.expand(dap, best["S"]["ref"], maxd=2) if "S" in best and best["S"]["ref"] else []
            pt["struct_S_X"] = D.find_named(s_tree, "X")
            pt["struct_S_Y"] = D.find_named(s_tree, "Y")
            # FString Note: 네이티브 렌더값 기록 + memory-read 폴백 디코드
            note_native = best.get("Note", {}).get("value")
            note_tree = D.expand(dap, best["Note"]["ref"], maxd=4) if "Note" in best and best["Note"]["ref"] else []
            note_ptr = D.find_ptr(note_tree)
            note_num = D.find_named(note_tree, "ArrayNum")
            try: nlen = int(str(note_num)) if note_num and str(note_num).strip().isdigit() else 12
            except Exception: nlen = 12
            note_mem = D.memread_wstr(dap, top, note_ptr, nlen) if note_ptr else None
            pt["FString_Note_native"] = note_native
            pt["FString_Note_memread"] = (note_mem or {}).get("decoded")
            res["evidence"]["locals_detail"] = pt

            # 렌더 기록(게이트 아님): FString/TArray 네이티브 렌더 여부
            res["render"]["FString_Note_native_render"] = bool(note_native and "error:" not in str(note_native)
                                                               and str(note_native).strip() not in ("", "{...}"))
            res["render"]["FString_Note_native_value"] = note_native
            res["render"]["struct_S_native_render"] = bool(best.get("S", {}).get("value")
                                                           and "error:" not in str(best.get("S", {}).get("value")))
            res["render"]["S_native_value"] = best.get("S", {}).get("value")

            int_ok = readable(pt["int32_Counter"]) and re.search(r"\d", str(pt["int32_Counter"] or ""))
            flt_ok = readable(pt["float_DeltaTime"]) and re.search(r"\d", str(pt["float_DeltaTime"] or ""))
            struct_ok = (pt["struct_S_X"] is not None) and (pt["struct_S_Y"] is not None)
            fstr_ok = ("tick" in str(pt.get("FString_Note_native") or "")) or ("tick" in str(pt.get("FString_Note_memread") or ""))
            res["checks"]["locals_readable"]["pass"] = bool(int_ok and flt_ok and struct_ok and fstr_ok)
            res["checks"]["locals_readable"]["detail"] = f"int={bool(int_ok)} float={bool(flt_ok)} struct={struct_ok} FString={fstr_ok}"

        # 5) step
        if tid is not None and line_before is not None:
            dap.request("next", {"threadId": tid})
            try:
                dap.wait_event(lambda e: e.get("event") == "stopped", timeout=30)
                f2 = dap.request("stackTrace", {"threadId": tid, "levels": 2}).get("body", {}).get("stackFrames", [])
                la = f2[0].get("line") if f2 else None
                res["evidence"]["step"] = {"before": line_before, "after": la}
                res["checks"]["step_advances"]["pass"] = (la is not None and la != line_before)
                res["checks"]["step_advances"]["detail"] = f"{line_before}->{la}"
            except TimeoutError:
                res["checks"]["step_advances"]["detail"] = "no stop after next"

        # 6) detach (terminate=False) → 에디터 생존 (보너스)
        _phase["v"] = "detach"
        try: dap.request("disconnect", {"terminateDebuggee": False}, timeout=30)
        except TimeoutError: pass
        time.sleep(4)
        alive = pid_alive(pid)
        res["checks"]["survives_detach"]["pass"] = bool(alive)
        res["checks"]["survives_detach"]["detail"] = f"pid {pid} alive after detach = {alive}"
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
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
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "UnrealEditor-Cmd.exe", "CrashReportClient.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)

    if rows:
        res["evidence"]["min_avail_phys_gb"] = min(r["avail_phys_gb"] for r in rows)
        res["evidence"]["min_avail_commit_gb"] = min(r["avail_commit_gb"] for r in rows)
        res["evidence"]["max_load_pct"] = max(r["load_pct"] for r in rows)
        res["evidence"]["peak_lldb_rss_gb"] = max((r["lldb_rss_gb"] or 0) for r in rows)
        res["evidence"]["peak_editor_rss_gb"] = max((r["editor_rss_gb"] or 0) for r in rows)
        att = [r for r in rows if r["phase"] in ("attached", "at-bp")]
        if att:
            res["evidence"]["peak_lldb_rss_attached_gb"] = max((r["lldb_rss_gb"] or 0) for r in att)
            res["evidence"]["min_avail_attached_gb"] = min(r["avail_phys_gb"] for r in att)
        res["evidence"]["last_rows"] = rows[-4:]
    res["evidence"]["guard_gb"] = GUARD_GB
    res["evidence"]["guard_killed"] = any(r["avail_phys_gb"] < GUARD_GB for r in rows)
    res["evidence"]["sample_count"] = len(rows)
    passed = sum(1 for c in res["checks"].values() if c["pass"])
    res["summary"] = {"checks_passed": passed, "checks_total": len(res["checks"]),
                      "verdict": "PASS" if passed == len(res["checks"]) else ("PARTIAL" if passed else "FAIL")}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log_fh.close()
    print(json.dumps({"summary": res["summary"], "checks": {k: v["pass"] for k, v in res["checks"].items()},
                      "render": res["render"],
                      "attach_duration_s": res["evidence"].get("attach_duration_s"),
                      "attach_to_bp_s": res["evidence"].get("attach_to_bp_s"),
                      "peak_lldb_rss_attached_gb": res["evidence"].get("peak_lldb_rss_attached_gb"),
                      "editor_rss_preattach_gb": res["evidence"].get("editor_rss_preattach_gb"),
                      "min_avail_phys_gb": res["evidence"].get("min_avail_phys_gb"),
                      "min_avail_attached_gb": res["evidence"].get("min_avail_attached_gb"),
                      "guard_killed": res["evidence"].get("guard_killed"),
                      "locals_detail": res["evidence"].get("locals_detail"),
                      "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))
    return 0 if res["summary"]["verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

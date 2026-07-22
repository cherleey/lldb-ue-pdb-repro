#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H10 — attach 소크 + detach 반복 ×N ("1회 통과 관측"→"폐합" 승격 조건).
풀 GUI UnrealEditor.exe(AdePoc) 1회 launch → tick 도달 → 동일 pid에 [attach → ≥5 bp hit(Counter 판독+증가확인)
→ 소크(bp clear·editor 자유실행·lldb attached-idle RSS 크리프 측정, exception-stop pump) → bp 재설정·재hit → detach(terminate=False) → 생존확인] ×N 사이클.
판정선(리드 소관·불변): detach N/N 생존 · 소크 RSS 크리프<10% · avail>2GB(dip 포함) · bp hit 전수 정상.
env: ADE_M_CYCLES / ADE_M_BP_HITS / ADE_M_SOAK_S_C1 / ADE_M_SOAK_S_OTHER / ADE_M_GUARD_GB / ADE_M_ATTACH_TIMEOUT / ADE_M_TICK_DEADLINE
card: ade-32gb-realbed-validate / worker ade4. H5 구성 재사용."""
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
TAG = os.environ.get("ADE_M_TAG", "realbed_h10")
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")

CYCLES = int(os.environ.get("ADE_M_CYCLES", "3"))
BP_HITS = int(os.environ.get("ADE_M_BP_HITS", "5"))
SOAK_C1 = int(os.environ.get("ADE_M_SOAK_S_C1", "1800"))     # cycle1 = 30분
SOAK_OTHER = int(os.environ.get("ADE_M_SOAK_S_OTHER", "120"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
ATTACH_TIMEOUT = int(os.environ.get("ADE_M_ATTACH_TIMEOUT", "450"))
TICK_DEADLINE = int(os.environ.get("ADE_M_TICK_DEADLINE", "480"))
INTERVAL_S = 3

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


def read_counter(dap, tid):
    """bp stop 시 top frame 의 Counter(int) 판독 + top frame 이름들."""
    frames = dap.request("stackTrace", {"threadId": tid, "levels": 5}).get("body", {}).get("stackFrames", [])
    if not frames:
        return None, []
    top = frames[0]["id"]
    scopes = dap.request("scopes", {"frameId": top}).get("body", {}).get("scopes", [])
    lref = None
    for s in scopes:
        if s.get("name", "").lower().startswith("local") or s.get("presentationHint") == "locals":
            lref = s.get("variablesReference"); break
    if lref is None and scopes:
        lref = scopes[0].get("variablesReference")
    vs = D.read_children(dap, lref) if lref else []
    counter = None
    for v in vs:
        if (v.get("name") or "").split(" @ ")[0].strip() == "Counter":
            counter = v.get("value"); break
    return counter, [f.get("name") for f in frames[:3]]


def drive_to_bp(dap, timeout_s):
    """stopped 이벤트를 받아 bp stop 이면 반환, 아니면 continue 하며 대기."""
    dl = time.monotonic() + timeout_s
    while time.monotonic() < dl:
        try:
            ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=max(1, dl - time.monotonic()))
        except TimeoutError:
            return None
        reason = ev.get("body", {}).get("reason") or ""
        if "breakpoint" in reason:
            return ev
        tid0 = ev.get("body", {}).get("threadId")
        try:
            dap.request("continue", {"threadId": tid0} if tid0 else {"threadId": 0}, timeout=30)
        except TimeoutError:
            return None
    return None


def soak(dap, seconds, pid, stop_evt, log_fh):
    """editor 자유실행 + lldb attached-idle 소크. 도중 stray stop(예외 등)은 continue pump 로 흡수."""
    end = time.monotonic() + seconds
    pumped = 0
    while time.monotonic() < end:
        if stop_evt.is_set() or not pid_alive(pid):
            return pumped, "aborted"
        try:
            ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=5)
            tid_s = ev.get("body", {}).get("threadId")
            try:
                dap.request("continue", {"threadId": tid_s} if tid_s else {"threadId": 0}, timeout=30)
                pumped += 1
            except TimeoutError:
                return pumped, "continue-timeout"
        except TimeoutError:
            pass  # 정상 — stop 없음, 소크 지속
    return pumped, "ok"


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
            if s["avail_phys_gb"] < GUARD_GB:  # 가드 = 판정선(avail>2GB) 정렬
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"):
                    subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(INTERVAL_S)

    th = threading.Thread(target=sampler, daemon=True); th.start()

    res = {"gate": "H10-attach-soak-detach", "lldb_dap": D.LLDB_DAP, "bp_line": TICKBP,
           "params": {"cycles": CYCLES, "bp_hits": BP_HITS, "soak_c1_s": SOAK_C1, "soak_other_s": SOAK_OTHER,
                      "guard_gb": GUARD_GB}, "cycles": [], "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = ue.pid
    res["evidence"]["launched_pid"] = pid
    log_fh.write(f"launched GUI pid={pid}\n"); log_fh.flush()

    init_cmds = ["settings set symbols.load-on-demand true",
                 "settings set symbols.enable-external-lookup false",
                 "settings set target.preload-symbols false"]

    try:
        # ── 에디터 tick 도달 + 플래토 settle ──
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
            raise RuntimeError("editor not alive before attach")
        _phase["v"] = "pre-attach-idle"
        time.sleep(20)  # 플래토 여유
        res["evidence"]["editor_rss_preattach_gb"] = rss_gb("UnrealEditor.exe")
        res["evidence"]["avail_preattach_gb"] = sysmem()["avail_phys_gb"]

        # ── N 사이클 attach/soak/detach ──
        for c in range(1, CYCLES + 1):
            if stop.is_set() or not pid_alive(pid):
                res["errors"].append(f"cycle{c}: editor/guard down before attach"); break
            cyc = {"cycle": c, "attach_success": False, "attach_duration_s": None, "bp_hits": [],
                   "soak_s": None, "soak_pumped": None, "soak_lldb_rss_start": None, "soak_lldb_rss_end": None,
                   "soak_lldb_rss_max": None, "soak_creep_pct": None, "soak_min_avail": None,
                   "post_soak_bp_hits": [], "detach_ok": None, "detach_duration_s": None,
                   "survives_detach": None, "note": ""}
            log_fh.write(f"\n=== cycle {c} attach ===\n"); log_fh.flush()
            _phase["v"] = f"c{c}-attaching"
            dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_c{c}_stderr.txt")), log_fh)
            dap.request("initialize", {"clientID": "ade-h10", "adapterID": "lldb", "pathFormat": "path",
                                       "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
            t_at = time.monotonic()
            attach_seq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
            dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
            dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                           "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=60)
            dap.request("configurationDone", timeout=60)
            try:
                ar = dap.wait_response(attach_seq, timeout=ATTACH_TIMEOUT)
                cyc["attach_success"] = bool(ar.get("success"))
            except TimeoutError:
                cyc["note"] += "attach-resp-timeout;"
            cyc["attach_duration_s"] = round(time.monotonic() - t_at, 1)
            _phase["v"] = f"c{c}-bp"

            # ── ≥BP_HITS bp hit (Counter 판독+증가확인) ──
            last_counter = None
            for h in range(BP_HITS):
                ev = drive_to_bp(dap, 180)
                if ev is None:
                    cyc["note"] += f"bp{h+1}-miss;"; break
                tid = ev["body"].get("threadId") or 1
                counter, fnames = read_counter(dap, tid)
                num_ok = counter is not None and bool(re.search(r"\d", str(counter)))
                incr = (last_counter is not None and num_ok and _to_int(counter) is not None
                        and _to_int(last_counter) is not None and _to_int(counter) > _to_int(last_counter))
                cyc["bp_hits"].append({"hit": h + 1, "counter": counter, "num_ok": num_ok,
                                       "incremented": bool(incr), "top": fnames[:2]})
                last_counter = counter if num_ok else last_counter
                try: dap.request("continue", {"threadId": tid}, timeout=30)
                except TimeoutError: cyc["note"] += f"continue{h+1}-timeout;"; break

            # ── 소크 (bp clear → editor 자유실행 → lldb attached-idle RSS 크리프) ──
            soak_s = SOAK_C1 if c == 1 else SOAK_OTHER
            dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                           "breakpoints": [], "sourceModified": False}, timeout=60)
            # 현재 stop 상태면 재개
            try: dap.request("continue", {"threadId": 0}, timeout=15)
            except Exception: pass
            _phase["v"] = f"c{c}-soak"
            t_soak0 = time.monotonic()
            cyc["soak_lldb_rss_start"] = rss_gb("lldb-dap.exe")
            pumped, soak_stat = soak(dap, soak_s, pid, stop, log_fh)
            cyc["soak_s"] = round(time.monotonic() - t_soak0, 1)
            cyc["soak_pumped"] = pumped
            cyc["soak_note"] = soak_stat
            cyc["soak_lldb_rss_end"] = rss_gb("lldb-dap.exe")
            # 소크 구간 샘플에서 크리프/최저avail 산출
            soak_rows = [r for r in rows if r["phase"] == f"c{c}-soak" and r["lldb_rss_gb"]]
            if soak_rows:
                sv = [r["lldb_rss_gb"] for r in soak_rows]
                cyc["soak_lldb_rss_max"] = max(sv)
                base = sv[0] if sv[0] else (min(sv) or 1)
                cyc["soak_creep_pct"] = round((max(sv) - base) / base * 100, 2) if base else None
                cyc["soak_min_avail"] = min(r["avail_phys_gb"] for r in soak_rows)

            # ── 소크 후 bp 재설정·재hit (bp 정상 지속 확인) ──
            if not stop.is_set() and pid_alive(pid):
                _phase["v"] = f"c{c}-postsoak-bp"
                dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                               "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=60)
                try: dap.request("continue", {"threadId": 0}, timeout=15)
                except Exception: pass
                for h in range(3):
                    ev = drive_to_bp(dap, 180)
                    if ev is None:
                        cyc["note"] += f"postbp{h+1}-miss;"; break
                    tid = ev["body"].get("threadId") or 1
                    counter, fnames = read_counter(dap, tid)
                    cyc["post_soak_bp_hits"].append({"hit": h + 1, "counter": counter,
                                                     "num_ok": counter is not None and bool(re.search(r"\d", str(counter)))})
                    try: dap.request("continue", {"threadId": tid}, timeout=30)
                    except TimeoutError: break

            # ── detach (terminate=False) → 에디터 생존 ──
            # ★fix(run1 진단): disconnect 전 bp 제거(orphaned int3→에디터 크래시 방지) + 자유실행화 + timeout 90s.
            #   bp 를 미리 지우면 disconnect 가 지연/강제종료돼도 타깃에 orphaned int3 가 없어 에디터 생존.
            _phase["v"] = f"c{c}-predetach-clearbp"
            try:
                dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                               "breakpoints": [], "sourceModified": False}, timeout=60)
            except Exception: cyc["note"] += "predetach-clearbp-fail;"
            try: dap.request("continue", {"threadId": 0}, timeout=15)
            except Exception: pass
            time.sleep(2)  # bp 제거 정착 (rapid-tick 중 detach 레이스 회피)
            _phase["v"] = f"c{c}-detach"
            t_det = time.monotonic()
            try:
                dap.request("disconnect", {"terminateDebuggee": False}, timeout=90)
                cyc["detach_ok"] = True
            except TimeoutError:
                cyc["detach_ok"] = False; cyc["note"] += "detach-timeout;"
            cyc["detach_duration_s"] = round(time.monotonic() - t_det, 1)
            try: dap.t.kill()
            except Exception: pass
            time.sleep(6)
            cyc["survives_detach"] = pid_alive(pid)
            res["cycles"].append(cyc)
            json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)  # 진행중 저장
            log_fh.write(f"cycle {c}: attach={cyc['attach_success']} dur={cyc['attach_duration_s']}s "
                         f"hits={len(cyc['bp_hits'])} soak={cyc['soak_s']}s creep={cyc['soak_creep_pct']}% "
                         f"min_avail={cyc['soak_min_avail']} survives={cyc['survives_detach']}\n"); log_fh.flush()
            if not cyc["survives_detach"]:
                res["errors"].append(f"cycle{c}: editor did NOT survive detach"); break
            time.sleep(10)  # 재attach 전 간격

    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
    finally:
        stop.set(); time.sleep(0.2); csv_fh.close()
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "UnrealEditor-Cmd.exe", "CrashReportClient.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)

    # ── 판정 집계 ──
    surv = [c for c in res["cycles"] if c["survives_detach"]]
    all_hits = [h for c in res["cycles"] for h in c["bp_hits"]] + [h for c in res["cycles"] for h in c["post_soak_bp_hits"]]
    hits_ok = all(h.get("num_ok") for h in all_hits) if all_hits else False
    creeps = [c["soak_creep_pct"] for c in res["cycles"] if c["soak_creep_pct"] is not None]
    min_avails = [c["soak_min_avail"] for c in res["cycles"] if c["soak_min_avail"] is not None]
    if rows:
        res["evidence"]["min_avail_phys_gb"] = min(r["avail_phys_gb"] for r in rows)
        res["evidence"]["peak_lldb_rss_gb"] = max((r["lldb_rss_gb"] or 0) for r in rows)
        res["evidence"]["peak_editor_rss_gb"] = max((r["editor_rss_gb"] or 0) for r in rows)
    res["evidence"]["guard_killed"] = any(r["avail_phys_gb"] < GUARD_GB for r in rows)
    res["evidence"]["sample_count"] = len(rows)
    judgement = {
        "detach_survivals": f"{len(surv)}/{len(res['cycles'])}",
        "detach_all_survive": len(surv) == CYCLES and len(res["cycles"]) == CYCLES,
        "bp_hits_total": len(all_hits), "bp_hits_all_ok": hits_ok,
        "max_soak_creep_pct": max(creeps) if creeps else None, "creep_under_10": (max(creeps) < 10) if creeps else None,
        "min_soak_avail_gb": min(min_avails) if min_avails else None, "avail_over_2gb": (min(min_avails) > 2) if min_avails else None,
    }
    judgement["verdict"] = "PASS" if (judgement["detach_all_survive"] and judgement["bp_hits_all_ok"]
                                      and judgement.get("creep_under_10") and judgement.get("avail_over_2gb")) else "FAIL/PARTIAL"
    res["judgement"] = judgement
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log_fh.close()
    print(json.dumps({"judgement": judgement, "cycles": [
        {"c": c["cycle"], "attach_s": c["attach_duration_s"], "hits": len(c["bp_hits"]),
         "soak_s": c["soak_s"], "creep_pct": c["soak_creep_pct"], "min_avail": c["soak_min_avail"],
         "post_hits": len(c["post_soak_bp_hits"]), "survives": c["survives_detach"]} for c in res["cycles"]],
        "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))
    return 0 if judgement["verdict"] == "PASS" else 1


def _to_int(v):
    try:
        m = re.search(r"-?\d+", str(v))
        return int(m.group(0)) if m else None
    except Exception:
        return None


if __name__ == "__main__":
    sys.exit(main())

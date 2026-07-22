#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H15 — detach-AV(0xC0000005) 정밀 재현: run1 조건 (25분 소크 + uncleared bp disconnect).

H10 run1 에서 liblldb 내부 AV crash-on-disconnect 관측(1/6, 미재현). run1 정확 재현:
  attach → 5 bp hit → 소크 25분(bp clear·자유실행) → bp 재설정 + 3 hit(uncleared) → disconnect(terminate=false,
  timeout 150s, ★force-kill 금지) → **크래시핸들러 감시**(seq disconnect 직후 'PLEASE submit a bug report'/
  'Exception Code: 0xC0000005'/liblldb 백트레이스 — H10 run1 좌표). 재현=트리거 특정(업스트림 승격) / 미재현=재현율 갱신.

AV 감지: disconnect 를 async 전송 후 (a) 크래시 시그니처 로그 출현 (b) lldb-dap 프로세스 사멸 (c) disconnect 응답
  중 먼저 오는 것 폴링(~2s) → AV 를 150s 대기 없이 조기 포착. force-kill 은 관측 종료 후 finally 정리에서만.

env: ADE_H15_RUN(run1/run2) · ADE_M_PRESOAK_S(기본 1500=25분) · ADE_M_DISC_TIMEOUT(기본 150). guard 2.0.
card ade-32gb-realbed-validate / 워커 ade4-h2. 리드 pane-29fvqb8-4."""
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
RUN = os.environ.get("ADE_H15_RUN", "run1")
TAG = f"realbed_h15_{RUN}"
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
STDERR_TXT = os.path.join(ADE, f"{TAG}_stderr.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
PRESOAK_S = int(os.environ.get("ADE_M_PRESOAK_S", "1500"))   # 25분
DISC_TIMEOUT = int(os.environ.get("ADE_M_DISC_TIMEOUT", "150"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
ATTACH_TIMEOUT = 450
CRASH_SIGS = ("PLEASE submit a bug report", "Exception Code: 0xC0000005", "crash backtrace", "0xC0000005")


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


def lldbdap_alive():
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq lldb-dap.exe", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return "lldb-dap.exe" in out
    except Exception:
        return False


def tick_count():
    try: return open(LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except Exception: return -1


def scan_crash(paths):
    """로그 파일들에서 크래시 시그니처 스캔 → (detected, excerpt_lines)."""
    hits = []
    for p in paths:
        try:
            txt = open(p, encoding="utf-8", errors="replace").read()
        except Exception:
            continue
        for sig in CRASH_SIGS:
            if sig in txt:
                idx = txt.find(sig)
                excerpt = txt[max(0, idx - 200):idx + 1500]
                hits.append({"file": os.path.basename(p), "sig": sig, "excerpt": excerpt})
                break
    return (len(hits) > 0, hits)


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


def set_bp(dap, on):
    dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                   "breakpoints": ([{"line": TICKBP}] if on else []), "sourceModified": False}, timeout=120)


def main():
    res = {"gate": "H15-detach-AV-repro", "run": RUN, "presoak_s": PRESOAK_S, "disc_timeout": DISC_TIMEOUT,
           "crash_signatures": list(CRASH_SIGS), "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    stop = threading.Event(); rows = []
    csv_fh = open(CSV, "w", encoding="utf-8")
    csv_fh.write("t_s,phase,avail_phys_gb,editor_rss_gb,lldb_rss_gb,tick_count\n"); csv_fh.flush()
    t_start = time.monotonic(); _phase = {"v": "launch"}

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1); av = sysmem()
            ed = rss_gb("UnrealEditor.exe"); ld = rss_gb("lldb-dap.exe"); tc = tick_count()
            rows.append({"t_s": el, "phase": _phase["v"], "avail": av, "ed": ed, "ld": ld, "tc": tc})
            csv_fh.write(f"{el},{_phase['v']},{av},{ed},{ld},{tc}\n"); csv_fh.flush()
            if av is not None and av < GUARD_GB:
                for nm in ("lldb-dap.exe", "UnrealEditor.exe"):
                    subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(5)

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
        time.sleep(25)
        init_cmds = ["settings set symbols.load-on-demand true", "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        _phase["v"] = "attaching"
        dap = D.Dap(D.PipeTransport(stderr_log=STDERR_TXT), log_fh)
        dap.request("initialize", {"clientID": "ade-h15", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_at = time.monotonic()
        aseq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        set_bp(dap, True); dap.request("configurationDone", timeout=60)
        try: dap.wait_response(aseq, timeout=ATTACH_TIMEOUT)
        except TimeoutError: pass
        res["evidence"]["attach_duration_s"] = round(time.monotonic() - t_at, 1)

        # 5 bp hit
        _phase["v"] = "hits-pre"
        hits1 = 0
        for h in range(5):
            ev = drive_to_bp(dap, 180)
            if ev is None: res["errors"].append(f"pre-bp{h+1}-miss"); break
            hits1 += 1
            tid = ev["body"].get("threadId") or 1
            try: dap.request("continue", {"threadId": tid}, timeout=30)
            except TimeoutError: break
        res["evidence"]["hits_pre_soak"] = hits1

        # 소크 25분 (bp clear·자유실행, run1 방식)
        _phase["v"] = "soak"
        set_bp(dap, False)
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        ed_soak_start = rss_gb("lldb-dap.exe")
        soak_end = time.monotonic() + PRESOAK_S
        while time.monotonic() < soak_end and not stop.is_set():
            if not pid_alive(pid): res["errors"].append("editor died during soak"); break
            try:
                ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=5)
                ts = ev.get("body", {}).get("threadId")
                try: dap.request("continue", {"threadId": ts} if ts else {"threadId": 0}, timeout=30)
                except TimeoutError: break
            except TimeoutError: pass
        ed_soak_end = rss_gb("lldb-dap.exe")
        res["evidence"]["soak_actual_s"] = round(PRESOAK_S if time.monotonic() >= soak_end else (time.monotonic() - (soak_end - PRESOAK_S)), 1)
        res["evidence"]["lldb_rss_soak_start_gb"] = ed_soak_start
        res["evidence"]["lldb_rss_soak_end_gb"] = ed_soak_end
        if ed_soak_start and ed_soak_end:
            res["evidence"]["lldb_rss_creep_pct"] = round((ed_soak_end - ed_soak_start) / ed_soak_start * 100, 1)

        # bp 재설정 + 3 hit (★이후 uncleared)
        _phase["v"] = "hits-post"
        set_bp(dap, True)
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        hits2 = 0
        for h in range(3):
            ev = drive_to_bp(dap, 180)
            if ev is None: res["errors"].append(f"post-bp{h+1}-miss"); break
            hits2 += 1
            tid = ev["body"].get("threadId") or 1
            try: dap.request("continue", {"threadId": tid}, timeout=30)
            except TimeoutError: break
        res["evidence"]["hits_post_soak"] = hits2
        time.sleep(3)
        tick_before = tick_count(); res["evidence"]["tick_before"] = tick_before

        # ── ★ uncleared bp disconnect (async 전송 + AV 조기 폴링, force-kill 금지) ──
        _phase["v"] = "disconnect"
        log_fh.write(f"\n>>> DISCONNECT (uncleared bp, after {PRESOAK_S}s soak + {hits1}+{hits2} hits, timeout={DISC_TIMEOUT}s)\n"); log_fh.flush()
        t_d = time.monotonic()
        dseq = dap.send("disconnect", {"terminateDebuggee": False})
        disc_ok = None; av_detected = False; av_hits = []; how = None
        dl = t_d + DISC_TIMEOUT
        while time.monotonic() < dl:
            # (a) 응답 도착?
            try:
                dap.wait_response(dseq, timeout=2); disc_ok = True; how = "response"; break
            except TimeoutError:
                pass
            # (b) 크래시 시그니처?
            det, hh = scan_crash([LOG_TXT, STDERR_TXT])
            if det:
                av_detected = True; av_hits = hh; how = "crash-signature"; break
            # (c) lldb-dap 사멸?
            if not lldbdap_alive():
                how = "lldbdap-died"; break
        disc_dur = round(time.monotonic() - t_d, 1)
        # 사후 재스캔 (크래시가 사멸 직전 로그 flush 됐을 수 있음)
        time.sleep(2)
        det2, hh2 = scan_crash([LOG_TXT, STDERR_TXT])
        if det2: av_detected = True; av_hits = hh2
        res["evidence"]["disconnect_success"] = disc_ok
        res["evidence"]["disconnect_duration_s"] = disc_dur
        res["evidence"]["disconnect_terminated_by"] = how
        res["evidence"]["lldbdap_alive_after_disconnect"] = lldbdap_alive()
        res["evidence"]["av_crash_detected"] = av_detected
        res["evidence"]["av_crash_hits"] = [{"file": h["file"], "sig": h["sig"]} for h in av_hits]
        if av_hits:
            open(os.path.join(ADE, f"{TAG}_crash_excerpt.txt"), "w", encoding="utf-8").write(
                "\n\n---\n\n".join(f"[{h['file']}] sig={h['sig']}\n{h['excerpt']}" for h in av_hits))
        log_fh.write(f"<<< disconnect success={disc_ok} dur={disc_dur}s by={how} av={av_detected}\n"); log_fh.flush()

        # 관측 40s (force-kill 안 함) — 에디터 생존/tick/int3 원복
        _phase["v"] = "observe"
        obs = []; t_o = time.monotonic()
        while time.monotonic() - t_o < 40 and not stop.is_set():
            obs.append({"dt": round(time.monotonic() - t_o, 1), "editor_alive": pid_alive(pid),
                        "lldbdap_alive": lldbdap_alive(), "tick": tick_count()})
            time.sleep(5)
        res["evidence"]["post_detach_obs"] = obs
        tick_after = obs[-1]["tick"] if obs else tick_before
        res["evidence"]["tick_after"] = tick_after
        res["evidence"]["tick_advanced"] = (tick_after > tick_before) if (tick_before >= 0 and tick_after >= 0) else None
        res["evidence"]["editor_alive_after"] = obs[-1]["editor_alive"] if obs else None

        # ── verdict (선고정 경계 — 리드 판정) ──
        if av_detected:
            res["verdict"] = f"★AV 재현: liblldb crash-on-disconnect(0xC0000005) — 트리거 특정(25분소크+uncleared bp disconnect). disc {disc_dur}s by={how}. editor_alive={res['evidence']['editor_alive_after']}"
        elif disc_ok and disc_dur <= 30:
            res["verdict"] = f"AV 미재현·정상 detach: disc {disc_dur}s(≤30s)·tick {tick_before}->{tick_after}·int3 원복(기능적) — 재현율 갱신"
        elif disc_ok:
            res["verdict"] = f"AV 미재현·지연 detach: disc {disc_dur}s(30~150s) 완료 — 세션누적 latency(운용제약)"
        else:
            res["verdict"] = f"미해결: disc timeout>{DISC_TIMEOUT}s(응답무·크래시무·lldb {'생존' if lldbdap_alive() else '사멸'}) by={how}"
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
    finally:
        stop.set(); time.sleep(0.3); csv_fh.close()
        if rows:
            res["evidence"]["min_avail_phys_gb"] = min((r["avail"] for r in rows if r["avail"] is not None), default=None)
            res["evidence"]["guard_killed"] = any((r["avail"] is not None and r["avail"] < GUARD_GB) for r in rows)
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
                      "av_crash_detected": res["evidence"].get("av_crash_detected"),
                      "disconnect_duration_s": res["evidence"].get("disconnect_duration_s"),
                      "disconnect_terminated_by": res["evidence"].get("disconnect_terminated_by"),
                      "hits": f"{res['evidence'].get('hits_pre_soak')}+{res['evidence'].get('hits_post_soak')}",
                      "soak_actual_s": res["evidence"].get("soak_actual_s"),
                      "lldb_rss_creep_pct": res["evidence"].get("lldb_rss_creep_pct"),
                      "tick_advanced": res["evidence"].get("tick_advanced"),
                      "editor_alive_after": res["evidence"].get("editor_alive_after"),
                      "min_avail_phys_gb": res["evidence"].get("min_avail_phys_gb"),
                      "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

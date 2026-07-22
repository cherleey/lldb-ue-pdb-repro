#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H10d — run1 disconnect 이상(>30s) 재현 시도 (귀책 최종확정).
run1 실패상태를 관측가능하게 재현: attach→5 bp hit→소크(bp clear·자유실행)→bp 재설정·3 hit→
  ★disconnect(terminate=false, uncleared bp, timeout 150s, force-kill 안 함) → 소요시간·에디터 tick 지속 관측.
H10c(짧은세션)=0.1s 였음. 이 테스트가 disconnect 지연/hang 을 재현하면 세션누적 latency(운용제약/결함),
아니면 run1 >30s 는 probe 아티팩트(30s 과소+force-kill)로 귀결.
env: ADE_M_PRESOAK_S(기본 300) / ADE_M_DISC_TIMEOUT(기본 150). card: ade-32gb-realbed-validate / ade4."""
import subprocess, json, os, sys, time, re, ctypes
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
TAG = "realbed_h10d"
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
PRESOAK_S = int(os.environ.get("ADE_M_PRESOAK_S", "300"))
DISC_TIMEOUT = int(os.environ.get("ADE_M_DISC_TIMEOUT", "150"))
ATTACH_TIMEOUT = 450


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


def lldbdap_alive():
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq lldb-dap.exe", "/NH"], capture_output=True, text=True, timeout=15).stdout
        return "lldb-dap.exe" in out
    except Exception: return False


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


def main():
    res = {"gate": "H10d-run1-disconnect-repro", "presoak_s": PRESOAK_S, "disc_timeout": DISC_TIMEOUT,
           "evidence": {}, "errors": []}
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
            if tick_count() >= 8: break   # 안정 ticking = AdePoc 모듈 로드완료(심볼해상 빠름)
            if not pid_alive(pid): raise RuntimeError("editor exited pre-attach")
            time.sleep(3)
        time.sleep(25)  # 부팅/심볼 정착 여유 (setBreakpoints 스캔 안정)
        init_cmds = ["settings set symbols.load-on-demand true", "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h10d", "adapterID": "lldb", "pathFormat": "path",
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

        # 5 bp hit
        for h in range(5):
            ev = drive_to_bp(dap, 180)
            if ev is None: res["errors"].append(f"bp{h+1}-miss"); break
            tid = ev["body"].get("threadId") or 1
            try: dap.request("continue", {"threadId": tid}, timeout=30)
            except TimeoutError: break
        # 소크 (bp clear·자유실행, run1 방식)
        dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"}, "breakpoints": [], "sourceModified": False}, timeout=120)
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        soak_end = time.monotonic() + PRESOAK_S
        while time.monotonic() < soak_end:
            if not pid_alive(pid): break
            try:
                ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=5)
                ts = ev.get("body", {}).get("threadId")
                try: dap.request("continue", {"threadId": ts} if ts else {"threadId": 0}, timeout=30)
                except TimeoutError: break
            except TimeoutError: pass
        # bp 재설정 + 3 hit (run1 post-soak 방식) — ★이후 bp 미제거
        dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                       "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=120)
        try: dap.request("continue", {"threadId": 0}, timeout=15)
        except Exception: pass
        for h in range(3):
            ev = drive_to_bp(dap, 180)
            if ev is None: break
            tid = ev["body"].get("threadId") or 1
            try: dap.request("continue", {"threadId": tid}, timeout=30)
            except TimeoutError: break
        time.sleep(3)
        tick_before = tick_count(); res["evidence"]["tick_before"] = tick_before

        # ★ run1 재현: disconnect(terminate=false, uncleared bp, timeout 150s, NO force-kill)
        log_fh.write(f"\n>>> DISCONNECT (uncleared bp, after {PRESOAK_S}s soak+8 hits, timeout={DISC_TIMEOUT}s)\n"); log_fh.flush()
        t_d = time.monotonic(); disc_ok = None
        try:
            dap.request("disconnect", {"terminateDebuggee": False}, timeout=DISC_TIMEOUT); disc_ok = True
        except TimeoutError: disc_ok = False
        disc_dur = round(time.monotonic() - t_d, 1)
        res["evidence"]["disconnect_success"] = disc_ok
        res["evidence"]["disconnect_duration_s"] = disc_dur
        res["evidence"]["lldbdap_alive_after_disconnect"] = lldbdap_alive()
        log_fh.write(f"<<< disconnect success={disc_ok} dur={disc_dur}s\n"); log_fh.flush()
        # 관측 30s (force-kill 안 함)
        obs = []; t_o = time.monotonic()
        while time.monotonic() - t_o < 30:
            obs.append({"dt": round(time.monotonic() - t_o, 1), "alive": pid_alive(pid), "tick": tick_count()})
            time.sleep(5)
        res["evidence"]["post_detach_obs"] = obs
        tick_after = obs[-1]["tick"] if obs else tick_before
        res["evidence"]["tick_after"] = tick_after
        res["evidence"]["tick_advanced"] = (tick_after > tick_before) if (tick_before >= 0 and tick_after >= 0) else None
        res["evidence"]["editor_alive_after"] = obs[-1]["alive"] if obs else None
        # 판정 (리드 경계)
        if disc_ok and disc_dur <= 30:
            res["verdict"] = f"run1 이상 미재현: disconnect {disc_dur}s(≤30s)+에디터 tick {tick_before}->{tick_after} → run1 >30s 는 probe 아티팩트(30s 과소+force-kill), lldb 정상(a)"
        elif disc_ok:
            res["verdict"] = f"세션누적 지연 재현: disconnect {disc_dur}s(30~150s) 완료 → 운용제약(detach timeout 넉넉히), int3 원복={res['evidence']['tick_advanced']}"
        else:
            res["verdict"] = f"run1 hang 재현: disconnect >{DISC_TIMEOUT}s → lldb-dap 세션누적 detach 결함 → 업스트림"
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        log_fh.write("\n[EXC]\n" + traceback.format_exc())
    finally:
        if dap:
            try: dap.t.kill()
            except Exception: pass
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "CrashReportClientEditor.exe", "CrashReportClient.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
        json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        log_fh.close()
    print(json.dumps({"verdict": res.get("verdict"), "disconnect_success": res["evidence"].get("disconnect_success"),
                      "disconnect_duration_s": res["evidence"].get("disconnect_duration_s"),
                      "tick_before": res["evidence"].get("tick_before"), "tick_after": res["evidence"].get("tick_after"),
                      "tick_advanced": res["evidence"].get("tick_advanced"), "editor_alive_after": res["evidence"].get("editor_alive_after"),
                      "errors": res["errors"][:2]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

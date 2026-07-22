#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H10c — detach 귀책 타깃 실험 (리드 게이트 Q1/Q2).
Q1: disconnect(terminate=false)가 uncleared bp + rapid-tick 하에 진짜 hang 인가 vs 단지 느린가.
Q2: 완료된 detach 가 bp site(int3)를 원복해 에디터가 계속 tick 하는가(lldb 정상) vs 크래시(lldb 결함).
설계: 에디터 launch→attach→bp 1회 hit→continue(★bp 미제거)→disconnect(terminate=false, timeout 150s, ★force-kill 안 함)
      → disconnect 완료여부·소요시간 + detach 후 30s 에디터 생존·tick 지속(AdePoc.log tick 카운트 증가) 관측.
card: ade-32gb-realbed-validate / worker ade4."""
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
TAG = "realbed_h10c"
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
TICKBP = D.bp_line(SRC, ">>>TICKBP<<<")
DISCONNECT_TIMEOUT = int(os.environ.get("ADE_M_DISC_TIMEOUT", "150"))
TICK_DEADLINE = int(os.environ.get("ADE_M_TICK_DEADLINE", "480"))
ATTACH_TIMEOUT = int(os.environ.get("ADE_M_ATTACH_TIMEOUT", "450"))
GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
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
        out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
        return str(pid) in out and "No tasks" not in out
    except Exception:
        return False


def tick_count():
    """AdePoc.log 의 'AdePoc tick:' 발생수 = 에디터 tick 진행 지표."""
    try:
        return open(LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except Exception:
        return -1


def lldbdap_alive():
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq lldb-dap.exe", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
        return "lldb-dap.exe" in out
    except Exception:
        return False


def crashreporter_alive():
    """CrashReportClientEditor 잔여 = 에디터 크래시 확증 (run1 확증방식 재사용)."""
    try:
        out = subprocess.run(["tasklist", "/FI", "imagename eq CrashReportClientEditor.exe", "/NH"],
                             capture_output=True, text=True, timeout=15).stdout
        return "CrashReportClientEditor" in out
    except Exception:
        return False


def main():
    res = {"gate": "H10c-detach-attribution", "questions": {"Q1_hang_vs_slow": None, "Q2_int3_restored": None},
           "lldb_dap": D.LLDB_DAP, "bp_line": TICKBP, "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    log_fh = open(LOG_TXT, "w", encoding="utf-8")
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    pid = ue.pid
    res["evidence"]["launched_pid"] = pid
    dap = None
    try:
        # tick 도달
        tdl = time.monotonic() + TICK_DEADLINE
        ticking = False
        while time.monotonic() < tdl:
            if tick_count() > 0: ticking = True; break
            if not pid_alive(pid): res["errors"].append("editor exited pre-attach"); break
            time.sleep(3)
        res["evidence"]["ticking_preattach"] = ticking
        if not pid_alive(pid): raise RuntimeError("editor not alive before attach")
        time.sleep(15)

        # attach (bp 1회 hit, ★clear 안 함)
        init_cmds = ["settings set symbols.load-on-demand true",
                     "settings set symbols.enable-external-lookup false",
                     "settings set target.preload-symbols false"]
        _phase["v"] = "attaching"
        dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, f"{TAG}_stderr.txt")), log_fh)
        dap.request("initialize", {"clientID": "ade-h10c", "adapterID": "lldb", "pathFormat": "path",
                                   "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
        t_at = time.monotonic()
        attach_seq = dap.send("attach", {"attachCommands": [f"process attach --pid {pid}"], "initCommands": init_cmds})
        dap.wait_event(lambda e: e.get("event") == "initialized", timeout=ATTACH_TIMEOUT)
        dap.request("setBreakpoints", {"source": {"path": SRC, "name": "AdePoc.cpp"},
                                       "breakpoints": [{"line": TICKBP}], "sourceModified": False}, timeout=60)
        dap.request("configurationDone", timeout=60)
        try: dap.wait_response(attach_seq, timeout=ATTACH_TIMEOUT)
        except TimeoutError: pass
        res["evidence"]["attach_duration_s"] = round(time.monotonic() - t_at, 1)

        # bp 1회 hit (bp 살아있음 확인)
        _phase["v"] = "drive-to-bp"
        dl = time.monotonic() + 200
        hit = None
        while time.monotonic() < dl:
            try: ev = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=max(1, dl - time.monotonic()))
            except TimeoutError: break
            if "breakpoint" in (ev.get("body", {}).get("reason") or ""): hit = ev; break
            t0 = ev.get("body", {}).get("threadId")
            try: dap.request("continue", {"threadId": t0} if t0 else {"threadId": 0}, timeout=30)
            except TimeoutError: break
        res["evidence"]["bp_hit"] = hit is not None
        if hit:
            tid = hit["body"].get("threadId") or 1
            frames = dap.request("stackTrace", {"threadId": tid, "levels": 3}).get("body", {}).get("stackFrames", [])
            res["evidence"]["bp_stack_top"] = frames[0].get("name") if frames else None
            # continue → 프로세스 running, ★bp 유지(clear 안 함)
            try: dap.request("continue", {"threadId": tid}, timeout=30)
            except TimeoutError: pass

        time.sleep(3)
        tick_before = tick_count()
        res["evidence"]["tick_count_before_disconnect"] = tick_before
        res["evidence"]["editor_rss_before_gb"] = rss_gb("UnrealEditor.exe")

        # ★ disconnect(terminate=false, bp 미제거, timeout 150s, force-kill 안 함) ──
        _phase["v"] = "disconnect-uncleared-bp"
        log_fh.write(f"\n>>> DISCONNECT (uncleared bp, timeout={DISCONNECT_TIMEOUT}s) at tick={tick_before}\n"); log_fh.flush()
        t_disc = time.monotonic()
        disc_ok = None
        try:
            dap.request("disconnect", {"terminateDebuggee": False}, timeout=DISCONNECT_TIMEOUT)
            disc_ok = True
        except TimeoutError:
            disc_ok = False
        disc_dur = round(time.monotonic() - t_disc, 1)
        res["evidence"]["disconnect_success"] = disc_ok
        res["evidence"]["disconnect_duration_s"] = disc_dur
        res["evidence"]["lldbdap_alive_after_disconnect"] = lldbdap_alive()
        log_fh.write(f"<<< DISCONNECT done: success={disc_ok} dur={disc_dur}s lldbdap_alive={res['evidence']['lldbdap_alive_after_disconnect']}\n"); log_fh.flush()

        # ── detach 후 30s: 에디터 생존 + tick 지속 관측 (★force-kill 안 함) ──
        _phase["v"] = "post-detach-observe"
        obs = []
        t_obs = time.monotonic()
        while time.monotonic() - t_obs < 30:
            obs.append({"dt_s": round(time.monotonic() - t_obs, 1), "editor_alive": pid_alive(pid),
                        "tick_count": tick_count(), "editor_rss_gb": rss_gb("UnrealEditor.exe"),
                        "crashreporter": crashreporter_alive()})
            time.sleep(5)
        res["evidence"]["post_detach_obs"] = obs
        tick_after = obs[-1]["tick_count"] if obs else tick_before
        alive_after = obs[-1]["editor_alive"] if obs else False
        res["evidence"]["tick_count_after_30s"] = tick_after
        res["evidence"]["editor_alive_after_30s"] = alive_after
        tick_advanced = (tick_after > tick_before) if (tick_before >= 0 and tick_after >= 0) else None
        res["evidence"]["tick_advanced_after_detach"] = tick_advanced

        # ── 판정 (Q1/Q2, 리드 선고정 경계: ≤30s 정상 / 30~150s 지연 / 150s hang) ──
        crashrep = any(o.get("crashreporter") for o in obs)
        res["evidence"]["crashreporter_seen"] = crashrep
        if disc_ok:
            if disc_dur <= 30:
                res["questions"]["Q1_hang_vs_slow"] = f"정상 detach: {disc_dur}s (≤30s)"
                band = "normal"
            else:
                res["questions"]["Q1_hang_vs_slow"] = f"완료되나 지연: {disc_dur}s (30~150s)"
                band = "slow"
            crashed = crashrep or (not alive_after)
            if alive_after and tick_advanced and not crashrep:
                res["questions"]["Q2_int3_restored"] = f"YES — 완료된 detach 가 int3 원복, 에디터 tick 지속(before={tick_before}→after={tick_after}) (lldb 정상, cdb/VS 동등)"
                if band == "normal":
                    res["verdict"] = f"lldb 정상(a): uncleared bp detach 도 int3 원복+생존, disconnect {disc_dur}s(≤30s). run1 실패 = probe force-kill(timeout 과소). 운용제약 없음(종료 전 bp 정리는 선택)"
                else:
                    res["verdict"] = f"lldb 정상+지연(a/운용제약): int3 원복+생존하나 disconnect {disc_dur}s(30~150s). verdict 기재: detach 응답 지연 가능→timeout 넉넉히. run1 실패 = probe 30s 과소+force-kill"
            elif crashed and (tick_advanced is False):
                res["questions"]["Q2_int3_restored"] = f"NO — disconnect 성공({disc_dur}s)했으나 에디터 크래시 (CrashReporter={crashrep}, tick before={tick_before}→after={tick_after} 정지) = int3 미원복 lldb 결함"
                res["verdict"] = f"lldb 결함(c): 완료된 detach({disc_dur}s) 후 int3 잔존→크래시 → 업스트림(별개 이슈) + 운용제약(종료 전 bp 정리 필수)"
            else:
                res["questions"]["Q2_int3_restored"] = f"AMBIGUOUS — alive={alive_after} tick_adv={tick_advanced} crashrep={crashrep} (재조사)"
                res["verdict"] = f"부분/모호(재조사): disconnect {disc_dur}s 완료, 그러나 생존/tick 신호 불일치"
        else:
            res["questions"]["Q1_hang_vs_slow"] = f"HANG(b): disconnect >{DISCONNECT_TIMEOUT}s 미완료"
            res["questions"]["Q2_int3_restored"] = f"미관측(detach 미완료). alive={alive_after} tick_adv={tick_advanced} crashrep={crashrep}"
            res["verdict"] = f"lldb-dap 결함(b): disconnect(terminate=false) hang >{DISCONNECT_TIMEOUT}s → 업스트림(별개 이슈) + 운용제약(종료 전 bp 정리)"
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
        for nm in ("UnrealEditor.exe", "UnrealEditor-Cmd.exe", "CrashReportClient.exe", "CrashReportClientEditor.exe", "lldb-dap.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)
        json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
        log_fh.close()
    print(json.dumps({"questions": res["questions"], "verdict": res.get("verdict"),
                      "disconnect_success": res["evidence"].get("disconnect_success"),
                      "disconnect_duration_s": res["evidence"].get("disconnect_duration_s"),
                      "tick_before": res["evidence"].get("tick_count_before_disconnect"),
                      "tick_after_30s": res["evidence"].get("tick_count_after_30s"),
                      "editor_alive_after_30s": res["evidence"].get("editor_alive_after_30s"),
                      "tick_advanced": res["evidence"].get("tick_advanced_after_detach"),
                      "errors": res["errors"][:2]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed H17-CTL — no-lldb 대조 런: 20.2s tick stall 귀책분리 (lldb-wedge vs Niagara-open 자체지연).

동일 드라이버(init_unreal.py, ADE_H16=1)로 Niagara 에디터 create+open 을 **lldb attach 없이** 유발 →
에디터 코어티커 tick(AdePoc.log "AdePoc tick:") 정체 전체 stall + 회복여부 + 드라이버 진행도 실측.
(코어티커=game thread 매프레임 pump → tick freeze = game thread 진짜 블록, focus 무관.)

선고정 판정선(리드):
  대조도 ~20s+ 정체(+driver niagara 에서 멈춤) = Niagara-open 자체 game-thread 블록(디버거 무관 = H17 무사고 유지·표면 축소)
  대조 빠름(<5s급, +driver full_play/PIE 까지 진행) = lldb-유발 stall(경계데이터·조건부사유 유지+업스트림 후보)
  중간값 = raw 보고, 리드 판정. c5 교훈: 대조 전 wedge 단정 금지·실관측·정직 caveat.

guard 2.0(no-lldb 라 미발동 예상). card ade-32gb-realbed-validate / 워커 ade4-h2."""
import subprocess, json, os, sys, time, re, threading, ctypes

ADE = r"C:\Users\user\ade-poc"
UE_ROOT = os.environ.get("ADE_UE_ROOT", r"C:\Program Files\Epic Games\UE_5.8")
UE_GUI = os.path.join(UE_ROOT, r"Engine\Binaries\Win64\UnrealEditor.exe")
UPROJECT = os.path.join(ADE, r"ue\AdePoc\AdePoc.uproject")
LOG = os.path.join(ADE, r"ue\AdePoc\Saved\Logs\AdePoc.log")
FLAG = os.path.join(ADE, "realbed_h17_attach_done.flag")          # 드라이버가 대기하는 동일 FLAG
DRVSTATUS = os.path.join(ADE, "realbed_h17_driver_status.txt")    # 드라이버가 쓰는 동일 status
TAG = "realbed_h17ctl"
CSV = os.path.join(ADE, f"{TAG}_timeseries.csv")
RESULT = os.path.join(ADE, f"{TAG}_result.json")
LOG_TXT = os.path.join(ADE, f"{TAG}_log.txt")

GUARD_GB = float(os.environ.get("ADE_M_GUARD_GB", "2.0"))
TICK_DEADLINE = int(os.environ.get("ADE_M_TICK_DEADLINE", "240"))  # boot+tick 대기 상한
SETTLE_S = int(os.environ.get("ADE_M_SETTLE_S", "15"))             # H17 attach 전 15s settle 재현
OBSERVE_S = int(os.environ.get("ADE_M_OBSERVE_S", "160"))          # FLAG 후 관측창(드라이버 스케줄 t+98 + 회복관측 마진)
POLL_S = 2.0
STALL_NOTE = 20.0  # 참고 임계(early-break 안 함)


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


def sysmem_commit():
    m = MEMSTAT(); m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return round(m.ullAvailPageFile / (1024.0 ** 3), 2)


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


def tick_count():
    try:
        return open(LOG, encoding="utf-8", errors="replace").read().count("AdePoc tick:")
    except Exception:
        return -1


def read_driver_status():
    try:
        return open(DRVSTATUS, encoding="utf-8", errors="replace").read().strip().splitlines()
    except Exception:
        return []


def main():
    for f in (FLAG, DRVSTATUS):
        try: os.remove(f)
        except Exception: pass
    if os.path.exists(LOG):
        try: os.remove(LOG)
        except Exception: pass

    stop = threading.Event(); rows = []
    csv_fh = open(CSV, "w", encoding="utf-8")
    csv_fh.write("t_s,phase,avail_phys_gb,avail_commit_gb,editor_rss_gb,tick_count\n"); csv_fh.flush()
    t_start = time.monotonic()
    _phase = {"v": "launch"}

    def sampler():
        while not stop.is_set():
            el = round(time.monotonic() - t_start, 1)
            av = sysmem(); avc = sysmem_commit(); ed = rss_gb("UnrealEditor.exe"); tc = tick_count()
            rows.append({"t_s": el, "phase": _phase["v"], "avail_phys_gb": av, "avail_commit_gb": avc,
                         "editor_rss_gb": ed, "tick_count": tc})
            csv_fh.write(f"{el},{_phase['v']},{av},{avc},{ed},{tc}\n"); csv_fh.flush()
            if av < GUARD_GB:
                subprocess.run(["taskkill", "/IM", "UnrealEditor.exe", "/F"], capture_output=True, timeout=30)
                stop.set()
            stop.wait(3)

    threading.Thread(target=sampler, daemon=True).start()

    res = {"gate": "H17-CTL-no-lldb-control", "control_for": "H17 20.2s tick stall attribution",
           "no_debugger": True, "guard_gb": GUARD_GB,
           "prefixed_decision": {"~20s+_and_stuck_at_niagara": "Niagara-open-itself blocks game thread (debugger-independent; H17 no-incident holds, surface shrinks)",
                                 "<5s_and_scenarios_proceed": "lldb-induced stall (boundary data; conditional-reason holds + upstream candidate)"},
           "evidence": {}, "errors": []}
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)

    env = dict(os.environ); env["ADE_H16"] = "1"; env["ADE_BLOAT_GB"] = "0"
    ue = subprocess.Popen([UE_GUI, UPROJECT], cwd=os.path.dirname(UE_GUI),
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
    pid = ue.pid; res["evidence"]["launched_pid"] = pid

    try:
        # ── 부팅 + 코어티커 안정 대기 (H17 과 동일: tick>=5 → settle 15s → free-tick 확인) ──
        tdl = time.monotonic() + TICK_DEADLINE
        while time.monotonic() < tdl:
            if tick_count() >= 5: break
            if not pid_alive(pid): res["errors"].append("editor exited before tick"); break
            if stop.is_set(): break
            time.sleep(3)
        boot_tick = tick_count()
        res["evidence"]["tick_at_boot_wait_end"] = boot_tick
        res["evidence"]["t_boot_ticking_s"] = round(time.monotonic() - t_start, 1)
        pre_settle = tick_count()
        time.sleep(SETTLE_S)
        post_settle = tick_count()
        res["evidence"]["ticks_during_settle"] = post_settle - pre_settle  # >0 = free-ticking 확인
        res["evidence"]["free_ticking_before_flag"] = (post_settle - pre_settle) >= 2

        # ── FLAG → 드라이버 시나리오(niagara @t+3, blueprint @t+13, full_play @t+25, pie @t+60/90) ──
        _phase["v"] = "scenarios"
        tick_at_flag = tick_count()
        ed_at_flag = rss_gb("UnrealEditor.exe")
        res["evidence"]["tick_at_flag"] = tick_at_flag
        res["evidence"]["editor_rss_at_flag_gb"] = ed_at_flag
        t_flag = time.monotonic()
        with open(FLAG, "w", encoding="utf-8") as f: f.write("go")

        # ── 관측: 전체 stall + 회복 + 드라이버 진행도 (early-break 없음) ──
        last_tick = tick_at_flag; last_grow = time.monotonic()
        max_stall = 0.0; max_stall_onset_tick = tick_at_flag; max_stall_end_mono = None
        win_end = time.monotonic() + OBSERVE_S
        while time.monotonic() < win_end and not stop.is_set():
            if not pid_alive(pid):
                res["evidence"]["editor_died_during_scenarios"] = True
                break
            tc = tick_count()
            now = time.monotonic()
            if tc > last_tick:
                # tick 성장 → 직전 stall 종료 기록
                if (now - last_grow) >= max_stall:
                    max_stall = now - last_grow
                    max_stall_onset_tick = last_tick
                    max_stall_end_mono = now
                last_tick = tc; last_grow = now
            else:
                gap = now - last_grow
                if gap > max_stall:
                    max_stall = gap; max_stall_onset_tick = last_tick; max_stall_end_mono = None  # 아직 미회복
            time.sleep(POLL_S)

        final_tick = tick_count()
        res["evidence"]["max_tick_stall_s"] = round(max_stall, 1)
        res["evidence"]["max_stall_onset_tick"] = max_stall_onset_tick
        res["evidence"]["max_stall_recovered"] = max_stall_end_mono is not None  # True=stall 후 tick 재개
        res["evidence"]["final_tick"] = final_tick
        res["evidence"]["tick_growth_during_scenarios"] = final_tick - (tick_at_flag or 0)
        # 관측 마지막 ~30s 구간 tick 성장(회복 지표)
        tail = [r["tick_count"] for r in rows if r["phase"] == "scenarios" and r["t_s"] >= (round(time.monotonic() - t_start, 1) - 30)]
        res["evidence"]["tick_growth_last_30s"] = (max(tail) - min(tail)) if len(tail) >= 2 else None
        drv = read_driver_status()
        res["evidence"]["driver_status"] = drv
        # 드라이버가 도달한 시나리오 판별
        reached = {"niagara": any("H17_Niagara" in l or "niagara" in l.lower() for l in drv),
                   "blueprint": any("blueprint" in l.lower() for l in drv),
                   "full_play": any("full_play" in l.lower() for l in drv),
                   "pie": any("pie_" in l.lower() for l in drv),
                   "all_done": any("ALL_SCENARIOS_DONE" in l for l in drv)}
        res["evidence"]["scenarios_reached"] = reached
        # niagara ACTION_OK 시각 (FLAG 감지=ATTACH_DETECTED 기준 상대)
        try:
            t_detect = t_niag = None
            for l in drv:
                parts = l.split(None, 1)
                if len(parts) == 2:
                    ts = float(parts[0]); rest = parts[1]
                    if "ATTACH_DETECTED" in rest: t_detect = ts
                    if "H17_Niagara ACTION_OK" in rest: t_niag = ts
            if t_detect is not None and t_niag is not None:
                res["evidence"]["niagara_open_after_flag_s"] = round(t_niag - t_detect, 1)
        except Exception:
            pass
        res["evidence"]["editor_alive_at_end"] = pid_alive(pid)
        if rows:
            res["evidence"]["min_avail_phys_gb"] = min(r["avail_phys_gb"] for r in rows)
            res["evidence"]["min_avail_commit_gb"] = min(r["avail_commit_gb"] for r in rows)
            scen = [r for r in rows if r["phase"] == "scenarios"]
            res["evidence"]["peak_editor_rss_scenarios_gb"] = max((r["editor_rss_gb"] or 0) for r in scen) if scen else None
            if ed_at_flag is not None and scen:
                res["evidence"]["editor_rss_delta_gb"] = round((res["evidence"]["peak_editor_rss_scenarios_gb"] or 0) - ed_at_flag, 2)
        res["evidence"]["guard_killed"] = any(r["avail_phys_gb"] < GUARD_GB for r in rows)
    except Exception as e:
        import traceback
        res["errors"].append(f"{type(e).__name__}: {e}")
        open(LOG_TXT, "w", encoding="utf-8").write(traceback.format_exc())
    finally:
        stop.set(); time.sleep(0.2); csv_fh.close()
        try: subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30)
        except Exception: pass
        for nm in ("UnrealEditor.exe", "CrashReportClientEditor.exe", "CrashReportClient.exe", "ShaderCompileWorker.exe"):
            subprocess.run(["taskkill", "/IM", nm, "/F"], capture_output=True, timeout=30)

    # ── 자체판정(참고 — 리드 판정 소관) ──
    ev = res["evidence"]
    ms = ev.get("max_tick_stall_s", 0) or 0
    reached = ev.get("scenarios_reached", {})
    proceeded = bool(reached.get("full_play") or reached.get("pie") or reached.get("all_done"))
    stuck = bool(reached.get("niagara")) and not proceeded
    if ms >= 15 and stuck:
        self_verdict = "NIAGARA-OPEN-ITSELF (debugger-independent) — stall 은 lldb 무관, H17 무사고 유지·표면 축소"
    elif ms < 5 and proceeded:
        self_verdict = "LLDB-INDUCED — 대조 무stall+드라이버 진행, H17 stall 은 lldb-유발(경계데이터·업스트림 후보)"
    else:
        self_verdict = f"INTERMEDIATE (max_stall={ms}s, proceeded={proceeded}, stuck={stuck}) — raw 보고, 리드 판정"
    res["self_verdict_NONBINDING"] = self_verdict
    res["summary"] = {
        "max_tick_stall_s": ms,
        "max_stall_recovered": ev.get("max_stall_recovered"),
        "tick_at_flag": ev.get("tick_at_flag"),
        "final_tick": ev.get("final_tick"),
        "tick_growth_during_scenarios": ev.get("tick_growth_during_scenarios"),
        "tick_growth_last_30s": ev.get("tick_growth_last_30s"),
        "scenarios_reached": reached,
        "niagara_open_after_flag_s": ev.get("niagara_open_after_flag_s"),
        "editor_alive_at_end": ev.get("editor_alive_at_end"),
        "editor_rss_delta_gb": ev.get("editor_rss_delta_gb"),
        "min_avail_phys_gb": ev.get("min_avail_phys_gb"),
        "guard_killed": ev.get("guard_killed"),
        "free_ticking_before_flag": ev.get("free_ticking_before_flag"),
        "self_verdict_NONBINDING": self_verdict,
        "driver_status": ev.get("driver_status"),
    }
    json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print(json.dumps(res["summary"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

# ARCHIVED — the H16 post-attach driver that RAN (was AdePoc/Content/Python/init_unreal.py, deleted on
# bed revert). Preserved here as the source basis for H16 numbers (e.g. "camera 6x", "30 py-exceptions").
# ─────────────────────────────────────────────────────────────────────────────────────────────────────
# init_unreal.py — H16 post-attach 표면 드라이버 (ADE_H16=1 일 때만 활성).
# attach_done.flag 가 나타나면(=외부 probe 가 lldb attach 완료) 시나리오를 타임라인으로 실행하고
# 각 단계 성공/실패를 status 파일에 기록. 각 시나리오 try/except (드라이버가 UE 를 죽이지 않게).
# 시나리오: 에셋 생성/저장 · 뷰포트 카메라 · 예외 스톰 · PIE/Simulate 시작/중지.
import os, time, builtins
ADE = r"C:\Users\user\ade-poc"
FLAG = os.path.join(ADE, "realbed_h16_attach_done.flag")
STATUS = os.path.join(ADE, "realbed_h16_driver_status.txt")


def _log(m):
    try:
        with open(STATUS, "a", encoding="utf-8") as f:
            f.write("%.1f %s\n" % (time.time(), m))
    except Exception:
        pass
    try:
        import unreal
        unreal.log("H16DRV: " + m)
    except Exception:
        pass


if os.environ.get("ADE_H16", "") == "1":
    import unreal

    def sc_asset():
        try:
            tools = unreal.AssetToolsHelpers.get_asset_tools()
            fac = unreal.MaterialFactoryNew()
            a = tools.create_asset("H16_Mat_%d" % int(time.time() % 100000), "/Game", unreal.Material, fac)
            ok = unreal.EditorAssetLibrary.save_loaded_asset(a) if a else False
            _log("asset_create_save %s (loads MaterialEditor modules)" % ("OK" if a else "NO_ASSET"))
        except Exception as e:
            _log("asset_create_save FAIL: " + repr(e))

    def sc_camera():
        try:
            ues = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem)
            for i in range(6):
                ues.set_level_viewport_camera_info(unreal.Vector(i * 120.0, i * 60.0, 300.0),
                                                   unreal.Rotator(-20.0, i * 15.0, 0.0))
            _log("camera_move OK")
        except Exception as e:
            _log("camera_move FAIL: " + repr(e))

    def sc_exc():
        try:
            n = 0
            for i in range(30):
                try:
                    raise ValueError("h16 exc %d" % i)
                except ValueError:
                    n += 1
            unreal.log_warning("H16 py-exc storm %d done" % n)
            _log("exceptions OK (%d py-raise/catch)" % n)
        except Exception as e:
            _log("exceptions FAIL: " + repr(e))

    def sc_pie():
        try:
            les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
            les.editor_play_simulate()
            _log("pie_start OK (editor_play_simulate)")
        except Exception as e:
            _log("pie_start FAIL: " + repr(e))

    def sc_pie_stop():
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        for m in ("editor_request_end_play", "editor_end_play"):
            try:
                getattr(les, m)()
                _log("pie_stop OK (%s)" % m); return
            except Exception as e:
                last = repr(e)
        try:
            unreal.EditorLevelLibrary.editor_end_play()
            _log("pie_stop OK (EditorLevelLibrary)"); return
        except Exception as e:
            last = repr(e)
        _log("pie_stop FAIL (all methods): " + last)

    SCHED = [(3.0, "asset", sc_asset), (9.0, "camera", sc_camera), (14.0, "exc", sc_exc),
             (22.0, "pie", sc_pie), (52.0, "pie_stop", sc_pie_stop)]
    _state = {"phase": "wait", "t0": None, "done": set()}

    def _tick(dt):
        now = time.time()
        if _state["phase"] == "wait":
            if os.path.exists(FLAG):
                _state["t0"] = now
                _state["phase"] = "run"
                _log("ATTACH_DETECTED scenarios begin")
        elif _state["phase"] == "run":
            el = now - _state["t0"]
            for (tt, name, fn) in SCHED:
                if el >= tt and name not in _state["done"]:
                    _state["done"].add(name)
                    fn()
            if el > SCHED[-1][0] + 8:
                _state["phase"] = "done"
                _log("ALL_SCENARIOS_DONE")

    try:
        _h = unreal.register_slate_post_tick_callback(_tick)
        builtins._H16_TICK = _h
        _log("H16 driver registered (waiting for attach_done.flag)")
    except Exception as e:
        _log("driver register FAIL: " + repr(e))

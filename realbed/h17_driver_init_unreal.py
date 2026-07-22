# init_unreal.py — H17 post-attach 무거운-표면 드라이버 (ADE_H16=1 일 때 활성; H16 프로토콜 재사용).
# attach_done.flag 감지 후 시나리오 실행. ★c5 교훈: 무엇이 로드되는지 자기주석 금지 — probe 가 DAP module
# 이벤트·심볼로그·RSS 델타로 실관측. 드라이버는 "액션 실행 성공/실패"만 기록.
# 시나리오: Niagara 에디터 열기 · Blueprint 에디터 열기 · full PIE(Play, possess 시도) · PIE Simulate.
import os, time, builtins
ADE = r"C:\Users\user\ade-poc"
FLAG = os.path.join(ADE, "realbed_h17_attach_done.flag")
STATUS = os.path.join(ADE, "realbed_h17_driver_status.txt")


def _log(m):
    try:
        with open(STATUS, "a", encoding="utf-8") as f:
            f.write("%.1f %s\n" % (time.time(), m))
    except Exception:
        pass
    try:
        import unreal
        unreal.log("H17DRV: " + m)
    except Exception:
        pass


if os.environ.get("ADE_H16", "") == "1":
    import unreal

    def _open_asset(name, factory_cls, asset_cls):
        try:
            tools = unreal.AssetToolsHelpers.get_asset_tools()
            fac = factory_cls()
            a = tools.create_asset(name, "/Game", asset_cls, fac)
            if a:
                unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([a])
                _log("open_%s ACTION_OK (create+open_editor)" % name)
            else:
                _log("open_%s NO_ASSET" % name)
        except Exception as e:
            _log("open_%s ACTION_FAIL: %s" % (name, repr(e)))

    def sc_niagara():
        # NiagaraSystem 생성+에디터 열기 (NiagaraEditor 재료화 유발 시도)
        fac = getattr(unreal, "NiagaraSystemFactoryNew", None)
        cls = getattr(unreal, "NiagaraSystem", None)
        if fac and cls:
            _open_asset("H17_Niagara", fac, cls)
        else:
            _log("open_niagara ACTION_FAIL: NiagaraSystemFactoryNew/NiagaraSystem 미노출")

    def sc_blueprint():
        try:
            fac = unreal.BlueprintFactory()
            fac.set_editor_property("parent_class", unreal.Actor)
            tools = unreal.AssetToolsHelpers.get_asset_tools()
            a = tools.create_asset("H17_BP", "/Game", unreal.Blueprint, fac)
            if a:
                unreal.get_editor_subsystem(unreal.AssetEditorSubsystem).open_editor_for_assets([a])
                _log("open_blueprint ACTION_OK")
            else:
                _log("open_blueprint NO_ASSET")
        except Exception as e:
            _log("open_blueprint ACTION_FAIL: " + repr(e))

    def sc_full_play():
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        for m in ("editor_play_in_viewport", "editor_play", "editor_request_play_session"):
            if hasattr(les, m):
                try:
                    getattr(les, m)()
                    _log("full_play ACTION_OK (%s)" % m); return
                except Exception as e:
                    _log("full_play %s FAIL: %s" % (m, repr(e)))
        # 폴백: EditorLevelLibrary 또는 콘솔
        try:
            unreal.SystemLibrary.execute_console_command(unreal.EditorLevelLibrary.get_editor_world(), "PlayInEditor")
            _log("full_play ACTION_OK (console PlayInEditor)"); return
        except Exception as e:
            _log("full_play ACTION_FAIL(all): " + repr(e))

    def sc_pie_simulate():
        try:
            unreal.get_editor_subsystem(unreal.LevelEditorSubsystem).editor_play_simulate()
            _log("pie_simulate ACTION_OK")
        except Exception as e:
            _log("pie_simulate ACTION_FAIL: " + repr(e))

    def sc_pie_stop():
        les = unreal.get_editor_subsystem(unreal.LevelEditorSubsystem)
        for m in ("editor_request_end_play", "editor_end_play"):
            try:
                getattr(les, m)(); _log("pie_stop OK (%s)" % m); return
            except Exception as e:
                last = repr(e)
        _log("pie_stop FAIL: " + last)

    SCHED = [(3.0, "niagara", sc_niagara), (13.0, "blueprint", sc_blueprint),
             (25.0, "full_play", sc_full_play), (55.0, "pie_stop_1", sc_pie_stop),
             (60.0, "pie_simulate", sc_pie_simulate), (90.0, "pie_stop_2", sc_pie_stop)]
    # H17-skip follow-up: env-gated Niagara skip (기본 동작 불변 — env 미설정 시 원래 스케줄)
    if os.environ.get("ADE_H17_SKIP_NIAGARA") == "1":
        SCHED = [s for s in SCHED if s[1] != "niagara"]
        _log("NIAGARA_SKIPPED (env) — BP/full_play/PIE 직행")
    _state = {"phase": "wait", "t0": None, "done": set()}

    def _tick(dt):
        now = time.time()
        if _state["phase"] == "wait":
            if os.path.exists(FLAG):
                _state["t0"] = now; _state["phase"] = "run"; _log("ATTACH_DETECTED scenarios begin")
        elif _state["phase"] == "run":
            el = now - _state["t0"]
            for (tt, name, fn) in SCHED:
                if el >= tt and name not in _state["done"]:
                    _state["done"].add(name); fn()
            if el > SCHED[-1][0] + 8:
                _state["phase"] = "done"; _log("ALL_SCENARIOS_DONE")

    try:
        _h = unreal.register_slate_post_tick_callback(_tick)
        builtins._H17_TICK = _h
        _log("H17 driver registered (waiting for attach_done.flag)")
    except Exception as e:
        _log("driver register FAIL: " + repr(e))

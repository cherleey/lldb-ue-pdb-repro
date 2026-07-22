# ARCHIVED — the H11 synthetic-bloat driver that RAN (was AdePoc/Content/Python/init_unreal.py, deleted
# on bed revert). Preserved as the source basis for H11 editor-RSS inflation (512MB bytearray chunks).
# ─────────────────────────────────────────────────────────────────────────────────────────────────────
# init_unreal.py — PythonScriptPlugin 이 에디터 startup 에 자동 실행하는 프로젝트 훅.
# ADE_BLOAT_GB 만큼 anonymous heap(bytearray zero-fill = RSS 커밋)을 builtins 에 hold → 에디터 RSS 합성 부풀림.
# H11 합성 부풀림 베드 전용. ADE_BLOAT_GB 미설정(=0/빈값) 이면 no-op(정상 에디터).
import os, builtins
try:
    target_gb = float(os.environ.get("ADE_BLOAT_GB", "0") or "0")
except Exception:
    target_gb = 0.0
if target_gb > 0:
    chunk = 512 * 1024 * 1024  # 512MB
    n = int(round(target_gb * (1024 ** 3) / chunk))
    hold = getattr(builtins, "_ADE_BLOAT", None)
    if hold is None:
        hold = []
        builtins._ADE_BLOAT = hold
    for i in range(n):
        hold.append(bytearray(chunk))   # zero-filled = committed pages (RSS)
    held_gb = len(hold) * chunk / (1024 ** 3)
    try:
        import unreal
        unreal.log("ADE_BLOAT held %.2f GB (%d x 512MB), target %.2f GB" % (held_gb, len(hold), target_gb))
    except Exception:
        pass

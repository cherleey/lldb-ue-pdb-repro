#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""realbed_h1_smoke — 패치 lldb22 빌드 스모크 검증
대상: ade-poc\\target\\main.exe (MSVC /Zi PDB). DAP = D:\\llvm-rnd\\build\\bin\\lldb-dap.exe (PYTHON=OFF 빌드).
게이트: bp_hit / stack_names(inner·compute·main) / locals_readable(int·double·string) /
       stl_vector_native_render(std::vector<int> 5원소 네이티브 렌더 = 패치 NativePDB lazy tpi 경로) / step_advances.
card: ade-32gb-realbed-validate / worker ade3. stdlib only."""
import os, sys, json
ADE = r"C:\Users\user\ade-poc"
os.environ.setdefault("ADE_LLDB_DAP", r"D:\llvm-rnd\build\bin\lldb-dap.exe")
sys.path.insert(0, ADE)
import ade_dap as D
D.LLDB_DAP = os.environ["ADE_LLDB_DAP"]

TARGET_DIR = os.path.join(ADE, "target")
PROGRAM = os.path.join(TARGET_DIR, "main.exe")
SRC = os.path.join(TARGET_DIR, "main.cpp")
LOG = os.path.join(ADE, "realbed_h1_smoke_log.txt")
RESULT = os.path.join(ADE, "realbed_h1_smoke_result.json")
BP = D.bp_line(SRC, ">>>BP<<<")

res = {"lldb_dap": D.LLDB_DAP, "bp_line": BP, "gates": {}, "evidence": {}, "errors": []}
log_fh = open(LOG, "w", encoding="utf-8")
dap = None
try:
    dap = D.Dap(D.PipeTransport(stderr_log=os.path.join(ADE, "realbed_h1_smoke_stderr.txt")), log_fh)
    dap.request("initialize", {"clientID": "ade-smoke", "adapterID": "lldb", "pathFormat": "path",
                               "linesStartAt1": True, "columnsStartAt1": True, "supportsVariableType": True}, timeout=60)
    lseq = dap.send("launch", {"program": PROGRAM, "cwd": TARGET_DIR, "stopOnEntry": False})
    dap.wait_event(lambda e: e.get("event") == "initialized", timeout=120)
    dap.request("setBreakpoints", {"source": {"path": SRC, "name": "main.cpp"},
                                   "breakpoints": [{"line": BP}], "sourceModified": False}, timeout=60)
    dap.request("configurationDone", timeout=60)
    try: dap.wait_response(lseq, timeout=120)
    except TimeoutError: pass
    st = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=120)
    res["gates"]["bp_hit"] = (st["body"].get("reason") == "breakpoint")
    tid = st["body"].get("threadId") or 1

    frames = dap.request("stackTrace", {"threadId": tid, "levels": 5}).get("body", {}).get("stackFrames", [])
    names = [f.get("name", "") for f in frames]
    res["evidence"]["stack_top5"] = [(f.get("name"), f.get("line")) for f in frames[:5]]
    def hasfn(n): return any(n in (x or "") for x in names)
    res["gates"]["stack_names"] = hasfn("inner") and hasfn("compute") and hasfn("main")

    top = frames[0]["id"]
    scopes = dap.request("scopes", {"frameId": top}).get("body", {}).get("scopes", [])
    lref = next((s.get("variablesReference") for s in scopes if s.get("name", "").lower().startswith("local")),
                scopes[0].get("variablesReference") if scopes else None)
    locals_nodes = D.expand(dap, lref, maxd=3)
    flat = {}
    def walk(nodes):
        for n in nodes:
            flat[n["name"]] = {"value": n["value"], "type": n["type"], "nchild": len(n.get("children", []))}
            walk(n.get("children", []))
    walk(locals_nodes)
    res["evidence"]["locals"] = flat

    total_ok = "total" in flat
    seed_ok = "seed" in flat
    p_ok = "p" in flat
    label_ok = "label" in flat and "inner-scope" in str(flat["label"]["value"])
    res["gates"]["locals_readable"] = total_ok and seed_ok and p_ok and label_ok

    data_node = next((n for n in locals_nodes if n["name"] == "data"), None)
    vec_vals = None
    vec_native = False
    if data_node:
        kids = data_node.get("children", [])
        vec_vals = [k.get("value") for k in kids if str(k["name"]).startswith("[")]
        vec_native = len(vec_vals) >= 5
    res["evidence"]["data_vector"] = {"value": data_node["value"] if data_node else None,
                                      "type": data_node["type"] if data_node else None,
                                      "elems": vec_vals}
    res["gates"]["stl_vector_native_render"] = vec_native

    before_line = frames[0].get("line")
    dap.request("next", {"threadId": tid}, timeout=30)
    st2 = dap.wait_event(lambda e: e.get("event") == "stopped", timeout=60)
    frames2 = dap.request("stackTrace", {"threadId": tid, "levels": 1}).get("body", {}).get("stackFrames", [])
    after_line = frames2[0].get("line") if frames2 else None
    res["gates"]["step_advances"] = (after_line is not None and after_line != before_line)
    res["evidence"]["step"] = {"before": before_line, "after": after_line}

    try: dap.request("disconnect", {"terminateDebuggee": True}, timeout=30)
    except TimeoutError: pass
except Exception as e:
    res["errors"].append(f"{type(e).__name__}: {e}")
    try:
        res["evidence"]["stderr_tail"] = open(os.path.join(ADE, "realbed_h1_smoke_stderr.txt"),
                                               encoding="utf-8", errors="replace").read()[-800:]
    except Exception:
        pass
finally:
    if dap:
        try: dap.t.kill()
        except Exception: pass
    log_fh.close()

GATES = ["bp_hit", "stack_names", "locals_readable", "stl_vector_native_render", "step_advances"]
res["overall_pass"] = all(res["gates"].get(g) for g in GATES)
json.dump(res, open(RESULT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print(json.dumps({"overall_pass": res["overall_pass"], "gates": res["gates"],
                  "data_vector": res["evidence"].get("data_vector"),
                  "errors": res["errors"][:3]}, ensure_ascii=False, indent=2))

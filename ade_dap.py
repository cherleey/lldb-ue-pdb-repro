#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Shared DAP-over-stdio/TCP client for ade-poc gates (extracted from the proven h2b probe).
Zero human input: a script drives the adapter end-to-end. Stdlib only."""
import subprocess, json, threading, socket, os, time, re

ADE = r"C:\Users\user\ade-poc"
# env overrides let a successor point these at a different LLVM (e.g. llvm22 for M3):
#   ADE_LLVM_BIN, ADE_LLDB_DAP, ADE_PY_PAYLOAD
LLVM_BIN = os.environ.get("ADE_LLVM_BIN") or os.path.join(ADE, r"llvm\clang+llvm-21.1.8-x86_64-pc-windows-msvc\bin")
LLDB_DAP = os.environ.get("ADE_LLDB_DAP") or os.path.join(LLVM_BIN, "lldb-dap.exe")
PY310 = os.environ.get("ADE_PY_PAYLOAD") or os.path.join(ADE, "python310")
CL_ADAPTER = os.path.join(ADE, r"codelldb\extension\adapter\codelldb.exe")
CL_LIBLLDB = os.path.join(ADE, r"codelldb\extension\lldb\bin\liblldb.dll")


class PipeTransport:
    """lldb-dap over stdio."""
    def __init__(self, stderr_log=None):
        env = dict(os.environ)
        env["PATH"] = PY310 + os.pathsep + env.get("PATH", "")
        errdst = open(stderr_log, "w", encoding="utf-8", errors="replace") if stderr_log else subprocess.DEVNULL
        self._errdst = errdst
        self.proc = subprocess.Popen([LLDB_DAP], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=errdst, env=env, bufsize=0)
    def read(self, n):
        return self.proc.stdout.read(n)
    def write(self, b):
        self.proc.stdin.write(b); self.proc.stdin.flush()
    def kill(self):
        try: self.proc.kill()
        except Exception: pass


class TcpTransport:
    """CodeLLDB adapter over TCP."""
    def __init__(self, port, adapter_log=None):
        alog = open(adapter_log, "w", encoding="utf-8", errors="replace") if adapter_log else subprocess.DEVNULL
        self._alog = alog
        self.proc = subprocess.Popen([CL_ADAPTER, "--liblldb", CL_LIBLLDB, "--port", str(port)],
                                     stdout=alog, stderr=subprocess.STDOUT)
        self.sock = None
        dl = time.monotonic() + 20
        while time.monotonic() < dl:
            try:
                self.sock = socket.create_connection(("127.0.0.1", port), timeout=2); break
            except OSError:
                time.sleep(0.3)
        if self.sock is None:
            raise RuntimeError("codelldb adapter port connect failed")
        self.buf = b""
    def read(self, n):
        while len(self.buf) < n:
            d = self.sock.recv(65536)
            if not d:
                return b""
            self.buf += d
        r, self.buf = self.buf[:n], self.buf[n:]
        return r
    def write(self, b):
        self.sock.sendall(b)
    def kill(self):
        try: self.sock.close()
        except Exception: pass
        try: self.proc.terminate()
        except Exception: pass


class Dap:
    def __init__(self, transport, log_fh):
        self.t = transport
        self.log = log_fh
        self.seq = 0
        self.responses = {}
        self.events = []
        self.evt_cursor = 0
        self.cond = threading.Condition()
        self.alive = True
        self.lock = threading.Lock()
        self.sent = []   # recorded command sequence (DAP requests)
        threading.Thread(target=self._read_loop, daemon=True).start()
    def _logline(self, d, o):
        if self.log:
            self.log.write(f"{d} {json.dumps(o, ensure_ascii=False)}\n"); self.log.flush()
    def _read_loop(self):
        try:
            while True:
                header = b""
                while b"\r\n\r\n" not in header:
                    ch = self.t.read(1)
                    if not ch: raise EOFError
                    header += ch
                length = int(re.search(rb"Content-Length:\s*(\d+)", header, re.I).group(1))
                body = b""
                while len(body) < length:
                    chunk = self.t.read(length - len(body))
                    if not chunk: raise EOFError
                    body += chunk
                msg = json.loads(body.decode("utf-8"))
                self._logline("<<", msg)
                with self.cond:
                    if msg.get("type") == "response":
                        self.responses[msg["request_seq"]] = msg
                    elif msg.get("type") == "event":
                        self.events.append(msg)
                    self.cond.notify_all()
        except Exception:
            with self.cond:
                self.alive = False; self.cond.notify_all()
    def send(self, command, arguments=None):
        with self.lock:
            self.seq += 1; s = self.seq
        msg = {"seq": s, "type": "request", "command": command}
        if arguments is not None:
            msg["arguments"] = arguments
        data = json.dumps(msg).encode("utf-8")
        self.t.write(f"Content-Length: {len(data)}\r\n\r\n".encode("ascii") + data)
        self._logline(">>", msg)
        self.sent.append({"command": command, "arguments": arguments})
        return s
    def wait_response(self, seq, timeout=30):
        dl = time.monotonic() + timeout
        with self.cond:
            while seq not in self.responses:
                r = dl - time.monotonic()
                if r <= 0: raise TimeoutError(f"resp {seq}")
                if not self.alive and seq not in self.responses: raise TimeoutError("adapter died")
                self.cond.wait(min(r, 0.5))
            return self.responses[seq]
    def request(self, command, arguments=None, timeout=30):
        return self.wait_response(self.send(command, arguments), timeout)
    def wait_event(self, pred, timeout=30):
        dl = time.monotonic() + timeout
        with self.cond:
            while True:
                while self.evt_cursor < len(self.events):
                    e = self.events[self.evt_cursor]; self.evt_cursor += 1
                    if pred(e): return e
                r = dl - time.monotonic()
                if r <= 0: raise TimeoutError("event")
                if not self.alive and self.evt_cursor >= len(self.events): raise TimeoutError("adapter died before event")
                self.cond.wait(min(r, 0.5))


def ev(dap, fid, expr, ctx="repl", timeout=25, cmd_prefix=""):
    try:
        r = dap.request("evaluate", {"expression": cmd_prefix + expr, "context": ctx, "frameId": fid}, timeout=timeout)
        return {"ok": r.get("success"), "result": r.get("body", {}).get("result"), "msg": r.get("message")}
    except Exception as e:
        return {"ok": False, "result": None, "msg": f"{type(e).__name__}: {e}"}


def read_children(dap, ref):
    if not ref:
        return []
    r = dap.request("variables", {"variablesReference": ref})
    return [{"name": v.get("name"), "value": v.get("value"), "type": v.get("type"),
             "ref": v.get("variablesReference", 0)} for v in r.get("body", {}).get("variables", [])]


def expand(dap, ref, depth=0, maxd=4):
    if not ref or depth > maxd:
        return []
    out = []
    for c in read_children(dap, ref):
        node = {"name": c["name"], "value": c["value"], "type": c["type"], "children": []}
        if c["ref"] and depth < maxd:
            node["children"] = expand(dap, c["ref"], depth + 1, maxd)
        out.append(node)
    return out


def find_named(nodes, target):
    for n in nodes:
        if n["name"] == target:
            return n["value"]
        r = find_named(n.get("children", []), target)
        if r is not None:
            return r
    return None


def find_ptr(nodes):
    for n in nodes:
        if n["name"] == "Data" and "*" in str(n.get("type") or "") and str(n.get("value") or "").startswith("0x"):
            return str(n["value"]).split()[0]
        r = find_ptr(n.get("children", []))
        if r:
            return r
    return None


def memread_ints(dap, top, ptr, count, cmd_prefix=""):
    if not ptr:
        return None
    r = ev(dap, top, f"memory read --size 4 --format d --count {count} {ptr}", cmd_prefix=cmd_prefix)
    out = r.get("result") or ""
    vals = []
    for line in out.splitlines():
        if ":" in line:
            vals += re.findall(r"-?\d+", line.split(":", 1)[1])
    return {"raw": out, "vals": vals}


def memread_wstr(dap, top, ptr, nchars, cmd_prefix=""):
    if not ptr:
        return None
    n = max(2, nchars * 2)
    r = ev(dap, top, f"memory read --size 1 --format x --count {n} {ptr}", cmd_prefix=cmd_prefix)
    out = r.get("result") or ""
    hexes = []
    for line in out.splitlines():
        if ":" in line:
            hexes += re.findall(r"0x([0-9a-fA-F]{2})", line.split(":", 1)[1])
    try:
        s = bytes(int(h, 16) for h in hexes).decode("utf-16-le", errors="replace").split("\x00", 1)[0]
    except Exception:
        s = None
    return {"raw": out, "decoded": s}


def bp_line(src_path, marker):
    for i, line in enumerate(open(src_path, encoding="utf-8"), 1):
        if marker in line:
            return i
    raise RuntimeError(f"marker {marker} not found in {src_path}")

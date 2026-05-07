#!/usr/bin/env python3
"""
Residential Proxy Filter — GUI
------------------------------
Tkinter desktop UI that wraps proxy_filter.py. Paste a list of proxies
into the textbox (or load from a file), click Filter, get the residential
ones back. No Python install required when run from the prebuilt binary.
"""

import concurrent.futures
import json
import queue
import sys
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from proxy_filter import PROBES_MAX, classify, parse_proxy, test_proxy


MONO_FONT = ("Menlo", 10) if sys.platform == "darwin" else ("Consolas", 10)
LOG_FONT = ("Menlo", 9) if sys.platform == "darwin" else ("Consolas", 9)


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Residential Proxy Filter")
        self.root.geometry("980x740")
        self.root.minsize(760, 620)

        self.q = queue.Queue()
        self.cancel_event = threading.Event()
        self.worker_thread = None
        self.executor = None
        self.results = []
        self.kept = []
        self.rejected = []
        self.report = []

        self._build_ui()
        self.root.after(80, self._poll_queue)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------- UI construction ----------

    def _build_ui(self):
        pad = {"padx": 10, "pady": 6}

        top = ttk.Frame(self.root)
        top.pack(fill="both", expand=False, **pad)

        header = ttk.Frame(top)
        header.pack(fill="x")
        ttk.Label(header, text="Paste proxies (one per line) or load from a file:",
                  font=("", 11, "bold")).pack(side="left")
        self.count_label = ttk.Label(header, text="0 lines")
        self.count_label.pack(side="right")

        text_frame = ttk.Frame(top)
        text_frame.pack(fill="both", expand=True, pady=(4, 4))
        self.input_text = tk.Text(text_frame, height=10, wrap="none", font=MONO_FONT, undo=True)
        sb_y = ttk.Scrollbar(text_frame, orient="vertical", command=self.input_text.yview)
        sb_x = ttk.Scrollbar(text_frame, orient="horizontal", command=self.input_text.xview)
        self.input_text.configure(yscrollcommand=sb_y.set, xscrollcommand=sb_x.set)
        self.input_text.grid(row=0, column=0, sticky="nsew")
        sb_y.grid(row=0, column=1, sticky="ns")
        sb_x.grid(row=1, column=0, sticky="ew")
        text_frame.rowconfigure(0, weight=1)
        text_frame.columnconfigure(0, weight=1)
        self.input_text.bind("<<Modified>>", self._on_text_modified)

        btn_row = ttk.Frame(top)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Load from file…", command=self._load_file).pack(side="left")
        ttk.Button(btn_row, text="Paste from clipboard", command=self._paste_clipboard).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="Clear", command=self._clear_input).pack(side="left", padx=(6, 0))
        ttk.Label(btn_row,
                  text="Formats: host:port  •  host:port:user:pass  •  user:pass@host:port  •  http://… / socks5://…",
                  foreground="#666").pack(side="right")

        # ---- Settings ----
        settings = ttk.LabelFrame(self.root, text="Settings")
        settings.pack(fill="x", **pad)

        ttk.Label(settings, text="Threads:").grid(row=0, column=0, sticky="e", padx=4, pady=6)
        self.threads_var = tk.IntVar(value=20)
        ttk.Spinbox(settings, from_=1, to=200, textvariable=self.threads_var, width=6).grid(row=0, column=1, sticky="w")

        ttk.Label(settings, text="Timeout (s):").grid(row=0, column=2, sticky="e", padx=(14, 4))
        self.timeout_var = tk.IntVar(value=10)
        ttk.Spinbox(settings, from_=1, to=120, textvariable=self.timeout_var, width=6).grid(row=0, column=3, sticky="w")

        ttk.Label(settings, text=f"Probes (1-{PROBES_MAX}):").grid(row=0, column=4, sticky="e", padx=(14, 4))
        self.probes_var = tk.IntVar(value=PROBES_MAX)
        ttk.Spinbox(settings, from_=1, to=PROBES_MAX, textvariable=self.probes_var, width=6).grid(row=0, column=5, sticky="w")

        ttk.Label(settings, text="Country code:").grid(row=1, column=0, sticky="e", padx=4, pady=6)
        self.country_var = tk.StringVar(value="")
        ttk.Entry(settings, textvariable=self.country_var, width=6).grid(row=1, column=1, sticky="w")

        ttk.Label(settings, text="Max latency (ms):").grid(row=1, column=2, sticky="e", padx=(14, 4))
        self.maxlat_var = tk.StringVar(value="")
        ttk.Entry(settings, textvariable=self.maxlat_var, width=8).grid(row=1, column=3, sticky="w")

        ttk.Label(settings, text="Min success (%):").grid(row=1, column=4, sticky="e", padx=(14, 4))
        self.min_success_var = tk.StringVar(value="")
        ttk.Entry(settings, textvariable=self.min_success_var, width=6).grid(row=1, column=5, sticky="w")

        self.no_mobile_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(settings, text="Exclude mobile carriers",
                        variable=self.no_mobile_var).grid(row=1, column=6, sticky="w", padx=(20, 4), columnspan=2)

        # ---- Action row ----
        actions = ttk.Frame(self.root)
        actions.pack(fill="x", **pad)
        self.start_btn = ttk.Button(actions, text="Filter Proxies", command=self._start)
        self.start_btn.pack(side="left")
        self.cancel_btn = ttk.Button(actions, text="Cancel", command=self._cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=(6, 0))

        self.progress = ttk.Progressbar(actions, mode="determinate")
        self.progress.pack(side="left", fill="x", expand=True, padx=14)
        self.status_label = ttk.Label(actions, text="Idle", width=24, anchor="e")
        self.status_label.pack(side="right")

        # ---- Log ----
        log_frame = ttk.LabelFrame(self.root, text="Log")
        log_frame.pack(fill="both", expand=True, **pad)
        self.log_text = tk.Text(log_frame, height=14, wrap="none", font=LOG_FONT,
                                state="disabled", background="#0d1117", foreground="#c9d1d9",
                                insertbackground="#c9d1d9")
        log_sb = ttk.Scrollbar(log_frame, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=log_sb.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        log_sb.pack(side="right", fill="y")
        self.log_text.tag_config("ok", foreground="#7ee787")
        self.log_text.tag_config("dead", foreground="#ff7b72")
        self.log_text.tag_config("info", foreground="#79c0ff")
        self.log_text.tag_config("kept", foreground="#a5f3a5")
        self.log_text.tag_config("dropped", foreground="#ffa657")
        self.log_text.tag_config("muted", foreground="#8b949e")

        # ---- Results / save ----
        results_row = ttk.Frame(self.root)
        results_row.pack(fill="x", **pad)
        self.summary_label = ttk.Label(results_row, text="No results yet.", font=("", 10))
        self.summary_label.pack(side="left")
        self.save_btn = ttk.Button(results_row, text="Save residential…",
                                   command=self._save_results, state="disabled")
        self.save_btn.pack(side="right")
        self.copy_btn = ttk.Button(results_row, text="Copy residential",
                                   command=self._copy_results, state="disabled")
        self.copy_btn.pack(side="right", padx=(0, 6))

    # ---------- Helpers ----------

    def _on_text_modified(self, _evt):
        text = self.input_text.get("1.0", "end-1c")
        n = sum(1 for line in text.splitlines() if line.strip() and not line.strip().startswith("#"))
        self.count_label.config(text=f"{n} lines")
        self.input_text.edit_modified(False)

    def _load_file(self):
        path = filedialog.askopenfilename(
            title="Select proxy list file",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8")
        except Exception as e:
            messagebox.showerror("Could not read file", str(e))
            return
        self.input_text.delete("1.0", "end")
        self.input_text.insert("1.0", content)
        self._on_text_modified(None)

    def _paste_clipboard(self):
        try:
            data = self.root.clipboard_get()
        except tk.TclError:
            return
        self.input_text.insert("end", data if self.input_text.get("1.0", "end-1c").endswith("\n")
                               or not self.input_text.get("1.0", "end-1c") else "\n" + data)
        self._on_text_modified(None)

    def _clear_input(self):
        self.input_text.delete("1.0", "end")
        self._on_text_modified(None)

    def _log(self, line, tag="muted"):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", line + "\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _set_running(self, running):
        self.start_btn.configure(state="disabled" if running else "normal")
        self.cancel_btn.configure(state="normal" if running else "disabled")
        self.input_text.configure(state="disabled" if running else "normal")
        if not running:
            self.status_label.configure(text="Done")

    # ---------- Run ----------

    def _start(self):
        text = self.input_text.get("1.0", "end-1c")
        proxies = [p for p in (parse_proxy(line) for line in text.splitlines()) if p]
        if not proxies:
            messagebox.showwarning("No proxies", "Paste at least one proxy line, or load a file.")
            return

        country = self.country_var.get().strip().upper() or None
        max_latency = None
        if self.maxlat_var.get().strip():
            try:
                max_latency = int(self.maxlat_var.get().strip())
            except ValueError:
                messagebox.showerror("Invalid setting", "Max latency must be an integer (ms).")
                return

        min_success = 0.0
        if self.min_success_var.get().strip():
            try:
                v = float(self.min_success_var.get().strip())
                min_success = v / 100.0 if v > 1 else v
                if not 0 <= min_success <= 1:
                    raise ValueError
            except ValueError:
                messagebox.showerror("Invalid setting", "Min success must be a percent (0-100) or a fraction (0-1).")
                return

        probes = max(1, min(int(self.probes_var.get()), PROBES_MAX))

        self.cancel_event.clear()
        self.results, self.kept, self.rejected, self.report = [], [], [], []
        self.progress.configure(value=0, maximum=len(proxies))
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

        self._log(f"Loaded {len(proxies)} proxies. Starting tests (probes={probes})…", "info")
        self._set_running(True)
        self.save_btn.configure(state="disabled")
        self.copy_btn.configure(state="disabled")
        self.summary_label.configure(text="Running…")

        opts = {
            "threads": int(self.threads_var.get()),
            "timeout": int(self.timeout_var.get()),
            "probes": probes,
            "country": country,
            "max_latency": max_latency,
            "min_success": min_success,
            "allow_mobile": not self.no_mobile_var.get(),
        }

        self.worker_thread = threading.Thread(target=self._worker, args=(proxies, opts), daemon=True)
        self.worker_thread.start()

    def _cancel(self):
        self.cancel_event.set()
        self.status_label.configure(text="Cancelling…")
        self._log("Cancel requested — waiting for in-flight tests to finish.", "dropped")

    def _worker(self, proxies, opts):
        start = time.time()
        completed = 0
        total = len(proxies)
        self.executor = concurrent.futures.ThreadPoolExecutor(max_workers=opts["threads"])
        futs = {self.executor.submit(test_proxy, p, opts["timeout"], opts["probes"]): p
                for p in proxies}
        try:
            for fut in concurrent.futures.as_completed(futs):
                if self.cancel_event.is_set():
                    break
                p = futs[fut]
                res = fut.result()
                completed += 1
                self.q.put(("result", p, res, completed, total, opts))
        finally:
            self.executor.shutdown(wait=False, cancel_futures=True)
            self.executor = None
            self.q.put(("done", time.time() - start, opts))

    # ---------- Polling ----------

    def _poll_queue(self):
        try:
            while True:
                msg = self.q.get_nowait()
                if msg[0] == "result":
                    self._handle_result(*msg[1:])
                elif msg[0] == "done":
                    self._handle_done(*msg[1:])
        except queue.Empty:
            pass
        self.root.after(80, self._poll_queue)

    def _handle_result(self, p, res, completed, total, opts):
        self.progress.configure(value=completed)
        self.status_label.configure(text=f"{completed}/{total}")

        entry = {"proxy": p["raw"], "ok": res["ok"]}
        host_port = f"{p['host']}:{p['port']}"

        if not res["ok"]:
            entry["reason"] = res["error"]
            entry["attempts"] = res.get("attempts", 0)
            entry["succeeded"] = 0
            self.rejected.append(p["raw"])
            self.report.append(entry)
            self._log(
                f"[{completed:>4}/{total}] DEAD                       "
                f"({0:>2}/{res.get('attempts',0):<2})  {host_port}  ({res['error']})",
                "dead",
            )
            return

        d = res["data"]
        kind = classify(d, allow_mobile=opts["allow_mobile"])
        entry.update({
            "kind": kind,
            "country": d.get("countryCode"),
            "city": d.get("city"),
            "isp": d.get("isp"),
            "asn": d.get("as"),
            "exit_ip": d.get("query"),
            "attempts": res["attempts"],
            "succeeded": res["succeeded"],
            "success_rate": round(res["success_rate"], 3),
            "median_ms": res["median_ms"],
            "min_ms": res["min_ms"],
            "max_ms": res["max_ms"],
            "mean_ms": res["mean_ms"],
        })

        keep = True
        reason = None
        if kind == "datacenter":
            keep, reason = False, "datacenter ASN"
        elif opts["country"] and (d.get("countryCode") or "").upper() != opts["country"]:
            keep, reason = False, f"country {d.get('countryCode')} != {opts['country']}"
        elif opts["max_latency"] and res["median_ms"] > opts["max_latency"]:
            keep, reason = False, f"median {res['median_ms']}ms > {opts['max_latency']}ms"
        elif opts["min_success"] > 0 and res["success_rate"] < opts["min_success"]:
            keep, reason = False, f"success {res['success_rate']:.0%} < {opts['min_success']:.0%}"

        if keep:
            self.kept.append(p["raw"])
            tag = "kept"
            verdict = "KEEP"
        else:
            self.rejected.append(p["raw"])
            entry["reason"] = reason
            tag = "dropped"
            verdict = "DROP"

        self.report.append(entry)
        self._log(
            f"[{completed:>4}/{total}] {verdict} {kind:<11} {d.get('countryCode','??')} "
            f"{res['median_ms']:>5}ms ({res['succeeded']:>2}/{res['attempts']:<2})  "
            f"{host_port}  {(d.get('isp') or '')[:50]}",
            tag,
        )

    def _handle_done(self, elapsed, opts):
        self._set_running(False)
        residential = sum(1 for r in self.report if r.get("kind") == "residential" and r["proxy"] in self.kept)
        mobile = sum(1 for r in self.report if r.get("kind") == "mobile" and r["proxy"] in self.kept)
        datacenter = sum(1 for r in self.report if r.get("kind") == "datacenter")
        country_filtered = sum(1 for r in self.report if r.get("reason", "").startswith("country"))
        latency_filtered = sum(1 for r in self.report if r.get("reason", "").startswith("median"))
        success_filtered = sum(1 for r in self.report if r.get("reason", "").startswith("success"))
        dead = sum(1 for r in self.report if not r["ok"])

        summary = (f"Done in {elapsed:.1f}s — Kept {len(self.kept)}  "
                   f"(residential {residential}, mobile {mobile})  •  "
                   f"Dropped {len(self.rejected)}  "
                   f"(datacenter {datacenter}, dead {dead}"
                   f"{f', country {country_filtered}' if opts['country'] else ''}"
                   f"{f', slow {latency_filtered}' if opts['max_latency'] else ''}"
                   f"{f', flaky {success_filtered}' if opts['min_success'] > 0 else ''})")
        self.summary_label.configure(text=summary)
        self._log("", "info")
        self._log(summary, "info")

        if self.kept:
            self.save_btn.configure(state="normal")
            self.copy_btn.configure(state="normal")

    # ---------- Output ----------

    def _save_results(self):
        if not self.kept:
            return
        path = filedialog.asksaveasfilename(
            title="Save residential proxies",
            defaultextension=".txt",
            initialfile="residential.txt",
            filetypes=[("Text files", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        out_dir = Path(path).parent
        Path(path).write_text("\n".join(self.kept) + "\n", encoding="utf-8")
        (out_dir / "rejected.txt").write_text(
            ("\n".join(self.rejected) + "\n") if self.rejected else "",
            encoding="utf-8",
        )
        (out_dir / "report.json").write_text(json.dumps(self.report, indent=2), encoding="utf-8")
        messagebox.showinfo(
            "Saved",
            f"Wrote:\n{path}\n{out_dir / 'rejected.txt'}\n{out_dir / 'report.json'}",
        )

    def _copy_results(self):
        if not self.kept:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append("\n".join(self.kept))
        self.status_label.configure(text=f"Copied {len(self.kept)} to clipboard")

    def _on_close(self):
        if self.worker_thread and self.worker_thread.is_alive():
            self.cancel_event.set()
        self.root.after(150, self.root.destroy)


def main():
    root = tk.Tk()
    try:
        style = ttk.Style()
        if "aqua" in style.theme_names() and sys.platform == "darwin":
            style.theme_use("aqua")
        elif "vista" in style.theme_names() and sys.platform == "win32":
            style.theme_use("vista")
        else:
            style.theme_use(style.theme_use())
    except tk.TclError:
        pass
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

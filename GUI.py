"""
9-Lane Race Timer GUI  (v5)
============================
Changes vs v4:
  • 9 lanes in a 3x3 grid
  • Fully scalable UI — all fonts resize with the window
  • Timing sheet swaps in-place with lanes (no expansion, same space)
  • Leaderboard rows compact enough to never wrap

Requirements:  pip install pyserial
Usage:
  python GUI.py              # auto-detects port
  python GUI.py COM3         # Windows
  python GUI.py /dev/ttyUSB0 # Linux/Mac
"""

import sys, os, time, csv, threading, datetime, platform, subprocess
import tkinter as tk
from tkinter import font as tkfont
import serial
import serial.tools.list_ports

# ── Config ────────────────────────────────────────────────────────────────────
NUM_LANES  = 9
BAUD_RATE  = 115200
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CSV_PATH   = os.path.join(SCRIPT_DIR, "race_results.csv")
TXT_PATH   = os.path.join(SCRIPT_DIR, "race_results.txt")

BG           = "#0d0d1a"
ACCENT       = "#00e5ff"
GOLD         = "#ffd700"
SILVER       = "#c0c0c0"
BRONZE       = "#cd7f32"
TEXT         = "#e0e0e0"
LANE_PENDING = "#1a1a2e"
LANE_DONE    = "#003366"
PANEL_BG     = "#12122a"
BTN_START    = "#00c853"
BTN_RESET    = "#d50000"
ENTRY_BG     = "#2a2a4a"
ENTRY_FG     = "#ffffff"
CD_RED       = "#ff4444"
LANE_DNF     = "#2a0a0a"
BTN_STOP     = "#ff6600"
# ─────────────────────────────────────────────────────────────────────────────


def auto_detect_port():
    for p in serial.tools.list_ports.comports():
        desc = (p.description or "").lower()
        if "arduino" in desc or "ch340" in desc or "usb serial" in desc:
            return p.device
    ports = serial.tools.list_ports.comports()
    return ports[0].device if ports else None


def fmt_ms(ms):
    s, ms_part = divmod(int(ms), 1000)
    m, s = divmod(s, 60)
    return f"{m:02d}:{s:02d}.{ms_part:03d}"


# ── Cross-platform beep ───────────────────────────────────────────────────────
def _beep_worker(freq, duration_ms):
    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            import winsound
            winsound.Beep(freq, duration_ms)
        elif sys_name == "Darwin":
            result = subprocess.run(
                ["sox", "-n", "-d", "synth", f"{duration_ms/1000:.2f}",
                 "sine", str(freq), "vol", "0.7"], capture_output=True)
            if result.returncode != 0:
                subprocess.run(["osascript", "-e", "beep"], capture_output=True)
        else:
            result = subprocess.run(
                ["sox", "-n", "-d", "synth", f"{duration_ms/1000:.2f}",
                 "sine", str(freq), "vol", "0.7"], capture_output=True)
            if result.returncode != 0:
                subprocess.run(
                    ["paplay", "/usr/share/sounds/freedesktop/stereo/bell.oga"],
                    capture_output=True)
    except Exception:
        pass


def play_beep(freq=660, duration_ms=180):
    threading.Thread(target=_beep_worker, args=(freq, duration_ms),
                     daemon=True).start()


class RaceApp(tk.Tk):
    def __init__(self, port):
        super().__init__()
        self.title("9-Lane Race Timer")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(500, 400)

        self.port         = port
        self.ser          = None
        self.race_active  = False
        self.elapsed_ms   = 0
        self.lane_times   = [None] * NUM_LANES
        self.finish_order = []
        self.heat_number  = 1
        self._lb_visible  = False
        self._scale       = 1.0

        # All fonts are defined once and mutated on resize.
        # Base sizes are tuned for a ~650px tall window.
        self._fonts = {
            "hdr":  tkfont.Font(family="Helvetica",   size=12, weight="bold"),
            "big":  tkfont.Font(family="Courier New", size=32, weight="bold"),
            "lane": tkfont.Font(family="Courier New", size=10, weight="bold"),
            "lbl":  tkfont.Font(family="Helvetica",   size=8),
            "btn":  tkfont.Font(family="Helvetica",   size=10, weight="bold"),
            "rank": tkfont.Font(family="Courier New", size=9,  weight="bold"),
            "team": tkfont.Font(family="Helvetica",   size=9,  weight="bold"),
            "heat": tkfont.Font(family="Helvetica",   size=13, weight="bold"),
            "cd":   tkfont.Font(family="Courier New", size=52, weight="bold"),
            "save": tkfont.Font(family="Helvetica",   size=8),
            "lb":   tkfont.Font(family="Courier New", size=10, weight="bold"),
        }
        # Base sizes for scaling reference
        self._base = {k: self._fonts[k].cget("size") for k in self._fonts}

        self._build_ui()
        self._init_output_files()
        self._connect_serial()
        self._poll_ui()

        self.bind("<Configure>", self._on_resize)

    # ── Scaling ───────────────────────────────────────────────────────────────

    def _on_resize(self, event):
        if event.widget is not self:
            return
        # Scale relative to 650px tall reference height
        scale = max(0.5, min(3.0, event.height / 650))
        if abs(scale - self._scale) < 0.025:
            return
        self._scale = scale
        for key, font in self._fonts.items():
            new_size = max(6, int(self._base[key] * scale))
            if font.cget("size") != new_size:
                font.configure(size=new_size)

    # ── UI ────────────────────────────────────────────────────────────────────

    def _build_ui(self):
        f = self._fonts

        # ── Top: clock, heat, status ──────────────────────────
        top = tk.Frame(self, bg=BG)
        top.pack(fill="x")

        tk.Label(top, text="ELAPSED TIME", font=f["hdr"],
                 bg=BG, fg=ACCENT).pack(pady=(5, 0))
        self.clock_lbl = tk.Label(top, text="00:00.000",
                                  font=f["big"], bg=BG, fg=GOLD)
        self.clock_lbl.pack()

        self.heat_var = tk.StringVar(value="HEAT  1")
        self.heat_entry = tk.Entry(
            top, textvariable=self.heat_var,
            font=f["heat"], bg=ENTRY_BG, fg=ACCENT,
            insertbackground=ACCENT, selectbackground=ACCENT,
            selectforeground=BG, justify="center",
            relief="groove", bd=2, width=16)
        self.heat_entry.pack(pady=(2, 1))

        self.status_lbl = tk.Label(top, text="Waiting for race start...",
                                   font=f["lbl"], bg=BG, fg=TEXT)
        self.status_lbl.pack(pady=(1, 0))

        # ── Buttons ───────────────────────────────────────────
        btn_frame = tk.Frame(self, bg=BG)
        btn_frame.pack(pady=3)

        self.start_btn = tk.Button(
            btn_frame, text="START RACE", font=f["btn"],
            bg=BTN_START, fg="white", relief="flat", padx=12, pady=4,
            command=self._start_countdown, cursor="hand2")
        self.start_btn.grid(row=0, column=0, padx=6)

        self.stop_btn = tk.Button(
            btn_frame, text="STOP  /  DNF", font=f["btn"],
            bg=BTN_STOP, fg="white", relief="flat", padx=12, pady=4,
            command=self._stop_race, cursor="hand2")
        self.stop_btn.grid(row=0, column=1, padx=6)
        self.stop_btn.grid_remove()

        self.reset_btn = tk.Button(
            btn_frame, text="RESET", font=f["btn"],
            bg=BTN_RESET, fg="white", relief="flat", padx=12, pady=4,
            command=self._send_reset, cursor="hand2")
        self.reset_btn.grid(row=0, column=2, padx=6)

        # ── Content area: lanes OR timing sheet ───────────────
        self._content = tk.Frame(self, bg=BG)
        self._content.pack(fill="both", expand=True, padx=4, pady=2)
        self._content.columnconfigure(0, weight=1)
        self._content.rowconfigure(0, weight=1)

        self._build_lanes()
        self._build_leaderboard_panel()

        # ── Status bar ────────────────────────────────────────
        self.save_lbl = tk.Label(self, text="", font=f["save"],
                                 bg=BG, fg="#88cc88")
        self.save_lbl.pack(pady=(1, 0))
        self.serial_lbl = tk.Label(self, text="Serial: connecting...",
                                   font=f["save"], bg=BG, fg="#888888")
        self.serial_lbl.pack(pady=(0, 3))

    def _build_lanes(self):
        f = self._fonts
        lanes_outer = tk.Frame(self._content, bg=BG)
        self.lanes_outer = lanes_outer
        lanes_outer.grid(row=0, column=0, sticky="nsew")

        cols = 3
        rows = (NUM_LANES + cols - 1) // cols
        for c in range(cols):
            lanes_outer.columnconfigure(c, weight=1)
        for r in range(rows):
            lanes_outer.rowconfigure(r, weight=1)

        self.lane_frames    = []
        self.lane_time_lbls = []
        self.lane_rank_lbls = []
        self.team_vars      = []
        self.team_entries   = []

        for i in range(NUM_LANES):
            grid_row, col = divmod(i, cols)

            frm = tk.Frame(lanes_outer, bg=LANE_PENDING, padx=4, pady=2)
            frm.grid(row=grid_row, column=col, padx=2, pady=2, sticky="nsew")
            frm.columnconfigure(0, weight=1)

            top_row = tk.Frame(frm, bg=LANE_PENDING)
            top_row.pack(fill="x")
            top_row.columnconfigure(0, weight=1)

            tk.Label(top_row, text=f"LANE {i+1:02d}", font=f["lbl"],
                     bg=LANE_PENDING, fg=ACCENT).grid(row=0, column=0, sticky="w")
            rank_lbl = tk.Label(top_row, text="", font=f["rank"],
                                bg=LANE_PENDING, fg=GOLD, width=4)
            rank_lbl.grid(row=0, column=1, sticky="e")

            team_var = tk.StringVar(value=f"Team {i+1}")
            team_entry = tk.Entry(
                frm, textvariable=team_var, font=f["team"],
                bg=ENTRY_BG, fg=ENTRY_FG,
                insertbackground=ENTRY_FG,
                selectbackground=ACCENT, selectforeground=BG,
                relief="groove", bd=1, width=13)
            team_entry.pack(fill="x", pady=(1, 1))

            time_lbl = tk.Label(frm, text="--:--.---", font=f["lane"],
                                bg=LANE_PENDING, fg=TEXT)
            time_lbl.pack(anchor="w")

            self.lane_frames.append(frm)
            self.lane_time_lbls.append(time_lbl)
            self.lane_rank_lbls.append(rank_lbl)
            self.team_vars.append(team_var)
            self.team_entries.append(team_entry)

    def _build_leaderboard_panel(self):
        f = self._fonts
        lb_outer = tk.Frame(self._content, bg=PANEL_BG)
        self.lb_outer = lb_outer
        # Not shown yet — gridded in on DNF/finish

        lb_outer.columnconfigure(0, weight=1)
        lb_outer.rowconfigure(1, weight=1)

        hdr_row = tk.Frame(lb_outer, bg=PANEL_BG)
        hdr_row.grid(row=0, column=0, columnspan=2, sticky="ew", padx=6, pady=(5, 2))
        hdr_row.columnconfigure(0, weight=1)

        tk.Label(hdr_row, text="TIMING SHEET", font=f["hdr"],
                 bg=PANEL_BG, fg=ACCENT).grid(row=0, column=0, sticky="w")
        self.back_btn = tk.Button(
            hdr_row, text="◀  BACK TO LANES", font=f["btn"],
            bg=PANEL_BG, fg=ACCENT, relief="flat", padx=6, pady=2,
            command=self._show_lanes, cursor="hand2")
        self.back_btn.grid(row=0, column=1, sticky="e")

        # wrap="none" so rows never fold onto a second line
        self.lb_text = tk.Text(
            lb_outer, font=f["lb"],
            bg=PANEL_BG, fg=TEXT,
            relief="flat", state="disabled",
            wrap="none")
        self.lb_text.grid(row=1, column=0, sticky="nsew", padx=6, pady=(0, 5))

        lb_scroll = tk.Scrollbar(lb_outer, command=self.lb_text.yview,
                                 bg=PANEL_BG, troughcolor=PANEL_BG)
        lb_scroll.grid(row=1, column=1, sticky="ns")
        self.lb_text.config(yscrollcommand=lb_scroll.set)

    # ── Panel swap ────────────────────────────────────────────────────────────

    def _show_leaderboard(self):
        self._lb_visible = True
        self.lanes_outer.grid_remove()
        self.lb_outer.grid(row=0, column=0, sticky="nsew")

    def _show_lanes(self):
        self._lb_visible = False
        self.lb_outer.grid_remove()
        self.lanes_outer.grid(row=0, column=0, sticky="nsew")

    # ── Leaderboard content ───────────────────────────────────────────────────

    def _build_leaderboard(self):
        finished = sorted(
            [(i, t) for i, t in enumerate(self.lane_times)
             if t is not None and t != "DNF"],
            key=lambda x: x[1])
        dnf_lanes = [(i, t) for i, t in enumerate(self.lane_times) if t == "DNF"]
        pending   = [(i, t) for i, t in enumerate(self.lane_times) if t is None]

        medals = {0: "1st", 1: "2nd", 2: "3rd"}
        # Fixed-width cols — total ~34 chars, fits comfortably at small fonts
        lines = [f"{'POS':<4} {'TEAM':<14} {'LN':<3} {'TIME':<10}"]
        lines.append("─" * 34)

        for rank, (lane_idx, ms) in enumerate(finished):
            team = (self.team_vars[lane_idx].get() or f"Team {lane_idx+1}")[:14]
            pos  = medals.get(rank, f"#{rank+1}")
            lines.append(f"{pos:<4} {team:<14} L{lane_idx+1:<2} {fmt_ms(ms)}")

        if dnf_lanes:
            lines.append("")
            for lane_idx, _ in dnf_lanes:
                team = (self.team_vars[lane_idx].get() or f"Team {lane_idx+1}")[:14]
                lines.append(f"{'DNF':<4} {team:<14} L{lane_idx+1:<2} DNF")

        if pending:
            lines.append("")
            for i, (lane_idx, _) in enumerate(pending):
                lines.append(f"{'?':<4} {'---':<14} L{lane_idx+1:<2} --:--.---")

        self.lb_text.config(state="normal")
        self.lb_text.delete("1.0", "end")
        self.lb_text.insert("end", "\n".join(lines))
        self.lb_text.config(state="disabled")

    # ── Countdown ─────────────────────────────────────────────────────────────

    def _start_countdown(self):
        self.start_btn.config(state="disabled")
        self.reset_btn.config(state="disabled")
        self._reset_state()
        self._show_lanes()
        self._do_countdown(3)

    def _do_countdown(self, count):
        if count > 0:
            self.clock_lbl.config(text=str(count), fg=CD_RED,
                                  font=self._fonts["cd"])
            self.status_lbl.config(text="Get ready...")
            play_beep(freq=660, duration_ms=200)
            self.after(1000, self._do_countdown, count - 1)
        else:
            self.clock_lbl.config(text="GO!", fg=BTN_START,
                                  font=self._fonts["cd"])
            play_beep(freq=1100, duration_ms=600)
            self.after(400, self._launch_race)

    def _launch_race(self):
        self.clock_lbl.config(text="00:00.000", fg=GOLD,
                              font=self._fonts["big"])
        self.reset_btn.config(state="normal")
        self._send("START")

    # ── Race control ──────────────────────────────────────────────────────────

    def _stop_race(self):
        if not self.race_active:
            return
        self.race_active = False
        self._send("RESET")

        for i in range(NUM_LANES):
            if self.lane_times[i] is None:
                self.lane_times[i] = "DNF"
                frm     = self.lane_frames[i]
                top_row = frm.winfo_children()[0]
                for widget in [frm, top_row]:
                    widget.config(bg=LANE_DNF)
                for widget in top_row.winfo_children():
                    if isinstance(widget, tk.Label):
                        widget.config(bg=LANE_DNF)
                self.lane_time_lbls[i].config(bg=LANE_DNF, text="DNF", fg=CD_RED)
                self.lane_rank_lbls[i].config(bg=LANE_DNF, text="DNF", fg=CD_RED)

        self.status_lbl.config(text="Race stopped — unfinished lanes marked DNF")
        self.stop_btn.grid_remove()
        self.start_btn.config(state="normal")
        self.heat_entry.config(state="normal")
        for e in self.team_entries:
            e.config(state="normal")

        self._build_leaderboard()
        self._show_leaderboard()
        self._save_results()

    def _record_finish(self, lane_idx, ms):
        self.lane_times[lane_idx] = ms
        self.finish_order.append(lane_idx)
        rank = len(self.finish_order)

        frm      = self.lane_frames[lane_idx]
        time_lbl = self.lane_time_lbls[lane_idx]
        rank_lbl = self.lane_rank_lbls[lane_idx]
        top_row  = frm.winfo_children()[0]

        for widget in [frm, top_row]:
            widget.config(bg=LANE_DONE)
        for widget in top_row.winfo_children():
            if isinstance(widget, tk.Label):
                widget.config(bg=LANE_DONE)
        time_lbl.config(bg=LANE_DONE, text=fmt_ms(ms), fg=ACCENT)
        colour = {1: GOLD, 2: SILVER, 3: BRONZE}.get(rank, TEXT)
        rank_lbl.config(bg=LANE_DONE, text=f"#{rank}", fg=colour)
        self._build_leaderboard()

    # ── Serial ────────────────────────────────────────────────────────────────

    def _connect_serial(self):
        if not self.port:
            self.serial_lbl.config(text="Serial: no port found — check connection")
            return
        try:
            self.ser = serial.Serial(self.port, BAUD_RATE, timeout=0.1)
            self.serial_lbl.config(text=f"Serial: connected on {self.port}")
            threading.Thread(target=self._serial_reader, daemon=True).start()
        except serial.SerialException as e:
            self.serial_lbl.config(text=f"Serial error: {e}")

    def _serial_reader(self):
        while True:
            try:
                raw = self.ser.readline()
                if raw:
                    line = raw.decode("utf-8", errors="ignore").strip()
                    if line:
                        self.after(0, self._handle_line, line)
            except Exception:
                time.sleep(0.5)

    def _handle_line(self, line):
        if line == "READY":
            self.status_lbl.config(text="Arduino ready — press START RACE")

        elif line == "STARTED":
            self.race_active = True
            self.status_lbl.config(text="Race in progress...")
            self.start_btn.config(state="disabled")
            self.stop_btn.grid()
            self.heat_entry.config(state="disabled")
            for e in self.team_entries:
                e.config(state="disabled")

        elif line.startswith("TICK "):
            self.elapsed_ms = int(line[5:])

        elif line.startswith("FINISH "):
            parts    = line.split()
            lane_idx = int(parts[1]) - 1
            ms       = int(parts[2])
            self._record_finish(lane_idx, ms)

        elif line == "RACE_OVER":
            self.race_active = False
            self.status_lbl.config(text="Race complete!")
            self.start_btn.config(state="normal")
            self.stop_btn.grid_remove()
            self.heat_entry.config(state="normal")
            self._build_leaderboard()
            self._show_leaderboard()
            self._save_results()
            for e in self.team_entries:
                e.config(state="normal")

    # ── State ─────────────────────────────────────────────────────────────────

    def _send_reset(self):
        self._send("RESET")
        self._reset_state()
        self._show_lanes()
        self.status_lbl.config(text="Reset — press START RACE when ready")
        self.start_btn.config(state="normal")
        self.reset_btn.config(state="normal")
        self.stop_btn.grid_remove()
        self.race_active = False
        self.elapsed_ms  = 0
        self.clock_lbl.config(text="00:00.000", fg=GOLD,
                              font=self._fonts["big"])
        self.heat_entry.config(state="normal")
        for e in self.team_entries:
            e.config(state="normal")

    def _reset_state(self):
        self.lane_times   = [None] * NUM_LANES
        self.finish_order = []
        self.elapsed_ms   = 0
        for i in range(NUM_LANES):
            frm     = self.lane_frames[i]
            top_row = frm.winfo_children()[0]
            for widget in [frm, top_row]:
                widget.config(bg=LANE_PENDING)
            for widget in top_row.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.config(bg=LANE_PENDING)
            self.lane_time_lbls[i].config(bg=LANE_PENDING, text="--:--.---", fg=TEXT)
            self.lane_rank_lbls[i].config(bg=LANE_PENDING, text="")
        self._build_leaderboard()

    def _send(self, cmd):
        if self.ser and self.ser.is_open:
            self.ser.write((cmd + "\n").encode())

    # ── Clock loop ────────────────────────────────────────────────────────────

    def _poll_ui(self):
        if self.race_active:
            self.clock_lbl.config(text=fmt_ms(self.elapsed_ms))
        self.after(50, self._poll_ui)

    # ── Export ────────────────────────────────────────────────────────────────

    def _init_output_files(self):
        if not os.path.exists(CSV_PATH):
            with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(
                    ["datetime", "heat_label", "heat_number", "rank",
                     "lane", "team", "time_ms", "time_fmt"])
        if not os.path.exists(TXT_PATH):
            with open(TXT_PATH, "w", encoding="utf-8") as f:
                f.write("9-Lane Race Timer -- Results Log\n")
                f.write(f"Session started: "
                        f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
        self.save_lbl.config(
            text=f"Saving to: {os.path.basename(CSV_PATH)}  &  "
                 f"{os.path.basename(TXT_PATH)}")

    def _save_results(self):
        finished = sorted(
            [(i, t) for i, t in enumerate(self.lane_times)
             if t is not None and t != "DNF"],
            key=lambda x: x[1])
        dnf_lanes = [(i, t) for i, t in enumerate(self.lane_times) if t == "DNF"]

        now_str    = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        heat_label = self.heat_var.get().strip() or f"Heat {self.heat_number}"
        heat_num   = self.heat_number

        with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for rank, (lane_idx, ms) in enumerate(finished):
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                writer.writerow([now_str, heat_label, heat_num, rank+1,
                                 lane_idx+1, team, ms, fmt_ms(ms)])
            for lane_idx, _ in dnf_lanes:
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                writer.writerow([now_str, heat_label, heat_num, "DNF",
                                 lane_idx+1, team, "DNF", "DNF"])

        with open(TXT_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n{'='*46}\n")
            f.write(f"  {heat_label}  --  {now_str}\n")
            f.write(f"{'='*46}\n")
            f.write(f"  {'POS':<5}{'TEAM':<18}{'LANE':<6}{'TIME'}\n")
            f.write(f"  {'-'*38}\n")
            medals_txt = {0: "1st  ", 1: "2nd  ", 2: "3rd  "}
            for rank, (lane_idx, ms) in enumerate(finished):
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                pos  = medals_txt.get(rank, f"#{rank+1:<4}")
                f.write(f"  {pos}  {team:<18} L{lane_idx+1:<4} {fmt_ms(ms)}\n")
            for lane_idx, _ in dnf_lanes:
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                f.write(f"  {'DNF':<5}  {team:<18} L{lane_idx+1:<4} DNF\n")
            f.write("\n")

        self.save_lbl.config(
            text=f'"{heat_label}" saved to race_results.csv and race_results.txt')
        self.heat_number += 1
        current = self.heat_var.get().strip()
        if current.upper().startswith("HEAT"):
            self.heat_var.set(f"HEAT  {self.heat_number}")


if __name__ == "__main__":
    port = sys.argv[1] if len(sys.argv) > 1 else auto_detect_port()
    RaceApp(port).mainloop()

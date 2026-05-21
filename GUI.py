"""
10-Lane Race Timer GUI  (v4)
============================
Changes vs v3:
  • Heat label is now a free-text Entry (type "Semifinals", "Finals", etc.)
  • Leaderboard font scales dynamically with window size
  • Bigger base fonts for large-screen display
  • 3-second countdown with beep tones before race starts
  • Countdown uses winsound on Windows, afplay on Mac, paplay on Linux

Requirements:  pip install pyserial
Usage:
  python racing_gui.py              # auto-detects port
  python racing_gui.py COM3         # Windows
  python racing_gui.py /dev/ttyUSB0 # Linux/Mac
"""
import random
import sys, os, time, csv, threading, datetime, platform, subprocess
import tkinter as tk
from enum import Enum
from tkinter import font as tkfont
import serial
import serial.tools.list_ports

from communications_helper import CommunicationsHelper

# ── Config ────────────────────────────────────────────────────────────────────
NUM_LANES  = 1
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
CD_RED       = "#ff4444"   # countdown colour
LANE_DNF     = "#2a0a0a"   # dark red tint for DNF lanes
BTN_STOP     = "#ff6600"   # orange stop button
# ─────────────────────────────────────────────────────────────────────────────


def auto_detect_port():
    if platform.system() == "Linux":
        # On linux description is apparently always n/a so use by-id instead
        # This is Phillip's arduino
        return "/dev/serial/by-id/usb-Silicon_Labs_CP2102_USB_to_UART_Bridge_Controller_0001-if00-port0"
    else:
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
def beep_worker(freq, duration_ms):
    """Runs in a daemon thread — never blocks the UI."""
    try:
        sys_name = platform.system()
        if sys_name == "Windows":
            import winsound
            winsound.Beep(freq, duration_ms)
        elif sys_name == "Darwin":
            # afplay a sine wave via sox if available, else system bell
            result = subprocess.run(
                ["sox", "-n", "-d", "synth", f"{duration_ms/1000:.2f}",
                 "sine", str(freq), "vol", "0.7"],
                capture_output=True
            )
            if result.returncode != 0:
                subprocess.run(["osascript", "-e", "beep"],
                               capture_output=True)
        else:  # Linux
            result = subprocess.run(
                ["sox", "-n", "-d", "synth", f"{duration_ms/1000:.2f}",
                 "triangle", str(freq), "vol", "0.7"],
                capture_output=True
            )
            if result.returncode != 0:
                subprocess.run(
                    ["paplay", "/usr/share/sounds/freedesktop/stereo/bell.oga"],
                    capture_output=True
                )
    except Exception:
        pass  # sound is nice-to-have; never crash for it


def play_beep(freq=660, duration_ms=180):
    threading.Thread(target=beep_worker, args=(freq, duration_ms),
                     daemon=True).start()


# ── Audio ─────────────────────────────────────────────────────────────────
def play_mp3(app, path):
    def _worker():
        proc = None
        try:
            abs_path = os.path.join(SCRIPT_DIR, path)
            sys_name = platform.system()
            if sys_name == "Darwin":
                proc = subprocess.Popen(["afplay", abs_path])
            else:  # Linux
                proc = subprocess.Popen(["mpg123", "-q", abs_path])
            if proc:
                app._mp3_proc.add(proc)
                proc.wait()
        except Exception as e:
            print(f"Audio error playing {path}: {e}")
        finally:
            if proc:
                app._mp3_proc.discard(proc)  # discard is safe even if not present
    threading.Thread(target=_worker, daemon=True).start()


def make_serial(port: str) -> CommunicationsHelper:
    try:
        ser = CommunicationsHelper(port, BAUD_RATE)
        print(f"Serial connected on port: {port}")
        return ser
    except serial.SerialException as e:
        raise Exception(f"Serial error: {e}")


class RaceApp(tk.Tk):
    class State(Enum):
        WAITING = 0,
        RACE = 1


    def __init__(self, port):
        # GUI Stuff
        super().__init__()
        self.title("10-Lane Race Timer")
        self.configure(bg=BG)
        self.resizable(True, True)
        self.minsize(680, 750)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._lb_font     = None   # dynamically resized font

        # Setup serial
        self.port: str         = port
        self.ser = make_serial(port)

        # Logic stuff
        self.state = self.State.WAITING

        self.start_time   = 0
        self.lane_times: list[int | str | None]   = [None] * NUM_LANES
        self.finish_order: list[int] = []

        self.heat_number  = 1


        # Audio
        self._jaws_played = False
        self._mp3_proc = set()


        self.build_ui()
        self.init_output_files()
        self.start_serial_worker()
        self.poll_ui()

    # ── UI ────────────────────────────────────────────────────────────────────

    def build_ui(self):
        # ── Fonts (larger base sizes for big screens) ──────────
        hdr_font   = tkfont.Font(family="Helvetica",   size=16, weight="bold")
        big_font   = tkfont.Font(family="Courier New", size=48, weight="bold")
        lane_font  = tkfont.Font(family="Courier New", size=15, weight="bold")
        lbl_font   = tkfont.Font(family="Helvetica",   size=12)
        btn_font   = tkfont.Font(family="Helvetica",   size=14, weight="bold")
        rank_font  = tkfont.Font(family="Courier New", size=14, weight="bold")
        team_font  = tkfont.Font(family="Helvetica",   size=13, weight="bold")
        heat_font  = tkfont.Font(family="Helvetica",   size=20, weight="bold")
        cd_font    = tkfont.Font(family="Courier New", size=72, weight="bold")
        self._cd_font   = cd_font
        self._lane_font = lane_font

        # ── Clock ─────────────────────────────────────────────
        clock_frame = tk.Frame(self, bg=BG, pady=10)
        clock_frame.pack(fill="x", expand=False)

        tk.Label(clock_frame, text="ELAPSED TIME", font=hdr_font,
                 bg=BG, fg=ACCENT).pack()
        self.clock_lbl = tk.Label(clock_frame, text="00:00.000",
                                  font=big_font, bg=BG, fg=GOLD)
        self.clock_lbl.pack()

        # ── Editable heat name ─────────────────────────────────
        self.heat_var = tk.StringVar(value="HEAT  1")
        self.heat_entry = tk.Entry(
            clock_frame,
            textvariable=self.heat_var,
            font=heat_font,
            bg=ENTRY_BG, fg=ACCENT,
            insertbackground=ACCENT,
            selectbackground=ACCENT,
            selectforeground=BG,
            justify="center",
            relief="groove", bd=2,
            width=20,
        )
        self.heat_entry.pack(pady=(4, 2))

        self.status_lbl = tk.Label(clock_frame, text="Waiting for race start...",
                                   font=lbl_font, bg=BG, fg=TEXT)
        self.status_lbl.pack(pady=(2, 0))

        # ── Buttons ───────────────────────────────────────────
        btn_frame = tk.Frame(self, bg=BG, pady=8)
        btn_frame.pack()

        self.start_btn = tk.Button(
            btn_frame, text="START RACE",
            font=btn_font, bg=BTN_START, fg="white",
            relief="flat", padx=18, pady=8,
            command=self.start_countdown, cursor="hand2"
        )
        self.start_btn.grid(row=0, column=0, padx=10)

        self.stop_btn = tk.Button(
            btn_frame, text="STOP  /  DNF",
            font=btn_font, bg=BTN_STOP, fg="white",
            relief="flat", padx=18, pady=8,
            command=self.stop_race, cursor="hand2"
        )
        # Only shown while a race is active
        self.stop_btn.grid(row=0, column=1, padx=10)
        self.stop_btn.grid_remove()

        self.reset_btn = tk.Button(
            btn_frame, text="RESET",
            font=btn_font, bg=BTN_RESET, fg="white",
            relief="flat", padx=18, pady=8,
            command=self.reset, cursor="hand2"
        )
        self.reset_btn.grid(row=0, column=2, padx=10)

        # ── Lane panels ───────────────────────────────────────
        lanes_outer = tk.Frame(self, bg=BG, padx=10, pady=4)
        lanes_outer.pack(fill="both", expand=True)
        lanes_outer.columnconfigure(0, weight=1)
        lanes_outer.columnconfigure(1, weight=1)
        for r in range(5):
            lanes_outer.rowconfigure(r, weight=1)

        self.lane_frames    = []
        self.lane_time_lbls = []
        self.lane_rank_lbls = []
        self.team_vars      = []
        self.team_entries   = []

        for i in range(NUM_LANES):
            grid_row, col = divmod(i, 2)

            frm = tk.Frame(lanes_outer, bg=LANE_PENDING, padx=10, pady=6)
            frm.grid(row=grid_row, column=col, padx=5, pady=4, sticky="nsew")
            frm.columnconfigure(0, weight=1)

            # Row 0: lane label + rank badge
            top_row = tk.Frame(frm, bg=LANE_PENDING)
            top_row.pack(fill="x")
            top_row.columnconfigure(0, weight=1)

            tk.Label(top_row, text=f"LANE {i+1:02d}", font=lbl_font,
                     bg=LANE_PENDING, fg=ACCENT).grid(row=0, column=0, sticky="w")

            rank_lbl = tk.Label(top_row, text="", font=rank_font,
                                bg=LANE_PENDING, fg=GOLD, width=4)
            rank_lbl.grid(row=0, column=1, sticky="e")

            # Row 1: editable team name
            team_var = tk.StringVar(value=f"Team {i + 1}")
            team_entry = tk.Entry(
                frm, textvariable=team_var,
                font=team_font,
                bg=ENTRY_BG, fg=ENTRY_FG,
                insertbackground=ENTRY_FG,
                selectbackground=ACCENT,
                selectforeground=BG,
                relief="groove", bd=2, width=22,
            )
            team_entry.pack(fill="x", pady=(4, 2))

            # Row 2: finish time
            time_lbl = tk.Label(frm, text="--:--.---", font=lane_font,
                                bg=LANE_PENDING, fg=TEXT)
            time_lbl.pack(anchor="w", pady=(2, 0))

            self.lane_frames.append(frm)
            self.lane_time_lbls.append(time_lbl)
            self.lane_rank_lbls.append(rank_lbl)
            self.team_vars.append(team_var)
            self.team_entries.append(team_entry)

        # ── Leaderboard ───────────────────────────────────────
        lb_outer = tk.Frame(self, bg=PANEL_BG, padx=12, pady=8)
        lb_outer.pack(fill="both", expand=True, padx=10, pady=(4, 4))
        lb_outer.rowconfigure(1, weight=1)
        lb_outer.columnconfigure(0, weight=1)

        tk.Label(lb_outer, text="LEADERBOARD", font=hdr_font,
                 bg=PANEL_BG, fg=ACCENT).grid(row=0, column=0, sticky="w")

        # Dynamic font — starts at size 14, rescaled on <Configure>
        self._lb_font = tkfont.Font(family="Courier New", size=14, weight="bold")

        self.lb_text = tk.Text(
            lb_outer,
            font=self._lb_font,
            bg=PANEL_BG, fg=TEXT,
            relief="flat", state="disabled",
        )
        self.lb_text.grid(row=1, column=0, sticky="nsew")

        # Scroll bar for edge cases
        lb_scroll = tk.Scrollbar(lb_outer, command=self.lb_text.yview,
                                  bg=PANEL_BG, troughcolor=PANEL_BG)
        lb_scroll.grid(row=1, column=1, sticky="ns")
        self.lb_text.config(yscrollcommand=lb_scroll.set)

        # Rescale leaderboard font when the text widget resizes
        self.lb_text.bind("<Configure>", self.resize_lb_font)

        # ── Status bar ────────────────────────────────────────
        self.save_lbl = tk.Label(self, text="",
                                 font=tkfont.Font(family="Helvetica", size=10),
                                 bg=BG, fg="#88cc88")
        self.save_lbl.pack(pady=(2, 0))

        self.serial_lbl = tk.Label(self, text="Serial: connecting...",
                                   font=tkfont.Font(family="Helvetica", size=10),
                                   bg=BG, fg="#888888")
        self.serial_lbl.pack(pady=(0, 6))

    # ── Leaderboard font scaling ──────────────────────────────────────────────

    def resize_lb_font(self, event):
        """Recalculate the leaderboard font size to fill the widget."""
        w = event.width
        h = event.height
        if w < 10 or h < 10:
            return

        num_lines = NUM_LANES + 3   # header + separator + 10 rows
        # Courier New char is ~0.6× width-to-height ratio
        size_by_height = max(8, int(h / (num_lines * 1.55)))
        size_by_width  = max(8, int(w / (50 * 0.62)))   # ~50 chars per line
        new_size = min(size_by_height, size_by_width)

        if new_size != self._lb_font.cget("size"):
            self._lb_font.configure(size=new_size)

    # ── Countdown ─────────────────────────────────────────────────────────────

    def start_countdown(self):
        """Kick off 3-2-1-GO before sending START to the Arduino."""
        self.start_btn.config(state="disabled")
        self.reset_btn.config(state="disabled")
        self.reset_state()
        self.do_countdown(3)

    def do_countdown(self, count):
        if count > 0:
            self.clock_lbl.config(text=str(count), fg=CD_RED,
                                  font=self._cd_font)
            self.status_lbl.config(text="Get ready...")
            play_beep(freq=660, duration_ms=200)          # short tick
            self.after(1000, self.do_countdown, count - 1)
        else:
            self.clock_lbl.config(text="GO!", fg=BTN_START,
                                  font=self._cd_font)
            play_beep(freq=1100, duration_ms=600)         # long GO tone
            self.after(400, self.launch_race)

    def launch_race(self):
        self.start_time = time.time()
        self.state = self.State.RACE
        self.finish_order = []
        self.lane_times = [None] * NUM_LANES

        self.status_lbl.config(text="Race in progress...")
        self.start_btn.config(state="disabled")
        self.stop_btn.grid()  # show STOP button
        self.heat_entry.config(state="disabled")
        for e in self.team_entries:
            e.config(state="disabled")
        # Restore the normal clock font
        self.clock_lbl.config(
            text="00:00.000", fg=GOLD,
            font=tkfont.Font(family="Courier New", size=48, weight="bold")
        )
        self.reset_btn.config(state="normal")
        if random.random() < 1:
            play_mp3(self, "chicken.mp3")


    # Music
    def stop_mp3(self):
        """Kill all currently playing mp3 processes."""
        for proc in list(self._mp3_proc):  # snapshot so we can mutate safely
            if proc.poll() is None:
                proc.terminate()
        self._mp3_proc.clear()

    # ── Serial ────────────────────────────────────────────────────────────────

    def start_serial_worker(self):
        threading.Thread(target=self.serial_reader, daemon=True).start()

    def serial_reader(self):
        while True:
            try:
                lane = self.ser.read()
                if lane:
                    self.after(0, self.handle_lane_event, lane)
            except Exception as ex:
                print(f"Got exception during reading. Not crashing in case not fatal. {ex}")

    def handle_lane_event(self, line: int):
        if self.state == self.State.WAITING:
            # print("Got an event during WAITING state. Ignoring")
            pass
        elif (line - 1) not in self.finish_order:
            ms = self.get_time_since_start()
            self.record_finish(line, ms)

    # ── State ─────────────────────────────────────────────────────────────────

    def record_finish(self, lane, ms):
        lane_idx = lane - 1
        self.lane_times[lane_idx] = ms
        if len(self.finish_order) == 0:
            if NUM_LANES == 1:
                self.stop_mp3()
            play_mp3(self, "i_feel_good.mp3")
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

        self.build_leaderboard()

        if len(self.finish_order) == NUM_LANES:
            self.finish_race()


    def finish_race(self):
        if NUM_LANES != 1:
            self.stop_mp3()
        self.state = self.State.WAITING
        self.status_lbl.config(text="Race complete!")
        self.start_btn.config(state="normal")
        self.stop_btn.grid_remove()  # hide STOP button
        self.heat_entry.config(state="normal")
        self.save_results()
        for e in self.team_entries:
            e.config(state="normal")


    def stop_race(self):
        """Stop the race early — unfinished lanes are marked DNF."""
        if self.state == self.State.WAITING:
            return

        self.state = self.state.WAITING
        # Mark every lane that hasn't finished as DNF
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

        self.build_leaderboard()
        self.save_results()

    def build_leaderboard(self):
        finished = sorted(
            [(i, t) for i, t in enumerate(self.lane_times)
             if t is not None and t != "DNF"],
            key=lambda x: x[1]
        )
        dnf_lanes = [(i, t) for i, t in enumerate(self.lane_times) if t == "DNF"]
        pending   = [(i, t) for i, t in enumerate(self.lane_times) if t is None]

        medals = {0: "1st", 1: "2nd", 2: "3rd"}
        lines  = [f"{'POS':<5} {'TEAM':<22} {'LANE':<6} {'TIME'}"]
        lines.append("-" * 46)

        for rank, (lane_idx, ms) in enumerate(finished):
            team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
            pos  = medals.get(rank, f" #{rank+1}")
            lines.append(f"{pos:<5} {team:<22} L{lane_idx+1:<5} {fmt_ms(ms)}")

        if dnf_lanes:
            lines.append("")
            for lane_idx, _ in dnf_lanes:
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                lines.append(f"{'DNF':<5} {team:<22} L{lane_idx+1:<5} DNF")

        if pending:
            lines.append("")
            for i, (lane_idx, _) in enumerate(pending):
                lines.append(f" #{len(finished)+len(dnf_lanes)+i+1:<4} "
                             f"{'---':<22} {'---':<6} --:--.---")

        self.lb_text.config(state="normal")
        self.lb_text.delete("1.0", "end")
        self.lb_text.insert("end", "\n".join(lines))
        self.lb_text.config(state="disabled")

    # ── Export ────────────────────────────────────────────────────────────────

    def init_output_files(self):
        if not os.path.exists(CSV_PATH):
            with open(CSV_PATH, "w", newline="", encoding="utf-8") as f:
                csv.writer(f).writerow(
                    ["datetime", "heat_label", "heat_number", "rank",
                     "lane", "team", "time_ms", "time_fmt"]
                )
        if not os.path.exists(TXT_PATH):
            with open(TXT_PATH, "w", encoding="utf-8") as f:
                f.write("10-Lane Race Timer -- Results Log\n")
                f.write(f"Session started: "
                        f"{datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")

        self.save_lbl.config(
            text=f"Saving to: {os.path.basename(CSV_PATH)}  &  "
                 f"{os.path.basename(TXT_PATH)}"
        )

    def save_results(self):
        finished = sorted(
            [(i, t) for i, t in enumerate(self.lane_times)
             if t is not None and t != "DNF"],
            key=lambda x: x[1]
        )
        dnf_lanes = [(i, t) for i, t in enumerate(self.lane_times) if t == "DNF"]

        now_str    = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        heat_label = self.heat_var.get().strip() or f"Heat {self.heat_number}"
        heat_num   = self.heat_number

        # CSV
        with open(CSV_PATH, "a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            for rank, (lane_idx, ms) in enumerate(finished):
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                writer.writerow([now_str, heat_label, heat_num, rank + 1,
                                 lane_idx + 1, team, ms, fmt_ms(ms)])
            for lane_idx, _ in dnf_lanes:
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                writer.writerow([now_str, heat_label, heat_num, "DNF",
                                 lane_idx + 1, team, "DNF", "DNF"])

        # TXT
        with open(TXT_PATH, "a", encoding="utf-8") as f:
            f.write(f"\n{'='*50}\n")
            f.write(f"  {heat_label}  --  {now_str}\n")
            f.write(f"{'='*50}\n")
            f.write(f"  {'POS':<6}{'TEAM':<24}{'LANE':<8}{'TIME'}\n")
            f.write(f"  {'-'*44}\n")
            medals_txt = {0: "1st   ", 1: "2nd   ", 2: "3rd   "}
            for rank, (lane_idx, ms) in enumerate(finished):
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                pos  = medals_txt.get(rank, f"  #{rank+1:<3} ")
                f.write(f"  {pos}  {team:<24} L{lane_idx+1:<6} {fmt_ms(ms)}\n")
            for lane_idx, _ in dnf_lanes:
                team = self.team_vars[lane_idx].get() or f"Team {lane_idx+1}"
                f.write(f"  {'DNF':<6}  {team:<24} L{lane_idx+1:<6} DNF\n")
            f.write("\n")

        self.save_lbl.config(
            text=f'"{heat_label}" saved to race_results.csv and race_results.txt'
        )
        self.heat_number += 1
        # Suggest the next heat name only if it still looks like "HEAT N"
        current = self.heat_var.get().strip()
        if current.upper().startswith("HEAT"):
            self.heat_var.set(f"HEAT  {self.heat_number}")

    # ── Buttons ───────────────────────────────────────────────────────────────

    def reset(self):
        self.stop_mp3()
        self.state = self.State.WAITING
        self.lane_times = [None] * NUM_LANES
        self.finish_order = []
        self._jaws_played = False
        self.start_time = time.time()

        self.reset_state()

        self.status_lbl.config(text="Reset -- press START RACE when ready")
        self.start_btn.config(state="normal")
        self.reset_btn.config(state="normal")
        self.stop_btn.grid_remove()
        self.start_time  = 0
        self.clock_lbl.config(
            text="00:00.000", fg=GOLD,
            font=tkfont.Font(family="Courier New", size=48, weight="bold")
        )
        self.heat_entry.config(state="normal")
        for e in self.team_entries:
            e.config(state="normal")

    def reset_state(self):
        for i in range(NUM_LANES):
            frm = self.lane_frames[i]
            top_row = frm.winfo_children()[0]
            for widget in [frm, top_row]:
                widget.config(bg=LANE_PENDING)
            for widget in top_row.winfo_children():
                if isinstance(widget, tk.Label):
                    widget.config(bg=LANE_PENDING)
            self.lane_time_lbls[i].config(bg=LANE_PENDING, text="--:--.---", fg=TEXT)
            self.lane_rank_lbls[i].config(bg=LANE_PENDING, text="")
        self.build_leaderboard()

    # ── Clock loop ────────────────────────────────────────────────────────────

    def poll_ui(self):
        if self.state == self.State.RACE:
            elapsed = self.get_time_since_start()
            self.clock_lbl.config(text=fmt_ms(elapsed))
            # Play jaws.mp3 once when the clock crosses 2:30 (150 000 ms)
            if not self._jaws_played and elapsed >= 150_000:
                self._jaws_played = True
                play_mp3(self, "jaws.mp3")
        self.after(50, self.poll_ui)

    def get_time_since_start(self) -> float:
        return (time.time() - self.start_time) * 1000

    def destroy(self):
        self.stop_mp3()
        super().destroy()


if __name__ == "__main__":
    port = sys.argv[1] if len(sys.argv) > 1 else auto_detect_port()
    RaceApp(port).mainloop()
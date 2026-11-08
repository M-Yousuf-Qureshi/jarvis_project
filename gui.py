import math
import threading
import time
from modules.command_text import normalize_command
import tkinter as tk
import psutil

import main
from modules.memory_db import log_interaction
from modules.stt_engine import listen_for_command, submit_typed_command
from modules.tts_engine import speak


class JarvisArcHUD(tk.Tk):
    def __init__(self, smoke_test=False):
        super().__init__()
        if smoke_test:
            self.withdraw()
            self.wm_attributes("-alpha", 0.0)

        self.title("J.A.R.V.I.S. - MARK VII HUD SYSTEM")
        self.geometry("1100x720")
        self.configure(bg="#030812")
        self.resizable(True, True)

        # UI Color Palette
        self.CYAN = "#00F0FF"
        self.BLUE_GLOW = "#0077FF"
        self.DARK_BG = "#050C1A"
        self.PANEL_BG = "#081426"
        self.TEXT_FG = "#38BDF8"

        # State Variables & Lifecycle Flags
        self.state = "STANDBY"
        self.is_running = True
        self.rotation_angle = 0

        # Build Main UI Layout
        self.setup_ui()

        # Start Arc Reactor Graphics Animation Loop
        self.animate_arc_reactor()

        # Start Metric Diagnostics Monitor
        self.update_metrics_loop()

        # Start maximized, retaining the title bar and Windows taskbar.
        self.wm_state("zoomed")

        # Launch Voice Assistant Loop
        if not smoke_test:
            self.after(1000, self.start_voice_assistant)

    def setup_ui(self):
        """Constructs the Iron Man HUD layout matching the target interface."""
        # --- Top Header Bar ---
        top_bar = tk.Frame(self, bg=self.PANEL_BG, height=35)
        top_bar.pack(fill="x", side="top", padx=10, pady=(8, 0))

        title_label = tk.Label(
            top_bar,
            text="J.A.R.V.I.S.  //  MARK VII INTERFACE",
            font=("Consolas", 12, "bold"),
            bg=self.PANEL_BG,
            fg=self.CYAN,
        )
        title_label.pack(side="left", padx=15)

        self.clock_label = tk.Label(
            top_bar,
            text="00:00:00 PKT",
            font=("Consolas", 11, "bold"),
            bg=self.PANEL_BG,
            fg=self.TEXT_FG,
        )
        self.clock_label.pack(side="right", padx=15)
        self.update_clock()

        # --- Main Layout Workspace ---
        main_frame = tk.Frame(self, bg="#030812")
        main_frame.pack(fill="both", expand=True, padx=10, pady=10)

        # ------------------- LEFT PANEL: STATUS & METRICS -------------------
        left_panel = tk.Frame(
            main_frame,
            bg=self.PANEL_BG,
            width=220,
            highlightbackground=self.CYAN,
            highlightthickness=1,
        )
        left_panel.pack(side="left", fill="y", padx=(0, 10))
        left_panel.pack_propagate(False)

        tk.Label(
            left_panel,
            text="SYSTEM PROTOCOLS",
            font=("Consolas", 11, "bold"),
            bg=self.PANEL_BG,
            fg=self.CYAN,
        ).pack(pady=(15, 10))

        # Protocol Indicators
        protocols = [
            ("SYSTEM ONLINE", "#00FF66"),
            ("OVERRIDE ENABLED", self.CYAN),
            ("VOICE LINK: ACTIVE", "#38BDF8"),
            ("AI CORE: GEMINI", self.CYAN),
            ("GMAIL/SMTP: READY", self.CYAN),
            ("WHATSAPP: CONNECTED", "#00FF66"),
            ("FILE DISPATCH: READY", "#00FF66"),
        ]

        for text, color in protocols:
            btn_frame = tk.Frame(
                left_panel,
                bg="#0D1F38",
                highlightbackground=color,
                highlightthickness=1,
            )
            btn_frame.pack(fill="x", padx=12, pady=4)
            lbl = tk.Label(
                btn_frame,
                text=f"● {text}",
                font=("Consolas", 9, "bold"),
                bg="#0D1F38",
                fg=color,
                anchor="w",
            )
            lbl.pack(fill="x", padx=8, pady=5)

        tk.Label(
            left_panel,
            text="HARDWARE METRICS",
            font=("Consolas", 11, "bold"),
            bg=self.PANEL_BG,
            fg=self.CYAN,
        ).pack(pady=(20, 10))

        self.cpu_lbl = tk.Label(
            left_panel,
            text="CPU: 0%",
            font=("Consolas", 10),
            bg=self.PANEL_BG,
            fg=self.TEXT_FG,
            anchor="w",
        )
        self.cpu_lbl.pack(fill="x", padx=15, pady=3)

        self.ram_lbl = tk.Label(
            left_panel,
            text="RAM: 0%",
            font=("Consolas", 10),
            bg=self.PANEL_BG,
            fg=self.TEXT_FG,
            anchor="w",
        )
        self.ram_lbl.pack(fill="x", padx=15, pady=3)

        self.disk_lbl = tk.Label(
            left_panel,
            text="DISK: 0%",
            font=("Consolas", 10),
            bg=self.PANEL_BG,
            fg=self.TEXT_FG,
            anchor="w",
        )
        self.disk_lbl.pack(fill="x", padx=15, pady=3)

        # ------------------- CENTER CANVAS: ARC REACTOR -------------------
        center_frame = tk.Frame(main_frame, bg="#030812")
        center_frame.pack(side="left", fill="both", expand=True)

        self.hud_canvas = tk.Canvas(
            center_frame,
            width=500,
            height=580,
            bg="#030812",
            highlightthickness=0,
        )
        self.hud_canvas.pack(fill="both", expand=True)

        # ------------------- RIGHT PANEL: CONSOLE TERMINAL -------------------
        right_panel = tk.Frame(
            main_frame,
            bg=self.PANEL_BG,
            width=330,
            highlightbackground=self.CYAN,
            highlightthickness=1,
        )
        right_panel.pack(side="right", fill="y", padx=(10, 0))
        right_panel.pack_propagate(False)

        tk.Label(
            right_panel,
            text="NEURAL TERMINAL LOG",
            font=("Consolas", 11, "bold"),
            bg=self.PANEL_BG,
            fg=self.CYAN,
        ).pack(pady=(10, 5))

        # Terminal Log Box
        log_frame = tk.Frame(right_panel, bg="#030812")
        log_frame.pack(fill="both", expand=True, padx=10, pady=5)

        self.log_box = tk.Text(
            log_frame,
            bg="#030812",
            fg=self.TEXT_FG,
            font=("Consolas", 9),
            bd=0,
            wrap="word",
            padx=8,
            pady=8,
        )
        self.log_box.pack(fill="both", expand=True)

        # Type a command instead of speaking it (also answers JARVIS's questions)
        tk.Label(
            right_panel,
            text="TYPE A COMMAND",
            font=("Consolas", 9, "bold"),
            bg=self.PANEL_BG,
            fg=self.TEXT_FG,
            anchor="w",
        ).pack(fill="x", padx=12)

        input_frame = tk.Frame(right_panel, bg=self.PANEL_BG)
        input_frame.pack(fill="x", padx=10, pady=(2, 6))

        self.input_entry = tk.Entry(
            input_frame,
            font=("Consolas", 10),
            bg="#030812",
            fg=self.TEXT_FG,
            insertbackground=self.CYAN,
            relief="flat",
            highlightthickness=1,
            highlightbackground=self.BLUE_GLOW,
            highlightcolor=self.CYAN,
        )
        self.input_entry.pack(side="left", fill="x", expand=True, ipady=4)
        self.input_entry.bind("<Return>", self.submit_typed)

        tk.Button(
            input_frame,
            text="SEND",
            font=("Consolas", 9, "bold"),
            bg="#0D1F38",
            fg=self.CYAN,
            activebackground="#143055",
            activeforeground="#FFFFFF",
            bd=1,
            relief="solid",
            command=self.submit_typed,
        ).pack(side="right", padx=(6, 0))

        # Bottom Command Control Bar
        bottom_controls = tk.Frame(right_panel, bg=self.PANEL_BG)
        bottom_controls.pack(fill="x", padx=10, pady=10)

        self.status_lbl = tk.Label(
            bottom_controls,
            text="SYSTEM: STANDBY",
            font=("Consolas", 10, "bold"),
            bg=self.PANEL_BG,
            fg=self.CYAN,
        )
        self.status_lbl.pack(anchor="w", pady=(0, 5))

        btn_stop = tk.Button(
            bottom_controls,
            text="SYSTEM SHUTDOWN",
            font=("Consolas", 9, "bold"),
            bg="#380A0A",
            fg="#FF4444",
            activebackground="#551111",
            activeforeground="#FFFFFF",
            bd=1,
            relief="solid",
            command=self.shutdown_system,
        )
        btn_stop.pack(fill="x")

    def animate_arc_reactor(self):
        """Draws and rotates the central Iron Man Arc Reactor HUD graphics safely."""
        if not self.is_running:
            return

        try:
            self.hud_canvas.delete("all")
            cx, cy = 250, 270

            color_map = {
                "STANDBY": self.CYAN,
                "LISTENING": "#00FF66",
                "PROCESSING": "#FFB703",
                "SPEAKING": "#FF0055",
            }
            main_color = color_map.get(self.state, self.CYAN)

            # Outer Reticles
            self.hud_canvas.create_oval(cx - 210, cy - 210, cx + 210, cy + 210, outline="#072B45", width=2)
            self.hud_canvas.create_oval(cx - 190, cy - 190, cx + 190, cy + 190, outline="#0A3A5C", width=1)

            # Segmented Arcs
            for angle in range(0, 360, 45):
                rad = math.radians(angle + self.rotation_angle)
                x1 = cx + 180 * math.cos(rad)
                y1 = cy + 180 * math.sin(rad)
                x2 = cx + 195 * math.cos(rad)
                y2 = cy + 195 * math.sin(rad)
                self.hud_canvas.create_line(x1, y1, x2, y2, fill=main_color, width=2)

            # Concentric Dashed Energy Rings
            self.hud_canvas.create_oval(cx - 160, cy - 160, cx + 160, cy + 160, outline=main_color, width=2, dash=(12, 8))
            self.hud_canvas.create_oval(cx - 130, cy - 130, cx + 130, cy + 130, outline="#0A507A", width=1, dash=(6, 6))

            # Core
            self.hud_canvas.create_oval(cx - 95, cy - 95, cx + 95, cy + 95, fill="#042038", outline=main_color, width=3)
            self.hud_canvas.create_oval(cx - 70, cy - 70, cx + 70, cy + 70, fill="#083B66", outline=self.CYAN, width=2)
            self.hud_canvas.create_oval(cx - 45, cy - 45, cx + 45, cy + 45, fill=main_color, outline="#FFFFFF", width=1)

            # Label
            self.hud_canvas.create_text(cx, cy, text="JARVIS", font=("Consolas", 12, "bold"), fill="#FFFFFF" if self.state == "SPEAKING" else "#030812")

            # Dynamic Waveform Audio Bars
            wave_y = cy + 220
            for i in range(-12, 13):
                bar_x = cx + (i * 12)
                height = (math.sin(self.rotation_angle * 0.1 + i) * 18 + 22) if self.state in ["LISTENING", "SPEAKING"] else 6
                self.hud_canvas.create_line(bar_x, wave_y - height, bar_x, wave_y + height, fill=main_color, width=3)

            # Fit the original 500-by-540 drawing into the current canvas.
            width = max(1, self.hud_canvas.winfo_width())
            height = max(1, self.hud_canvas.winfo_height())
            scale = min(width / 500, height / 540)
            self.hud_canvas.scale("all", 0, 0, scale, scale)
            self.hud_canvas.move("all", (width - 500 * scale) / 2, (height - 540 * scale) / 2)

            self.rotation_angle = (self.rotation_angle + 2) % 360
            self.after(30, self.animate_arc_reactor)
        except Exception:
            pass

    def set_state(self, state_name: str):
        if self.is_running:
            self.state = state_name
            self.status_lbl.config(text=f"SYSTEM: {state_name}")

    def log(self, text: str):
        if self.is_running:
            self.log_box.insert("end", f"{text}\n\n")
            self.log_box.see("end")

    def submit_typed(self, event=None):
        """Sends the typed text to JARVIS as if it had been spoken."""
        text = self.input_entry.get().strip()
        if not text:
            return
        self.input_entry.delete(0, "end")
        submit_typed_command(text)

    def speak_and_animate(self, text: str):
        self.set_state("SPEAKING")
        speak(text)
        self.set_state("LISTENING")

    def update_clock(self):
        if not self.is_running:
            return
        try:
            current_time = time.strftime("%H:%M:%S PKT")
            self.clock_label.config(text=current_time)
            self.after(1000, self.update_clock)
        except Exception:
            pass

    def update_metrics_loop(self):
        if not self.is_running:
            return
        try:
            self.cpu_lbl.config(text=f"CPU:  {psutil.cpu_percent()}%")
            self.ram_lbl.config(text=f"RAM:  {psutil.virtual_memory().percent}%")
            self.disk_lbl.config(text=f"DISK: {psutil.disk_usage('C:').percent}%")
            self.after(2000, self.update_metrics_loop)
        except Exception:
            pass

    def start_voice_assistant(self):
        threading.Thread(target=self.voice_loop, daemon=True).start()

    def speak_task(self, text):
        """Make multi-step task prompts visible in the HUD as well as audible."""
        self.after(0, self.log, f"[JARVIS]: {text}")
        self.after(0, self.set_state, "SPEAKING")
        speak(text)
        self.after(0, self.set_state, "LISTENING")

    def voice_loop(self):
        self.after(0, self.log, "Say Jarvis for a new voice command. At a task prompt, speak or type your reply.")
        main.speak = self.speak_task
        self.set_state("SPEAKING")
        main.greet_user()
        main.start_reminder_watcher(speak_fn=self.speak_and_animate, log_fn=self.log)
        self.set_state("LISTENING")

        while self.is_running:
            self.set_state("LISTENING")
            query = listen_for_command()

            if not query or query == "none":
                continue

            query = normalize_command(query)
            query_lower = query.lower()
            self.log(f"[USER]: {query}")
            log_interaction("USER", query)

            # 1. Exit Directive
            if main.is_exit_command(query_lower):
                self.log("[JARVIS]: Shutting down systems. Goodbye!")
                self.speak_and_animate("Shutting down systems. Goodbye!")
                self.shutdown_system()
                break

            self.set_state("PROCESSING")

            # 2. Multi-step skills: send file, summarize, clipboard, briefing
            #    (must stay BEFORE the email/WhatsApp message routes)
            if main.is_extra_command(query_lower):
                self.log("[JARVIS]: Executing task...")
                log_interaction("JARVIS", "Executing task...")
                self.set_state("SPEAKING")
                main.handle_extra_commands(query)
                continue

            # 3. Email Route
            if any(
                cmd in query_lower
                for cmd in [
                    "send email",
                    "send an email",
                    "email send",
                    "mail someone",
                    "write email",
                    "service send email",
                ]
            ):
                main.handle_email_flow(initial_query=query)
                continue

            # 4. Email Reading Route
            if any(
                cmd in query_lower
                for cmd in [
                    "check email",
                    "read email",
                    "check my inbox",
                    "unread emails",
                    "any new emails",
                ]
            ):
                self.speak_and_animate("Checking your inbox...")
                summary = main.read_unread_emails()
                self.log(f"[JARVIS]: {summary}")
                log_interaction("JARVIS", summary)
                self.speak_and_animate(summary)
                continue

            # 5. WhatsApp Route
            if any(
                cmd in query_lower
                for cmd in [
                    "send whatsapp",
                    "whatsapp message",
                    "send a whatsapp",
                    "message on whatsapp",
                    "write whatsapp",
                    "send message in whatsapp",
                    "send message on whatsapp",
                    "send message to",
                    "send a message to",
                    "send a message",
                    "send message",
                    "message to",
                ]
            ):
                main.handle_ai_whatsapp_flow(query=query)
                continue

            # 6. System Tasks
            sys_resp = main.process_system_command(query)
            if sys_resp:
                self.log(f"[JARVIS]: {sys_resp}")
                log_interaction("JARVIS", sys_resp)
                self.speak_and_animate(sys_resp)
                continue

            # 7. Web Tasks
            web_resp = main.process_web_command(query)
            if web_resp:
                self.log(f"[JARVIS]: {web_resp}")
                log_interaction("JARVIS", web_resp)
                self.speak_and_animate(web_resp)
                continue

            # 8. Fallback Gemini AI Engine
            ai_resp = main.ask_gemini(query)
            self.log(f"[JARVIS]: {ai_resp}")
            log_interaction("JARVIS", ai_resp)
            self.speak_and_animate(ai_resp)

    def shutdown_system(self):
        """Cleanly stops animation threads and closes window without exceptions."""
        self.is_running = False
        self.after(100, self.destroy)


if __name__ == "__main__":
    import sys
    if "--smoke-test" in sys.argv:
        import json
        import traceback
        from pathlib import Path
        result_path = Path(sys.argv[sys.argv.index("--smoke-test") + 1])
        try:
            app = JarvisArcHUD(smoke_test=True)
            app.update_idletasks()
            app.update()
            if app.wm_state() != "zoomed" or not all(app.resizable()):
                raise RuntimeError("HUD did not start maximized and resizable")
            app.destroy()
            result_path.write_text(json.dumps({"ok": True, "hud": "initialized"}), encoding="utf-8")
        except Exception:
            result_path.write_text(json.dumps({"ok": False, "error": traceback.format_exc()}), encoding="utf-8")
            sys.exit(1)
    else:
        app = JarvisArcHUD()
        app.mainloop()

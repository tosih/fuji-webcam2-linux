#!/usr/bin/python3

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Pango
import collections
import os
import subprocess
import signal
import shutil
import tempfile
import threading
import time

VIDEO_DEVICE = "/dev/video2"
VIDEO_SIZE = "1024x768"

class FujiWebcamApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="Fuji Webcam", type=Gtk.WindowType.TOPLEVEL)
        self.set_name("fuji-window")
        self.set_default_size(620, 560)
        self.set_resizable(True)
        self.set_icon_name("camera-video-symbolic")

        # Process tracking
        self.gphoto_process = None
        self.ffmpeg_process = None
        self.is_streaming = False
        self.stream_starting = False
        self.closing = False
        self.loopback_owned = False
        self.diagnostics = {}
        self.stream_lock = threading.RLock()
        self.update_status("Setting up your camera...", "blue",
                           "Checking USB access and preparing the virtual webcam.")
        self.startup_done = threading.Event()
        self.stop_requested = False
        self.state_lock = threading.Lock()
        self.session_generation = 0
        self.stop_state_lock = threading.Lock()
        self.stopping = False
        self.stop_finished = threading.Event()
        self.stop_finished.set()
        self.progress_active = False
        self.progress_fraction = 0.0
        self.debug_log = None

        # Camera monitoring
        self.camera_monitor_active = True
        self.camera_connected = False
        self.monitor_thread = None

        # Placeholder streaming
        self.placeholder_process = None
        self.is_placeholder_streaming = False

        self.install_styles()

        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        vbox.set_border_width(24)
        self.add(vbox)

        # Header: compact instrument-panel feel, with a clear connection badge.
        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        camera_icon = Gtk.Image.new_from_icon_name("camera-photo", Gtk.IconSize.DIALOG)
        camera_icon.get_style_context().add_class("camera-icon")
        header.pack_start(camera_icon, False, False, 0)
        title_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
        title_box.set_valign(Gtk.Align.CENTER)
        title_label = Gtk.Label(label="FUJI WEBCAM", xalign=0)
        title_label.get_style_context().add_class("app-title")
        title_box.pack_start(title_label, False, False, 0)
        subtitle = Gtk.Label(label="Fujifilm X-T2 / X-T3  ·  USB live view", xalign=0)
        subtitle.get_style_context().add_class("caption")
        title_box.pack_start(subtitle, False, False, 0)
        header.pack_start(title_box, True, True, 0)
        self.connection_badge = Gtk.Label(label="SETUP")
        self.connection_badge.get_style_context().add_class("badge")
        self.connection_badge.set_valign(Gtk.Align.CENTER)
        header.pack_start(self.connection_badge, False, False, 0)
        vbox.pack_start(header, False, False, 0)

        status_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        status_card.get_style_context().add_class("card")
        eyebrow = Gtk.Label(label="CAMERA LINK", xalign=0)
        eyebrow.get_style_context().add_class("eyebrow")
        status_card.pack_start(eyebrow, False, False, 0)
        status_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.status_dot = Gtk.Label(label="●", xalign=0)
        self.status_dot.get_style_context().add_class("status-idle")
        status_row.pack_start(self.status_dot, False, False, 0)
        self.status_label = Gtk.Label(label="Waiting for camera...", xalign=0)
        self.status_label.get_style_context().add_class("status-title")
        self.status_label.set_line_wrap(True)
        self.status_label.set_line_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self.status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.status_label.set_lines(2)
        status_row.pack_start(self.status_label, True, True, 0)
        status_card.pack_start(status_row, False, False, 0)
        self.status_detail = Gtk.Label(
            label="Connect your camera, then start the virtual webcam.", xalign=0
        )
        self.status_detail.get_style_context().add_class("secondary")
        self.status_detail.set_line_wrap(True)
        status_card.pack_start(self.status_detail, False, False, 0)
        self.startup_progress = Gtk.ProgressBar()
        self.startup_progress.set_fraction(0)
        self.startup_progress.get_style_context().add_class("quality-progress")
        status_card.pack_start(self.startup_progress, False, False, 0)
        vbox.pack_start(status_card, False, False, 0)

        format_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        for title, value in [
            ("VIDEO", "XGA  ·  1024 × 768"),
            ("FORMAT", "RAW  ·  YUY2"),
            ("OUTPUT", "/dev/video2"),
        ]:
            format_item = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=5)
            format_item.get_style_context().add_class("tile")
            title_item = Gtk.Label(label=title, xalign=0)
            title_item.get_style_context().add_class("eyebrow")
            value_item = Gtk.Label(label=value, xalign=0)
            value_item.get_style_context().add_class("tile-value")
            format_item.pack_start(title_item, False, False, 0)
            format_item.pack_start(value_item, False, False, 0)
            format_box.pack_start(format_item, True, True, 0)
        vbox.pack_start(format_box, False, False, 0)

        button_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.start_button = Gtk.Button(label="Start Webcam")
        self.start_button.connect("clicked", self.on_start_clicked)
        self.start_button.set_size_request(170, 46)
        self.start_button.get_style_context().add_class("primary-button")
        start_icon = Gtk.Image.new_from_icon_name("media-record-symbolic", Gtk.IconSize.BUTTON)
        self.start_button.set_image(start_icon)
        self.start_button.set_always_show_image(True)
        button_box.pack_start(self.start_button, True, True, 0)

        self.stop_button = Gtk.Button(label="Stop")
        self.stop_button.connect("clicked", lambda _button: self.on_stop_clicked())
        self.stop_button.set_sensitive(False)
        self.stop_button.set_size_request(130, 46)
        self.stop_button.get_style_context().add_class("stop-button")
        stop_icon = Gtk.Image.new_from_icon_name("media-playback-stop-symbolic", Gtk.IconSize.BUTTON)
        self.stop_button.set_image(stop_icon)
        self.stop_button.set_always_show_image(True)
        button_box.pack_start(self.stop_button, True, True, 0)
        vbox.pack_start(button_box, False, False, 0)

        details_header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        details_title = Gtk.Label(label="ACTIVITY LOG", xalign=0)
        details_title.get_style_context().add_class("eyebrow")
        details_header.pack_start(details_title, False, False, 0)
        details_hint = Gtk.Label(label="Capture details & diagnostics", xalign=0)
        details_hint.get_style_context().add_class("caption")
        details_header.pack_start(details_hint, False, False, 0)
        self.clear_button = Gtk.Button(label="Clear")
        self.clear_button.connect("clicked", self.clear_log)
        self.clear_button.set_relief(Gtk.ReliefStyle.NONE)
        self.clear_button.get_style_context().add_class("clear-button")
        details_header.pack_end(self.clear_button, False, False, 0)
        self.log_revealer = Gtk.Revealer(transition_type=Gtk.RevealerTransitionType.SLIDE_DOWN)
        log_frame = Gtk.Frame()
        log_frame.get_style_context().add_class("log-frame")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_size_request(-1, 150)
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_view.set_left_margin(14)
        self.log_view.set_right_margin(14)
        self.log_view.set_top_margin(12)
        self.log_view.set_bottom_margin(12)
        self.log_buffer = self.log_view.get_buffer()
        self.log_buffer.create_tag("muted", foreground="#91a0af")
        self.log_buffer.create_tag("blue", foreground="#72c5e5")
        self.log_buffer.create_tag("green", foreground="#65d7ae")
        self.log_buffer.create_tag("yellow", foreground="#e5bf7c")
        self.log_buffer.create_tag("orange", foreground="#efa46a")
        self.log_buffer.create_tag("red", foreground="#f08e8e")
        log_scroll.add(self.log_view)
        log_frame.add(log_scroll)
        self.log_revealer.add(log_frame)
        self.log_toggle = Gtk.CheckButton(label="Show activity log")
        self.log_toggle.get_style_context().add_class("log-toggle")
        self.log_toggle.connect("toggled", self.toggle_log)
        details_header.pack_start(self.log_toggle, False, False, 0)
        self.log_revealer.set_reveal_child(False)
        vbox.pack_start(details_header, False, False, 0)
        vbox.pack_start(self.log_revealer, True, True, 0)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        footer_icon = Gtk.Image.new_from_icon_name("dialog-information-symbolic", Gtk.IconSize.MENU)
        footer_icon.get_style_context().add_class("caption")
        footer.pack_start(footer_icon, False, False, 0)
        info_label = Gtk.Label(
            label="Close Google Meet's camera settings before starting the webcam."
        )
        info_label.get_style_context().add_class("caption")
        footer.pack_start(info_label, False, False, 0)
        version_label = Gtk.Label(label="FUJI X  ·  USB")
        version_label.get_style_context().add_class("caption")
        footer.pack_end(version_label, False, False, 0)
        vbox.pack_end(footer, False, False, 0)
        self.log_revealer.set_no_show_all(True)
        self.log_revealer.hide()

        # Connect window close event
        self.connect("delete-event", self.on_window_close)

        # Setup v4l2loopback on startup (in background thread)
        startup_thread = threading.Thread(target=self.startup_setup)
        startup_thread.daemon = True
        startup_thread.start()

    def install_styles(self):
        provider = Gtk.CssProvider()
        provider.load_from_data(b"""
            #fuji-window { background: #13181e; color: #edf2f7; }
            #fuji-window label { color: #edf2f7; }
            .app-title { font-size: 27px; font-weight: 700; letter-spacing: 2px; }
            .camera-icon { color: #72d0d9; }
            .caption { color: #91a0af; font-size: 12px; }
            .card, .tile { background: #1b242d; border: 1px solid #293641;
                border-radius: 12px; padding: 20px; }
            .tile { padding: 13px 15px; }
            .badge { color: #9dabb9; background: #26323d; border-radius: 12px;
                padding: 6px 11px; font-size: 10px; font-weight: 700; letter-spacing: 1px; }
            .badge-connected { color: #86dfbd; background: #1f3b35; }
            .badge-active { color: #a0e5ed; background: #173b43; }
            .badge-warning { color: #edc58b; background: #413324; }
            .badge-error { color: #f2a2a2; background: #44282c; }
            .secondary { color: #9aaaba; font-size: 13px; }
            .eyebrow { color: #8395a7; font-size: 10px; font-weight: 700;
                letter-spacing: 1.5px; }
            .tile-value { color: #dae3eb; font-size: 12px; font-weight: 600; }
            .status-title { font-size: 19px; font-weight: 600; }
            .status-idle { color: #8395a7; font-size: 19px; }
            .status-connected { color: #65d7ae; font-size: 19px; }
            .status-active { color: #72d0d9; font-size: 19px; }
            .status-warning { color: #e5bf7c; font-size: 19px; }
            .status-error { color: #f08e8e; font-size: 19px; }
            .quality-progress { min-height: 4px; }
            .quality-progress trough { background: #2c3944; border: none;
                border-radius: 2px; }
            .quality-progress progress { background: #6db7c4; border-radius: 2px; }
            button { background-image: none; font-weight: 600; }
            .primary-button { color: #0b2027; background-image: none;
                background: #88d7df; border: 0; border-radius: 8px;
                box-shadow: none; text-shadow: none; }
            .primary-button:hover { background: #b2e8ec; }
            .primary-button:active { background: #6db7c4; }
            .primary-button:disabled { color: #73818c; background: #2a343d; }
            .stop-button { color: #e2b2b7; background: #302329;
                background-image: none; border: 1px solid #63424d;
                border-radius: 8px; box-shadow: none; }
            .stop-button:hover { background: #52313b; }
            .stop-button:disabled { color: #78838f; background: #1b242d;
                border-color: #2b3945; }
            .log-frame { background: #0e1318; border: 1px solid #27323c;
                border-radius: 8px; }
            .log-frame textview, .log-frame textview text {
                background: #0e1318; color: #c3cdd8;
                font-family: monospace; font-size: 9pt; }
            .log-toggle label { color: #a9b7c5; font-size: 12px; }
            .log-toggle check { min-width: 16px; min-height: 16px; }
            .clear-button { color: #89bfd1; background: transparent;
                border: 0; border-radius: 5px; box-shadow: none;
                padding: 3px 8px; font-size: 12px; }
            .clear-button:hover { background: #25333f; }
        """)
        Gtk.StyleContext.add_provider_for_screen(
            self.get_screen(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

    def set_badge(self, text, state="idle"):
        context = self.connection_badge.get_style_context()
        for style in list(context.list_classes()):
            if style.startswith("badge-"):
                context.remove_class(style)
        context.add_class(f"badge-{state}")
        self.connection_badge.set_text(text)

    def update_status(self, message, color="gray", detail=None):
        def _update():
            states = {
                "green": "connected", "blue": "active", "yellow": "warning",
                "orange": "warning", "red": "error", "gray": "idle"
            }
            state = states.get(color, "idle")
            if state in ("connected", "error", "idle"):
                self.progress_active = False
                self.startup_progress.hide()
            self.status_label.get_style_context().remove_class("title-warning")
            self.status_dot.get_style_context().remove_class("status-idle")
            self.status_dot.get_style_context().remove_class("status-connected")
            self.status_dot.get_style_context().remove_class("status-active")
            self.status_dot.get_style_context().remove_class("status-warning")
            self.status_dot.get_style_context().remove_class("status-error")
            self.status_dot.get_style_context().add_class(f"status-{state}")
            self.status_label.set_text(message)
            self.status_detail.set_text(detail or self.detail_for_status(message))
            labels = {
                "connected": "CONNECTED", "active": "ACTIVE",
                "warning": "ATTENTION", "error": "ERROR", "idle": "IDLE"
            }
            self.set_badge(labels[state], state)
        GLib.idle_add(_update)

    @staticmethod
    def detail_for_status(message):
        if "Streaming active" in message:
            return "Your virtual camera is live. It is ready for Meet, Zoom, and other apps."
        if "Camera ready" in message or "Waiting screen" in message:
            return "USB camera detected. Start the webcam, then select Fuji X in your video app."
        if "Waiting for camera" in message:
            return "Connect the camera over USB and choose PC AUTO or USB TETHER mode."
        if "stopped" in message or "Ended" in message:
            return "The camera session has ended. Start a new session when you are ready."
        return "Your virtual camera is being prepared. Keep the app open while streaming."

    def toggle_log(self, button):
        if button.get_active():
            self.log_revealer.show_all()
        self.log_revealer.set_reveal_child(button.get_active())

    def clear_log(self, _button):
        self.log_buffer.set_text("")

    def log(self, message, color=None):
        def _log():
            if color == "red" and not self.log_toggle.get_active():
                self.log_toggle.set_active(True)
            tag = self.log_buffer.get_tag_table().lookup(color or "muted")
            end_iter = self.log_buffer.get_end_iter()
            self.log_buffer.insert_with_tags(end_iter, message + "\n", tag)
            self.log_view.scroll_to_iter(self.log_buffer.get_end_iter(), 0.0, False, 0.0, 0.0)
        GLib.idle_add(_log)

    def advance_progress(self):
        if self.progress_active:
            self.progress_fraction = min(self.progress_fraction + 0.06, 0.92)
            self.startup_progress.set_fraction(self.progress_fraction)
        return self.progress_active

    def start_progress(self):
        def _start():
            self.progress_active = True
            self.progress_fraction = 0.04
            self.startup_progress.set_fraction(self.progress_fraction)
            self.startup_progress.show()
            GLib.timeout_add(350, self.advance_progress)
        GLib.idle_add(_start)

    def stop_progress(self):
        def _stop():
            self.progress_active = False
            self.startup_progress.hide()
        GLib.idle_add(_stop)

    def startup_setup(self):
        """Prepare the USB device without prompting in a terminal-less GTK launch."""
        self.start_progress()
        # Setup v4l2loopback module without requiring a terminal password prompt.
        if self.setup_v4l2loopback() and self.wait_for_video_device():
            self.log(f"Virtual camera device {VIDEO_DEVICE} is ready", "green")
            self.update_status("Camera ready", "green",
                               "The virtual camera is ready. Connect your camera or begin streaming.")
            if not self.device_in_use():
                self.loopback_owned = True
                self.start_placeholder_stream()
            else:
                self.log("Video device already has a producer; leaving it untouched.", "yellow")
        else:
            self.log("Warning: Could not setup virtual camera device", "yellow")

        # Start camera monitoring after setup
        self.start_camera_monitoring()
        self.startup_done.set()

    def device_in_use(self):
        """Avoid changing loopback controls owned by a separate stream process."""
        try:
            result = subprocess.run(
                ["fuser", VIDEO_DEVICE], stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=3
            )
            return result.returncode == 0
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"Could not check whether {VIDEO_DEVICE} is in use: {error}", "red")
            return True

    def start_placeholder_stream(self):
        """Validate the output format before retaining the waiting screen."""
        if (self.closing or self.stop_requested or self.stream_starting
                or self.is_placeholder_streaming or self.is_streaming
                or self.gphoto_process is not None
                or not self.loopback_owned):
            return False
        with self.stream_lock:
            if (self.closing or self.stop_requested or self.stream_starting
                    or self.is_streaming or self.gphoto_process is not None):
                return False
            if self.placeholder_process is not None:
                return False
            self.set_video_control("keep_format", 0)
            time.sleep(0.5)
            if self.closing or self.stop_requested or self.stream_starting:
                return False
            try:
                process = subprocess.Popen([
                    "ffmpeg", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-i", f"color=c=black:s={VIDEO_SIZE}:r=30",
                    "-vf", "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:text='Waiting for Fuji X-T2/3...':fontcolor=white:fontsize=36:x=(w-text_w)/2:y=(h-text_h)/2",
                    "-vcodec", "rawvideo", "-pix_fmt", "yuyv422",
                    "-f", "v4l2", VIDEO_DEVICE
                ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                self.placeholder_process = process
                for _ in range(50):
                    if self.closing or self.stop_requested or self.stream_starting:
                        self.stop_process(process)
                        self.placeholder_process = None
                        return False
                    if self.video_format_ready(output=True):
                        if self.set_video_control("keep_format", 1):
                            self.is_placeholder_streaming = True
                            self.log("Waiting screen ready - camera is visible to applications", "green")
                            self.update_status("Camera ready - Waiting screen active", "green")
                            return True
                        break
                    if process.poll() is not None:
                        break
                    time.sleep(0.1)
                self.log("Could not configure the waiting screen.", "yellow")
            except OSError as error:
                self.log(f"Could not start placeholder stream: {error}", "yellow")
            if self.placeholder_process is process:
                self.stop_process(process)
                self.placeholder_process = None
            return False

    def stop_placeholder_stream(self):
        """Release the output format before handing the device to the camera."""
        process, self.placeholder_process = self.placeholder_process, None
        was_placeholder_streaming = self.is_placeholder_streaming
        self.is_placeholder_streaming = False
        self.stop_process(process)
        if was_placeholder_streaming:
            self.set_video_control("keep_format", 0)

    def stream_log(self, process, source):
        """Drain output and retain only the last few diagnostics in the GUI."""
        diagnostics = collections.deque(maxlen=8)
        self.diagnostics[process] = diagnostics
        try:
            for line in process.stderr:
                line = line.strip()
                if not line:
                    continue
                diagnostics.append(line)
                if "PTP Device Busy" in line:
                    continue
                self.log(f"{source}: {line}")
            if diagnostics:
                self.log(f"Last {source} messages: {' | '.join(diagnostics)}", "yellow")
        except (OSError, ValueError):
            pass

    @staticmethod
    def camera_is_fuji(output):
        return "fuji" in output.lower() or "x-t3" in output.lower() or "x-t2" in output.lower()

    @staticmethod
    def stop_process(process, signal_number=signal.SIGTERM):
        """Give a subprocess time to close its device before forcing a stop."""
        if not process:
            return
        try:
            if process.poll() is None:
                process.send_signal(signal_number)
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        except ProcessLookupError:
            pass

    def set_video_control(self, control, value):
        try:
            subprocess.run([
                "v4l2-ctl", f"--device={VIDEO_DEVICE}",
                f"--set-ctrl={control}={value}"
            ], check=True, capture_output=True, text=True, timeout=3)
            return True
        except (OSError, subprocess.SubprocessError) as error:
            self.log(f"Could not set {control}={value}: {error}", "yellow")
            return False

    def video_format_ready(self, output=False):
        """The new driver exposes the negotiated format only while producing."""
        try:
            option = "--get-fmt-video-out" if output else "--get-fmt-video"
            result = subprocess.run([
                "v4l2-ctl", f"--device={VIDEO_DEVICE}", option
            ], capture_output=True, text=True, timeout=3)
            for line in result.stdout.splitlines():
                line = line.strip()
                if line.startswith("Width/Height"):
                    return line.rsplit(":", 1)[-1].strip() == "1024/768"
        except (OSError, subprocess.SubprocessError):
            pass
        return False

    def monitor_stream(self, gphoto, ffmpeg):
        """Enable persistent capture only after FFmpeg sets up real video."""
        for _ in range(60):
            if not self.is_streaming or gphoto is not self.gphoto_process:
                return
            if gphoto.poll() is not None or ffmpeg.poll() is not None:
                GLib.idle_add(self.stream_exited, gphoto, ffmpeg)
                return
            if self.video_format_ready():
                if self.set_video_control("keep_format", 1):
                    self.log("Camera initialized. You may open Google Meet now.", "green")
                    self.update_status("Streaming active", "blue")
                else:
                    self.log("Video is running, but viewer reconnects may stop it.", "yellow")
                break
            time.sleep(1)
        else:
            self.log("No video format was established within 60 seconds.", "red")
            self.log(f"Capture diagnostics: {self.debug_log}", "yellow")

        while self.is_streaming and gphoto is self.gphoto_process and not self.closing:
            if gphoto.poll() is not None or ffmpeg.poll() is not None:
                GLib.idle_add(self.stream_exited, gphoto, ffmpeg)
                return
            time.sleep(1)

    def stream_exited(self, gphoto, ffmpeg):
        """Update GTK promptly while a worker releases the device."""
        if gphoto is not self.gphoto_process:
            return False
        self.is_streaming = False
        self.stream_starting = False
        self.log(f"gphoto2 exited ({gphoto.poll()}); FFmpeg exited ({ffmpeg.poll()})", "red")
        self.log(f"Capture diagnostics: {self.debug_log}", "yellow")
        self.log("If the camera is busy, power it off and reconnect its USB cable.", "yellow")
        self.update_status("Stream stopped unexpectedly", "red")
        self.start_button.set_sensitive(False)
        self.stop_button.set_sensitive(False)
        threading.Thread(target=self.stop_streaming, daemon=True).start()
        return False

    def check_camera_connection(self):
        """Check if camera is currently connected (non-blocking)"""
        try:
            result = subprocess.run(
                ["gphoto2", "--auto-detect"],
                capture_output=True,
                text=True,
                timeout=3
            )
            return result.returncode == 0 and self.camera_is_fuji(result.stdout)
        except (OSError, subprocess.SubprocessError):
            return False

    def monitor_camera_loop(self):
        """Background loop to monitor camera connection"""
        import time

        while self.camera_monitor_active and not self.closing:
            # Do not overwrite the more specific state of a running setup.
            if not self.is_streaming and not self.stream_starting:
                was_connected = self.camera_connected
                self.camera_connected = self.check_camera_connection()

                # Log status changes
                if self.camera_connected and not was_connected:
                    self.log("Camera connected and ready", "green")
                    self.update_status("Camera ready - Click Start to begin", "green")
                elif not self.camera_connected and was_connected:
                    self.log("Camera disconnected", "orange")
                    self.update_status("Waiting for camera...", "orange")

                # Wait 2 seconds before next check
                time.sleep(2)
            else:
                # When streaming, check less frequently (every 5 seconds)
                # This is just to update state when streaming stops
                time.sleep(5)

    def start_camera_monitoring(self):
        """Start the background camera monitoring thread"""
        if self.monitor_thread is None or not self.monitor_thread.is_alive():
            self.camera_monitor_active = True
            self.monitor_thread = threading.Thread(target=self.monitor_camera_loop)
            self.monitor_thread.daemon = True
            self.monitor_thread.start()
            self.log("Camera monitoring started", "blue")

    def stop_camera_monitoring(self):
        """Stop the background camera monitoring thread"""
        self.camera_monitor_active = False
        if self.monitor_thread:
            self.monitor_thread.join(timeout=3)

    def wait_for_video_device(self):
        """Wait for udev to grant access after loading the kernel module."""
        for _ in range(25):
            if os.access(VIDEO_DEVICE, os.W_OK):
                return True
            time.sleep(0.2)
        self.log(f"{VIDEO_DEVICE} is missing or not writable", "red")
        return False

    def check_dependencies(self):
        """Check if required dependencies are installed"""
        self.log("Checking dependencies...", "blue")

        deps = {
            "gphoto2": "gphoto2",
            "ffmpeg": "ffmpeg",
            "v4l2-ctl": "v4l-utils"
        }

        missing = []
        for cmd, package in deps.items():
            if shutil.which(cmd) is None:
                missing.append(package)

        if missing:
            self.log(f"Missing dependencies: {', '.join(missing)}", "red")
            self.log("Installing dependencies...", "yellow")
            try:
                subprocess.run(["sudo", "apt", "update"], check=True)
                subprocess.run(["sudo", "apt", "install", "-y"] + missing, check=True)
                self.log("Dependencies installed successfully", "green")
            except (OSError, subprocess.CalledProcessError) as error:
                self.log(f"Failed to install dependencies: {error}", "red")
                return False
        else:
            self.log("All dependencies installed", "green")

        return True

    def setup_v4l2loopback(self):
        """Setup v4l2loopback kernel module"""
        self.log("Setting up v4l2loopback module...", "blue")

        # Check if module is loaded
        if os.path.isdir("/sys/module/v4l2loopback"):
            self.log("v4l2loopback module already loaded", "green")
            return True

        # Do not try to replace a manually registered DKMS module with a package.
        if shutil.which("modinfo") and subprocess.run(
            ["modinfo", "v4l2loopback"], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL
        ).returncode != 0:
            self.log("Installing v4l2loopback-dkms...", "yellow")
            try:
                subprocess.run(["sudo", "apt", "update"], check=True)
                subprocess.run(["sudo", "apt", "install", "-y", "v4l2loopback-dkms"], check=True)
            except subprocess.CalledProcessError:
                self.log("Failed to install v4l2loopback-dkms", "red")
                return False

        self.log("Loading v4l2loopback module...", "yellow")
        try:
            subprocess.run([
                "sudo", "modprobe", "v4l2loopback",
                "devices=1", "video_nr=2",
                "card_label=Fuji X", "exclusive_caps=1"
            ], check=True)
            self.log("v4l2loopback module loaded successfully", "green")
            return True
        except (OSError, subprocess.CalledProcessError) as error:
            self.log(f"Failed to load v4l2loopback module: {error}", "red")
            return False

    def new_capture_session(self):
        """Start a generation and invalidate all earlier setup threads."""
        with self.state_lock:
            self.session_generation += 1
            self.stop_requested = False
            self.stop_state_lock.acquire()
            self.stopping = False
            self.stop_state_lock.release()
            self.stop_finished.set()
            return self.session_generation

    def session_cancelled(self, generation=None):
        if generation is None:
            with self.state_lock:
                return self.closing or self.stop_requested
        with self.state_lock:
            return (self.closing or self.stop_requested or
                    generation != self.session_generation)

    def cancel_capture_session(self):
        """Make all outstanding setup attempts stale before taking the lock."""
        with self.state_lock:
            self.session_generation += 1
            self.stop_requested = True

    def detect_camera(self):
        """Detect if Fuji camera is connected"""
        self.log("Detecting Fuji X-T2/3 camera...", "blue")
        self.update_status("Detecting camera...", "orange")

        try:
            result = subprocess.run(
                ["gphoto2", "--auto-detect"],
                capture_output=True,
                text=True,
                timeout=5
            )

            if self.camera_is_fuji(result.stdout):
                self.log("Camera detected successfully!", "green")
                return True
            else:
                self.log("Camera not detected", "red")
                self.log("Please ensure:", "yellow")
                self.log("  - Camera is connected via USB", "yellow")
                self.log("  - Camera is powered on", "yellow")
                self.log("  - USB mode is set to 'PC AUTO' or 'USB TETHER'", "yellow")
                return False
        except subprocess.TimeoutExpired:
            self.log("Camera detection timed out", "red")
            return False
        except Exception as e:
            self.log(f"Error detecting camera: {e}", "red")
            return False

    def kill_interfering_processes(self):
        """Release GNOME's camera holder without killing unrelated gphoto2 sessions."""
        subprocess.run(["pkill", "-x", "gvfsd-gphoto2"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        # Let any earlier capture owned by this app release the PTP session.
        time.sleep(1)

    def start_streaming(self, generation=None):
        """Create children under the same lock Stop uses to collect them."""
        if self.session_cancelled(generation):
            return False
        self.log("Starting webcam stream...", "blue")
        self.update_status("Initializing camera...", "blue")
        with self.stream_lock:
            self.stream_starting = True
            self.stop_placeholder_stream()
            if self.session_cancelled(generation):
                self.stream_starting = False
                return False
            if not self.loopback_owned and self.device_in_use():
                self.log(f"{VIDEO_DEVICE} is already in use by another application.", "red")
                self.log("Stop the other webcam stream before starting it here.", "yellow")
                return False

            gphoto = None
            ffmpeg = None
            try:
                with tempfile.NamedTemporaryFile(
                    prefix="fuji-webcam-", suffix=".log", delete=False
                ) as debug_file:
                    self.debug_log = debug_file.name
                # The pipe is opened before gphoto2 is published to Stop, so its
                # producer cannot block writing while no FFmpeg reader exists.
                gphoto = subprocess.Popen([
                    "gphoto2", "--debug", f"--debug-logfile={self.debug_log}",
                    "--stdout", "--capture-movie"
                ], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    text=True, encoding="utf-8", errors="replace", bufsize=1)
                ffmpeg = subprocess.Popen([
                    "ffmpeg", "-hide_banner", "-loglevel", "warning",
                    "-f", "mjpeg", "-i", "pipe:0",
                    "-vcodec", "rawvideo", "-pix_fmt", "yuyv422",
                    "-color_range", "jpeg", "-f", "v4l2", VIDEO_DEVICE
                ], stdin=gphoto.stdout, stdout=subprocess.DEVNULL,
                    stderr=subprocess.PIPE, text=True, encoding="utf-8",
                    errors="replace", bufsize=1)
                gphoto.stdout.close()  # ffmpeg now owns the camera-data pipe.
                self.gphoto_process = gphoto
                self.ffmpeg_process = ffmpeg
                self.is_streaming = True
                if self.session_cancelled(generation):
                    self.gphoto_process = None
                    self.ffmpeg_process = None
                    self.is_streaming = False
                    self.stop_process(gphoto, signal.SIGINT)
                    self.stop_process(ffmpeg, signal.SIGINT)
                    return False
                for process, source in [(gphoto, "gphoto2"), (ffmpeg, "FFmpeg")]:
                    threading.Thread(
                        target=self.stream_log, args=(process, source),
                        daemon=True
                    ).start()
                threading.Thread(
                    target=self.monitor_stream, args=(gphoto, ffmpeg), daemon=True
                ).start()
                self.log("Capture started; waiting for a valid video format...", "blue")
                self.log(f"Capture diagnostics: {self.debug_log}", "blue")
                return True
            except (OSError, subprocess.SubprocessError) as error:
                self.stop_process(gphoto, signal.SIGINT)
                self.stop_process(ffmpeg, signal.SIGINT)
                self.log(f"Failed to start stream: {error}", "red")
                return False
            finally:
                self.stream_starting = False

    def stop_streaming(self):
        """Own a Stop request once, then release its state for future starts."""
        with self.stop_state_lock:
            if self.stopping:
                return False
            self.stopping = True
            self.stop_finished.clear()
        self.cancel_capture_session()
        self.stop_owned_processes()
        return True

    def stop_owned_processes(self):
        """Can only be invoked by the Stop worker or app shutdown."""
        with self.stream_lock:
            was_streaming = self.is_streaming or self.gphoto_process is not None
            self.is_streaming = False
            gphoto, self.gphoto_process = self.gphoto_process, None
            ffmpeg, self.ffmpeg_process = self.ffmpeg_process, None
            self.stop_process(gphoto, signal.SIGINT)
            self.stop_process(ffmpeg, signal.SIGINT)
            if self.loopback_owned:
                self.set_video_control("keep_format", 0)
        self.stream_starting = False
        if was_streaming:
            self.log("Webcam stream stopped", "yellow")
        with self.stop_state_lock:
            self.stopping = False
        self.stop_finished.set()
        GLib.idle_add(self.finish_stop)

    def shutdown_processes(self):
        """Stop owned processes even when another Stop callback is running."""
        self.cancel_capture_session()
        self.stop_finished.wait()
        self.stop_owned_processes()
        self.stop_placeholder_stream()
        GLib.idle_add(Gtk.main_quit)

    def finish_setup_start(self, started=False, failure=None):
        """Restore button state after setup, unless the user requested a stop."""
        if failure:
            self.update_status(failure, "red")
        if self.closing or self.stop_requested:
            self.start_button.set_sensitive(False)
            self.stop_button.set_sensitive(False)
        else:
            self.start_button.set_sensitive(not started)
            self.stop_button.set_sensitive(started)

    def setup_and_start(self, generation):
        """Cancel complete or incomplete setup work from an older generation."""
        if self.session_cancelled(generation):
            return
        if not self.check_dependencies():
            if not self.session_cancelled(generation):
                GLib.idle_add(self.finish_setup_start,
                              failure="Dependency installation failed")
            return
        if not self.detect_camera():
            if not self.session_cancelled(generation):
                GLib.idle_add(self.finish_setup_start, failure="Camera not detected")
            return
        if not self.startup_done.wait(timeout=20):
            if not self.session_cancelled(generation):
                GLib.idle_add(self.finish_setup_start,
                              failure="Video-device initialization did not finish")
            return
        if self.session_cancelled(generation):
            return
        if not self.loopback_owned:
            if self.device_in_use():
                if not self.session_cancelled(generation):
                    GLib.idle_add(
                        self.finish_setup_start,
                        failure="Stop the other webcam producer before starting GTK"
                    )
                return
            # The module may have been loaded after GTK startup.
            self.loopback_owned = True
        self.kill_interfering_processes()
        if self.session_cancelled(generation):
            return
        started = self.start_streaming(generation)
        if not self.session_cancelled(generation):
            GLib.idle_add(self.finish_setup_start, started)
        elif started:
            # Session publication is guarded, but retain this shutdown safeguard.
            self.stop_streaming()

    def on_start_clicked(self, button):
        """Handle start button click with a distinct cancelable generation."""
        if (self.stream_starting or self.is_streaming or
                self.gphoto_process is not None or self.closing):
            return
        generation = self.new_capture_session()
        self.log("=== Starting Fuji X-T2/3 Webcam ===", "blue")
        self.update_status("Initializing...", "blue")
        self.start_progress()

        self.stream_starting = True
        button.set_sensitive(False)
        self.stop_button.set_sensitive(True)

        # Run setup in background thread
        thread = threading.Thread(target=self.setup_and_start, args=(generation,))
        thread.daemon = True
        thread.start()

    def on_stop_clicked(self):
        """Keep GTK responsive while the camera session shuts down."""
        if self.stop_requested:
            return
        self.stop_requested = True
        self.log("=== Stopping Webcam ===", "blue")
        self.start_button.set_sensitive(False)
        self.stop_button.set_sensitive(False)
        threading.Thread(target=self.stop_streaming, daemon=True).start()

    def finish_stop(self):
        """Do not let an old Stop callback alter a newer active session."""
        if not self.closing and not self.is_streaming and self.gphoto_process is None:
            if not self.stream_starting:
                self.update_status("Stream stopped. Ready when you are.", "green")
                self.start_button.set_sensitive(True)
            self.stop_button.set_sensitive(False)
        return False

    def on_window_close(self, widget, event):
        """Handle window close event"""
        self.closing = True
        self.stop_requested = True
        self.camera_monitor_active = False
        threading.Thread(target=self.shutdown_processes, daemon=True).start()
        return True

def main():
    app = FujiWebcamApp()
    app.connect("destroy", Gtk.main_quit)
    app.show_all()
    Gtk.main()

if __name__ == "__main__":
    main()

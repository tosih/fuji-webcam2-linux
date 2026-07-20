#!/usr/bin/python3

import gi
gi.require_version('Gtk', '3.0')
from gi.repository import Gtk, GLib, Pango
import subprocess
import threading
import os
import signal

class FujiWebcamApp(Gtk.Window):
    def __init__(self):
        super().__init__(title="Fuji X-T2 Webcam")
        self.set_border_width(20)
        self.set_default_size(600, 500)
        self.set_resizable(False)

        # Process tracking
        self.gphoto_process = None
        self.ffmpeg_process = None
        self.is_streaming = False

        # Camera monitoring
        self.camera_monitor_active = True
        self.camera_connected = False
        self.monitor_thread = None

        # Placeholder streaming
        self.placeholder_process = None
        self.is_placeholder_streaming = False

        # Create main container
        vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=15)
        self.add(vbox)

        # Title
        title_label = Gtk.Label()
        title_label.set_markup("<span size='x-large' weight='bold'>Fuji X-T2 Webcam</span>")
        vbox.pack_start(title_label, False, False, 0)

        # Status section
        status_frame = Gtk.Frame(label="Status")
        status_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        status_box.set_border_width(10)
        status_frame.add(status_box)

        self.status_label = Gtk.Label()
        self.status_label.set_markup("<span foreground='orange'>Waiting for camera...</span>")
        self.status_label.set_line_wrap(True)
        self.status_label.set_max_width_chars(50)
        status_box.pack_start(self.status_label, False, False, 0)

        vbox.pack_start(status_frame, False, False, 0)

        # Log output section
        log_frame = Gtk.Frame(label="Output Log")
        log_scroll = Gtk.ScrolledWindow()
        log_scroll.set_size_request(-1, 200)
        log_scroll.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)

        self.log_view = Gtk.TextView()
        self.log_view.set_editable(False)
        self.log_view.set_cursor_visible(False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_buffer = self.log_view.get_buffer()

        # Set monospace font
        font_desc = Pango.FontDescription("monospace 9")
        self.log_view.modify_font(font_desc)

        log_scroll.add(self.log_view)
        log_frame.add(log_scroll)
        vbox.pack_start(log_frame, True, True, 0)

        # Button section
        button_box = Gtk.Box(spacing=10)
        button_box.set_halign(Gtk.Align.CENTER)

        self.start_button = Gtk.Button(label="Start Webcam")
        self.start_button.connect("clicked", self.on_start_clicked)
        self.start_button.set_size_request(150, 40)
        button_box.pack_start(self.start_button, False, False, 0)

        self.stop_button = Gtk.Button(label="Stop Webcam")
        self.stop_button.connect("clicked", self.on_stop_clicked)
        self.stop_button.set_sensitive(False)
        self.stop_button.set_size_request(150, 40)
        button_box.pack_start(self.stop_button, False, False, 0)

        vbox.pack_start(button_box, False, False, 0)

        # Info label
        info_label = Gtk.Label()
        info_label.set_markup("<span size='small' foreground='gray'>Video device: /dev/video2</span>")
        vbox.pack_start(info_label, False, False, 0)

        # Connect window close event
        self.connect("delete-event", self.on_window_close)

        # Setup v4l2loopback on startup (in background thread)
        startup_thread = threading.Thread(target=self.startup_setup)
        startup_thread.daemon = True
        startup_thread.start()

    def log(self, message, color=None):
        """Add a message to the log with optional color"""
        def _log():
            end_iter = self.log_buffer.get_end_iter()
            if color:
                tag = self.log_buffer.create_tag(None, foreground=color)
                self.log_buffer.insert_with_tags(end_iter, message + "\n", tag)
            else:
                self.log_buffer.insert(end_iter, message + "\n")

            # Auto-scroll to bottom
            end_iter = self.log_buffer.get_end_iter()
            self.log_view.scroll_to_iter(end_iter, 0.0, False, 0.0, 0.0)

        GLib.idle_add(_log)

    def update_status(self, message, color="gray"):
        """Update the status label"""
        def _update():
            self.status_label.set_markup(f"<span foreground='{color}'>{message}</span>")
        GLib.idle_add(_update)

    def startup_setup(self):
        """Setup v4l2loopback on app startup"""
        # Prompt for sudo password once at startup
        try:
            subprocess.run(["sudo", "-v"], check=True)
            self.log("Authentication successful", "green")
        except subprocess.CalledProcessError:
            self.log("Authentication failed - some features may not work", "red")

        self.log("Initializing virtual camera device...", "blue")

        # Setup v4l2loopback module
        if self.setup_v4l2loopback():
            self.log("Virtual camera device /dev/video2 is ready", "green")
            # Start placeholder stream so camera is visible in Google Meet, etc.
            self.start_placeholder_stream()
        else:
            self.log("Warning: Could not setup virtual camera device", "yellow")

        # Start camera monitoring after setup
        self.start_camera_monitoring()

    def start_placeholder_stream(self):
        """Start streaming a placeholder image to /dev/video2"""
        if self.is_placeholder_streaming or self.is_streaming:
            return

        try:
            # Use ffmpeg to create a placeholder with text
            # This creates a 1280x720 image with "Waiting for Fuji X-T2..." text
            self.placeholder_process = subprocess.Popen([
                "ffmpeg",
                "-f", "lavfi",
                "-i", "color=c=black:s=1280x720:r=30",
                "-vf", "drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf:text='Waiting for Fuji X-T2...':fontcolor=white:fontsize=48:x=(w-text_w)/2:y=(h-text_h)/2",
                "-vcodec", "rawvideo",
                "-pix_fmt", "yuyv422",
                "-f", "v4l2",
                "/dev/video2"
            ], stdout=subprocess.PIPE, stderr=subprocess.PIPE)

            self.is_placeholder_streaming = True
            self.log("Placeholder stream started - camera is now visible", "green")
        except Exception as e:
            self.log(f"Could not start placeholder stream: {e}", "yellow")

    def stop_placeholder_stream(self):
        """Stop the placeholder stream"""
        if self.placeholder_process:
            try:
                self.placeholder_process.terminate()
                self.placeholder_process.wait(timeout=5)
            except:
                self.placeholder_process.kill()
            self.placeholder_process = None
            self.is_placeholder_streaming = False
            self.log("Placeholder stream stopped", "blue")

    def check_camera_connection(self):
        """Check if camera is currently connected (non-blocking)"""
        try:
            result = subprocess.run(
                ["gphoto2", "--auto-detect"],
                capture_output=True,
                text=True,
                timeout=3
            )
            return "fuji" in result.stdout.lower() or "x-t2" in result.stdout.lower()
        except:
            return False

    def monitor_camera_loop(self):
        """Background loop to monitor camera connection"""
        import time

        while self.camera_monitor_active:
            # Only check when not streaming
            if not self.is_streaming:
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
            if subprocess.run(["which", cmd], capture_output=True).returncode != 0:
                missing.append(package)

        if missing:
            self.log(f"Missing dependencies: {', '.join(missing)}", "red")
            self.log("Installing dependencies...", "yellow")
            try:
                subprocess.run(["sudo", "apt", "update"], check=True)
                subprocess.run(["sudo", "apt", "install", "-y"] + missing, check=True)
                self.log("Dependencies installed successfully", "green")
            except subprocess.CalledProcessError:
                self.log("Failed to install dependencies", "red")
                return False
        else:
            self.log("All dependencies installed", "green")

        return True

    def setup_v4l2loopback(self):
        """Setup v4l2loopback kernel module"""
        self.log("Setting up v4l2loopback module...", "blue")

        # Check if module is loaded
        result = subprocess.run(["lsmod"], capture_output=True, text=True)
        if "v4l2loopback" in result.stdout:
            self.log("v4l2loopback module already loaded", "green")
            return True

        # Check if v4l2loopback-dkms is installed
        result = subprocess.run(["dpkg", "-l"], capture_output=True, text=True)
        if "v4l2loopback-dkms" not in result.stdout:
            self.log("Installing v4l2loopback-dkms...", "yellow")
            try:
                subprocess.run(["sudo", "apt", "install", "-y", "v4l2loopback-dkms"], check=True)
            except subprocess.CalledProcessError:
                self.log("Failed to install v4l2loopback-dkms", "red")
                return False

        # Load the module
        self.log("Loading v4l2loopback module...", "yellow")
        try:
            subprocess.run([
                "sudo", "modprobe", "v4l2loopback",
                "devices=1", "video_nr=2",
                "card_label=Fuji X-T2", "exclusive_caps=1"
            ], check=True)
            self.log("v4l2loopback module loaded successfully", "green")
            return True
        except subprocess.CalledProcessError:
            self.log("Failed to load v4l2loopback module", "red")
            return False

    def detect_camera(self):
        """Detect if Fuji camera is connected"""
        self.log("Detecting Fuji X-T2 camera...", "blue")
        self.update_status("Detecting camera...", "orange")

        try:
            result = subprocess.run(
                ["gphoto2", "--auto-detect"],
                capture_output=True,
                text=True,
                timeout=5
            )

            if "fuji" in result.stdout.lower() or "x-t2" in result.stdout.lower():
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
        """Kill processes that might interfere with camera"""
        self.log("Stopping interfering processes...", "blue")
        try:
            subprocess.run(["sudo", "pkill", "-f", "gvfs-gphoto2"],
                         stderr=subprocess.DEVNULL)
            subprocess.run(["sudo", "pkill", "-f", "gphoto2"],
                         stderr=subprocess.DEVNULL)
            GLib.usleep(1000000)  # Sleep 1 second
            self.log("Interfering processes stopped", "green")
        except Exception as e:
            self.log(f"Warning: {e}", "yellow")

    def start_streaming(self):
        """Start the webcam stream"""
        self.log("Starting webcam stream...", "blue")
        self.update_status("Streaming active", "green")

        # Stop placeholder stream first
        self.stop_placeholder_stream()

        try:
            # Start gphoto2
            self.gphoto_process = subprocess.Popen(
                ["gphoto2", "--stdout", "--capture-movie"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )

            # Start ffmpeg
            self.ffmpeg_process = subprocess.Popen(
                ["ffmpeg", "-i", "-", "-vcodec", "rawvideo",
                 "-pix_fmt", "yuyv422", "-color_range", "jpeg",
                 "-f", "v4l2", "/dev/video2"],
                stdin=self.gphoto_process.stdout,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE
            )

            self.log("Webcam stream started successfully!", "green")
            self.log("You can now use /dev/video2 in video applications", "green")
            self.is_streaming = True

        except Exception as e:
            self.log(f"Failed to start stream: {e}", "red")
            self.update_status("Failed to start stream", "red")
            self.stop_streaming()

    def stop_streaming(self):
        """Stop the webcam stream"""
        self.log("Stopping webcam stream...", "blue")
        self.is_streaming = False

        if self.ffmpeg_process:
            try:
                self.ffmpeg_process.terminate()
                self.ffmpeg_process.wait(timeout=5)
            except:
                self.ffmpeg_process.kill()
            self.ffmpeg_process = None

        if self.gphoto_process:
            try:
                self.gphoto_process.terminate()
                self.gphoto_process.wait(timeout=5)
            except:
                self.gphoto_process.kill()
            self.gphoto_process = None

        self.log("Webcam stream stopped", "yellow")
        self.update_status("Stream stopped", "gray")

        # Restart placeholder stream when camera streaming stops
        self.start_placeholder_stream()

    def setup_and_start(self):
        """Run full setup and start streaming"""
        # Check dependencies
        if not self.check_dependencies():
            self.update_status("Dependency installation failed", "red")
            GLib.idle_add(self.start_button.set_sensitive, True)
            GLib.idle_add(self.stop_button.set_sensitive, False)
            return

        # Note: v4l2loopback is already setup at startup, so we skip it here

        # Detect camera
        if not self.detect_camera():
            self.update_status("Camera not detected", "red")
            GLib.idle_add(self.start_button.set_sensitive, True)
            GLib.idle_add(self.stop_button.set_sensitive, False)
            return

        # Kill interfering processes
        self.kill_interfering_processes()

        # Start streaming
        self.start_streaming()

        GLib.idle_add(self.start_button.set_sensitive, False)
        GLib.idle_add(self.stop_button.set_sensitive, True)

    def on_start_clicked(self, button):
        """Handle start button click"""
        self.log("=== Starting Fuji X-T2 Webcam ===", "blue")
        self.update_status("Initializing...", "orange")

        button.set_sensitive(False)

        # Run setup in background thread
        thread = threading.Thread(target=self.setup_and_start)
        thread.daemon = True
        thread.start()

    def on_stop_clicked(self, button):
        """Handle stop button click"""
        self.log("=== Stopping Webcam ===", "blue")
        button.set_sensitive(False)

        self.stop_streaming()

        self.start_button.set_sensitive(True)

    def on_window_close(self, widget, event):
        """Handle window close event"""
        self.stop_camera_monitoring()
        if self.is_streaming:
            self.stop_streaming()
        self.stop_placeholder_stream()
        Gtk.main_quit()
        return False

def main():
    app = FujiWebcamApp()
    app.connect("destroy", Gtk.main_quit)
    app.show_all()
    Gtk.main()

if __name__ == "__main__":
    main()

"""Tkinter desktop GUI for uploading PDFs to kadusco.com and generating QR codes."""

from __future__ import annotations

import io
import os
import threading
import tkinter as tk
import webbrowser
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageTk

from uploader import (
    ServerConfig,
    build_public_url,
    generate_qr_png,
    generate_qr_svg,
    load_config,
    sanitize_filename,
    save_config,
    test_connection,
    upload_pdf,
    verify_public_url,
)


class PdfQrUploaderApp(tk.Tk):
    """Main desktop window for Kadus PDF -> QR Uploader."""

    def __init__(self) -> None:
        super().__init__()
        self.title("Kadus PDF → QR Uploader")
        self.geometry("760x760")
        self.minsize(700, 700)

        style = ttk.Style(self)
        if "clam" in style.theme_names():
            style.theme_use("clam")
        self.option_add("*Font", ("Segoe UI", 9))

        self.cfg = load_config()
        self.selected_pdf_path: str = ""
        self.qr_png_bytes: bytes | None = None
        self.qr_svg_bytes: bytes | None = None
        self._preview_photo: ImageTk.PhotoImage | None = None
        self._last_protocol = self.cfg.protocol

        self._build_vars()
        self._build_ui()
        self._apply_protocol_ui_state()
        self._update_target_url()

    def _build_vars(self) -> None:
        self.var_protocol = tk.StringVar(value=self.cfg.protocol)
        self.var_host = tk.StringVar(value=self.cfg.host)
        self.var_port = tk.StringVar(value=str(self.cfg.port))
        self.var_username = tk.StringVar(value=self.cfg.username)
        self.var_password = tk.StringVar(value=self.cfg.password)
        self.var_show_password = tk.BooleanVar(value=False)
        self.var_remote_dir = tk.StringVar(value=self.cfg.remote_dir)
        self.var_base_url = tk.StringVar(value=self.cfg.base_url)

        self.var_pdf_info = tk.StringVar(value="No PDF selected.")
        self.var_remote_filename = tk.StringVar(value="")
        self.var_target_url = tk.StringVar(value="")
        self.var_final_url = tk.StringVar(value="")
        self.var_status = tk.StringVar(value="Ready. Configure server settings and select a PDF.")

        self.var_base_url.trace_add("write", lambda *_: self._update_target_url())
        self.var_remote_filename.trace_add("write", lambda *_: self._update_target_url())

    def _build_ui(self) -> None:
        container = ttk.Frame(self, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        # 1. Server Settings
        srv_frame = ttk.LabelFrame(container, text="Server Settings", padding=10)
        srv_frame.pack(fill=tk.X, pady=(0, 10))
        srv_frame.columnconfigure(1, weight=1)
        srv_frame.columnconfigure(3, weight=1)

        ttk.Label(srv_frame, text="Protocol:").grid(row=0, column=0, sticky=tk.W, padx=(0, 6), pady=4)
        proto_cb = ttk.Combobox(
            srv_frame,
            textvariable=self.var_protocol,
            values=("WordPress", "FTP", "FTPS", "SFTP"),
            state="readonly",
            width=12,
        )
        proto_cb.grid(row=0, column=1, sticky=tk.W, pady=4)
        proto_cb.bind("<<ComboboxSelected>>", self._on_protocol_change)

        ttk.Label(srv_frame, text="Port:").grid(row=0, column=2, sticky=tk.W, padx=(12, 6), pady=4)
        self.entry_port = ttk.Entry(srv_frame, textvariable=self.var_port, width=10)
        self.entry_port.grid(row=0, column=3, sticky=tk.W, pady=4)

        ttk.Label(srv_frame, text="Host / Site URL:").grid(row=1, column=0, sticky=tk.W, padx=(0, 6), pady=4)
        ttk.Entry(srv_frame, textvariable=self.var_host).grid(
            row=1, column=1, columnspan=3, sticky=tk.EW, pady=4
        )

        ttk.Label(srv_frame, text="Username:").grid(row=2, column=0, sticky=tk.W, padx=(0, 6), pady=4)
        ttk.Entry(srv_frame, textvariable=self.var_username).grid(
            row=2, column=1, sticky=tk.EW, pady=4
        )

        ttk.Label(srv_frame, text="Password:").grid(row=2, column=2, sticky=tk.W, padx=(12, 6), pady=4)
        pw_box = ttk.Frame(srv_frame)
        pw_box.grid(row=2, column=3, sticky=tk.EW, pady=4)
        pw_box.columnconfigure(0, weight=1)
        self.entry_password = ttk.Entry(pw_box, textvariable=self.var_password, show="•")
        self.entry_password.grid(row=0, column=0, sticky=tk.EW)
        ttk.Checkbutton(
            pw_box,
            text="Show",
            variable=self.var_show_password,
            command=self._toggle_password,
        ).grid(row=0, column=1, padx=(6, 0))

        ttk.Label(srv_frame, text="Remote Folder:").grid(row=3, column=0, sticky=tk.W, padx=(0, 6), pady=4)
        self.entry_remote_dir = ttk.Entry(srv_frame, textvariable=self.var_remote_dir)
        self.entry_remote_dir.grid(row=3, column=1, sticky=tk.EW, pady=4)

        ttk.Label(srv_frame, text="Public Base URL:").grid(row=3, column=2, sticky=tk.W, padx=(12, 6), pady=4)
        self.entry_base_url = ttk.Entry(srv_frame, textvariable=self.var_base_url)
        self.entry_base_url.grid(row=3, column=3, sticky=tk.EW, pady=4)

        srv_btns = ttk.Frame(srv_frame)
        srv_btns.grid(row=4, column=0, columnspan=4, sticky=tk.E, pady=(6, 0))
        self.btn_test = ttk.Button(srv_btns, text="Test Connection", command=self._on_test_connection)
        self.btn_test.pack(side=tk.LEFT, padx=(0, 8))
        ttk.Button(srv_btns, text="Save Settings", command=self._on_save_settings).pack(side=tk.LEFT)

        # 2. PDF & Upload
        pdf_frame = ttk.LabelFrame(container, text="PDF & Upload", padding=10)
        pdf_frame.pack(fill=tk.X, pady=(0, 10))
        pdf_frame.columnconfigure(1, weight=1)

        ttk.Button(pdf_frame, text="Select PDF…", command=self._on_select_pdf).grid(
            row=0, column=0, sticky=tk.W, padx=(0, 8), pady=4
        )
        ttk.Label(pdf_frame, textvariable=self.var_pdf_info).grid(
            row=0, column=1, sticky=tk.W, pady=4
        )

        ttk.Label(pdf_frame, text="Remote Filename:").grid(row=1, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Entry(pdf_frame, textvariable=self.var_remote_filename).grid(
            row=1, column=1, sticky=tk.EW, pady=4
        )

        ttk.Label(pdf_frame, text="Target URL:").grid(row=2, column=0, sticky=tk.W, padx=(0, 8), pady=4)
        ttk.Label(pdf_frame, textvariable=self.var_target_url, foreground="#1d4ed8").grid(
            row=2, column=1, sticky=tk.W, pady=4
        )

        self.btn_upload = ttk.Button(
            pdf_frame,
            text="Upload & Generate QR",
            command=self._on_upload_and_generate,
        )
        self.btn_upload.grid(row=3, column=0, columnspan=2, sticky=tk.E, pady=(6, 0))

        # 3. QR Preview & Export
        qr_frame = ttk.LabelFrame(container, text="QR Preview & Export", padding=10)
        qr_frame.pack(fill=tk.BOTH, expand=True)
        qr_frame.columnconfigure(1, weight=1)

        self.preview_label = ttk.Label(
            qr_frame,
            text="QR preview will appear here",
            anchor=tk.CENTER,
            relief=tk.GROOVE,
            width=32,
        )
        self.preview_label.grid(row=0, column=0, rowspan=4, sticky=tk.NS, padx=(0, 14), pady=4)

        ttk.Label(qr_frame, text="Final PDF URL:").grid(row=0, column=1, sticky=tk.W, pady=(4, 2))
        url_row = ttk.Frame(qr_frame)
        url_row.grid(row=1, column=1, sticky=tk.EW, pady=(0, 8))
        url_row.columnconfigure(0, weight=1)
        ttk.Entry(url_row, textvariable=self.var_final_url, state="readonly").grid(
            row=0, column=0, sticky=tk.EW, padx=(0, 6)
        )
        self.btn_copy = ttk.Button(url_row, text="Copy URL", command=self._on_copy_url, state=tk.DISABLED)
        self.btn_copy.grid(row=0, column=1, padx=(0, 6))
        self.btn_open = ttk.Button(
            url_row, text="Open in Browser", command=self._on_open_url, state=tk.DISABLED
        )
        self.btn_open.grid(row=0, column=2)

        self.status_label = ttk.Label(
            qr_frame,
            textvariable=self.var_status,
            wraplength=390,
            justify=tk.LEFT,
            foreground="#1f2937",
        )
        self.status_label.grid(row=2, column=1, sticky=tk.NW, pady=4)

        export_row = ttk.Frame(qr_frame)
        export_row.grid(row=3, column=1, sticky=tk.SW, pady=(10, 4))
        self.btn_save_png = ttk.Button(
            export_row,
            text="Save PNG (Print 1200×1200)",
            command=self._on_save_png,
            state=tk.DISABLED,
        )
        self.btn_save_png.pack(side=tk.LEFT, padx=(0, 8))
        self.btn_save_svg = ttk.Button(
            export_row,
            text="Save SVG (Vector)",
            command=self._on_save_svg,
            state=tk.DISABLED,
        )
        self.btn_save_svg.pack(side=tk.LEFT)

    def _default_port_for(self, proto: str) -> str:
        if proto == "WordPress":
            return "443"
        if proto == "SFTP":
            return "22"
        return "21"

    def _apply_protocol_ui_state(self) -> None:
        is_wp = self.var_protocol.get().strip() == "WordPress"
        state = tk.DISABLED if is_wp else tk.NORMAL
        self.entry_port.configure(state=state)
        self.entry_remote_dir.configure(state=state)
        self.entry_base_url.configure(state=state)

    def _on_protocol_change(self, _event: object = None) -> None:
        new_proto = self.var_protocol.get()
        prev_default = self._default_port_for(self._last_protocol)
        new_default = self._default_port_for(new_proto)
        if self.var_port.get().strip() == prev_default or not self.var_port.get().strip():
            self.var_port.set(new_default)
        self._last_protocol = new_proto
        self._apply_protocol_ui_state()
        self._update_target_url()

    def _toggle_password(self) -> None:
        self.entry_password.configure(show="" if self.var_show_password.get() else "•")

    def _read_config_from_ui(self) -> ServerConfig:
        try:
            port = int(self.var_port.get().strip())
        except ValueError as exc:
            raise ValueError("Port must be a valid integer.") from exc

        proto = self.var_protocol.get().strip()
        if proto not in ("WordPress", "FTP", "FTPS", "SFTP"):
            raise ValueError("Protocol must be WordPress, FTP, FTPS, or SFTP.")

        return ServerConfig(
            protocol=proto,  # type: ignore[arg-type]
            host=self.var_host.get().strip(),
            port=port,
            username=self.var_username.get().strip(),
            password=self.var_password.get(),
            remote_dir=self.var_remote_dir.get().strip() or "/",
            base_url=self.var_base_url.get().strip(),
        )

    def _update_target_url(self) -> None:
        if self.var_protocol.get().strip() == "WordPress":
            self.var_target_url.set("Automatic (WordPress Media Library)")
            return
        fname = self.var_remote_filename.get().strip()
        base = self.var_base_url.get().strip()
        if fname:
            self.var_target_url.set(build_public_url(base, fname))
        else:
            self.var_target_url.set(base.rstrip("/") + "/<filename.pdf>" if base else "")

    def _set_busy(self, busy: bool) -> None:
        state = tk.DISABLED if busy else tk.NORMAL
        self.btn_test.configure(state=state)
        self.btn_upload.configure(state=state)

    def _set_status(self, message: str, color: str = "#1f2937") -> None:
        self.var_status.set(message)
        self.status_label.configure(foreground=color)

    def _on_save_settings(self) -> None:
        try:
            cfg = self._read_config_from_ui()
            path = save_config(cfg)
            self._set_status(f"Settings saved to {path}", "#047857")
        except Exception as exc:
            messagebox.showerror("Invalid Settings", str(exc))

    def _on_test_connection(self) -> None:
        try:
            cfg = self._read_config_from_ui()
        except Exception as exc:
            messagebox.showerror("Invalid Settings", str(exc))
            return

        self._set_busy(True)
        self._set_status("Testing connection...", "#1d4ed8")

        def worker() -> None:
            try:
                msg = test_connection(cfg)
                self.after(0, lambda: self._on_test_done(True, msg))
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_test_done(False, err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_test_done(self, ok: bool, message: str) -> None:
        self._set_busy(False)
        if ok:
            self._set_status(message, "#047857")
            messagebox.showinfo("Connection Test", message)
        else:
            self._set_status(f"Connection failed: {message}", "#b91c1c")
            messagebox.showerror("Connection Failed", message)

    def _on_select_pdf(self) -> None:
        path = filedialog.askopenfilename(
            title="Select PDF File",
            filetypes=[("PDF files", "*.pdf"), ("All files", "*.*")],
        )
        if not path:
            return
        file_path = Path(path)
        size_kb = file_path.stat().st_size / 1024.0
        self.selected_pdf_path = str(file_path)
        self.var_pdf_info.set(f"{file_path.name} ({size_kb:,.1f} KB)")
        self.var_remote_filename.set(sanitize_filename(file_path.name))
        self._set_status("PDF selected. Ready to upload.", "#1f2937")

    def _on_upload_and_generate(self) -> None:
        if not self.selected_pdf_path:
            messagebox.showwarning("No PDF Selected", "Please select a PDF file first.")
            return
        try:
            cfg = self._read_config_from_ui()
        except Exception as exc:
            messagebox.showerror("Invalid Settings", str(exc))
            return

        remote_name = sanitize_filename(
            self.var_remote_filename.get().strip() or os.path.basename(self.selected_pdf_path)
        )
        self.var_remote_filename.set(remote_name)

        self._set_busy(True)
        self._set_status("Uploading PDF and generating QR code...", "#1d4ed8")

        def worker() -> None:
            try:
                save_config(cfg)
                url = upload_pdf(cfg, self.selected_pdf_path, remote_name)
                png_bytes = generate_qr_png(url, size_px=1200)
                svg_bytes = generate_qr_svg(url)
                ok_http, http_msg = verify_public_url(url)
                self.after(
                    0,
                    lambda: self._on_upload_done(url, png_bytes, svg_bytes, ok_http, http_msg),
                )
            except Exception as exc:
                err = str(exc)
                self.after(0, lambda: self._on_upload_failed(err))

        threading.Thread(target=worker, daemon=True).start()

    def _on_upload_done(
        self,
        url: str,
        png_bytes: bytes,
        svg_bytes: bytes,
        ok_http: bool,
        http_msg: str,
    ) -> None:
        self._set_busy(False)
        self.qr_png_bytes = png_bytes
        self.qr_svg_bytes = svg_bytes
        self.var_final_url.set(url)

        img = Image.open(io.BytesIO(png_bytes)).resize((260, 260), Image.Resampling.NEAREST)
        self._preview_photo = ImageTk.PhotoImage(img)
        self.preview_label.configure(image=self._preview_photo, text="")

        self.btn_copy.configure(state=tk.NORMAL)
        self.btn_open.configure(state=tk.NORMAL)
        self.btn_save_png.configure(state=tk.NORMAL)
        self.btn_save_svg.configure(state=tk.NORMAL)

        if ok_http:
            self._set_status(f"Upload complete! {http_msg}", "#047857")
        else:
            self._set_status(f"Uploaded, but {http_msg}", "#b45309")

    def _on_upload_failed(self, err: str) -> None:
        self._set_busy(False)
        self._set_status(f"Upload failed: {err}", "#b91c1c")
        messagebox.showerror("Upload Failed", err)

    def _on_copy_url(self) -> None:
        url = self.var_final_url.get().strip()
        if not url:
            return
        self.clipboard_clear()
        self.clipboard_append(url)
        self._set_status("Public URL copied to clipboard.", "#047857")

    def _on_open_url(self) -> None:
        url = self.var_final_url.get().strip()
        if url:
            webbrowser.open(url)

    def _default_qr_stem(self) -> str:
        name = self.var_remote_filename.get().strip() or "qr-code"
        return Path(name).stem

    def _on_save_png(self) -> None:
        if not self.qr_png_bytes:
            return
        path = filedialog.asksaveasfilename(
            title="Save QR Code as PNG",
            defaultextension=".png",
            initialfile=f"{self._default_qr_stem()}-qr.png",
            filetypes=[("PNG image", "*.png")],
        )
        if not path:
            return
        Path(path).write_bytes(self.qr_png_bytes)
        self._set_status(f"Saved PNG QR code to {path}", "#047857")

    def _on_save_svg(self) -> None:
        if not self.qr_svg_bytes:
            return
        path = filedialog.asksaveasfilename(
            title="Save QR Code as SVG",
            defaultextension=".svg",
            initialfile=f"{self._default_qr_stem()}-qr.svg",
            filetypes=[("SVG vector image", "*.svg")],
        )
        if not path:
            return
        Path(path).write_bytes(self.qr_svg_bytes)
        self._set_status(f"Saved SVG QR code to {path}", "#047857")


def main() -> None:
    app = PdfQrUploaderApp()
    app.mainloop()


if __name__ == "__main__":
    main()

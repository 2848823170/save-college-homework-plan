#!/usr/bin/env python3

import ctypes
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
import urllib.request
import zipfile
from collections import Counter, deque
from pathlib import Path
from tkinter import ttk, filedialog, messagebox, simpledialog

from PIL import Image, ImageDraw, ImageFont, ImageTk
import pytesseract

APP_DATA_DIRNAME = "LabReportOCR"
APP_CONFIG_DIRNAME = "LabReportImageHelper"
STARTUP_PASSWORD = ""


def _enable_dpi_awareness():
    """Without this, Windows treats the process as DPI-unaware and scales
    the whole window via a software bitmap stretch on every repaint — that
    stretch is what made minimize/restore/maximize (and dragging in
    general) look like it was rendering one blurry frame at a time. Must
    run before the first Tk window is created."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor v2
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def _resource_path(name):
    """Resolve a bundled resource in source and frozen builds."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    else:
        base = Path(os.path.dirname(os.path.abspath(__file__)))
    return base / name


def _bundled_tesseract_source():
    """Folder that ships inside the frozen exe / dev checkout, containing
    tesseract.exe + its DLLs + tessdata. Returns None if not present
    (e.g. running the .py directly without the vendor folder)."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", os.path.dirname(sys.executable)))
    else:
        base = Path(os.path.dirname(os.path.abspath(__file__))) / "vendor"
    candidate = base / "tesseract"
    return candidate if (candidate / "tesseract.exe").exists() else None


def _ascii_safe_tesseract_dir():
    """Tesseract's bundled build throws 'filesystem error: Cannot convert
    character sequence' when its own exe/tessdata path contains non-ASCII
    (e.g. Chinese) characters. So instead of running it from wherever this
    app happens to be unpacked, copy it once to a fixed ASCII-only location
    under ProgramData / Temp and run it from there."""
    source = _bundled_tesseract_source()
    if not source:
        return None

    # Per-user storage works without elevation and survives one-file EXE
    # extraction cleanup. Fall back to the temp directory only if needed.
    local_app_data = os.environ.get("LOCALAPPDATA")
    roots = [local_app_data] if local_app_data else []
    roots.append(tempfile.gettempdir())
    for root in roots:
        if not root:
            continue
        target = Path(root) / APP_DATA_DIRNAME / "tesseract"
        marker = target / ".ready"
        try:
            if marker.exists():
                return target
            if target.exists():
                shutil.rmtree(target, ignore_errors=True)
            shutil.copytree(source, target)
            marker.write_text("ok", encoding="utf-8")
            return target
        except OSError:
            continue
    return None


def resolve_tesseract_cmd():
    ascii_dir = _ascii_safe_tesseract_dir()
    if ascii_dir:
        os.environ["TESSDATA_PREFIX"] = str(ascii_dir / "tessdata")
        return str(ascii_dir / "tesseract.exe")
    return r"C:\Program Files\Tesseract-OCR\tesseract.exe"


# Resolve the bundled engine lazily in a worker thread.  Copying the bundled
# OCR runtime can take noticeable time on first launch and must not block Tk.
TESSERACT_CMD = None

DEFAULT_OLD = "ABC"

FONT_CANDIDATES = [
    r"C:\Windows\Fonts\consola.ttf",
    r"C:\Windows\Fonts\lucon.ttf",
    r"C:\Windows\Fonts\cour.ttf",
]

# 3x is a good speed/accuracy balance; users can still raise it in the UI.
OCR_UPSCALE = 3
# Keep OCR bounded on very large screenshots/photos.  Rendering a 4K image at
# 3x creates a 12K bitmap and dominates both CPU time and memory.
OCR_MAX_DIMENSION = 1800

NEW_TEXT_LETTER_SPACING = 0.2

WATERMARK_FONT_CANDIDATES = [
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\simkai.ttf",
    r"C:\Windows\Fonts\STZHONGS.TTF",
]

TESSERACT_WIKI_URL = "https://github.com/UB-Mannheim/tesseract/wiki"
TESSERACT_COMMON_PATHS = [
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
]

if TESSERACT_CMD:
    pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD


class Cancelled(Exception):
    pass


def find_font():
    for path in FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def find_watermark_font():
    for path in WATERMARK_FONT_CANDIDATES:
        if os.path.exists(path):
            return path
    return None


def is_tesseract_available():
    try:
        pytesseract.get_tesseract_version()
        return True
    except Exception:
        pass

    for c in TESSERACT_COMMON_PATHS:
        if os.path.exists(c):
            pytesseract.pytesseract.tesseract_cmd = c
            try:
                pytesseract.get_tesseract_version()
                return True
            except Exception:
                continue

    which = shutil.which("tesseract")
    if which:
        pytesseract.pytesseract.tesseract_cmd = which
        try:
            pytesseract.get_tesseract_version()
            return True
        except Exception:
            pass

    return False


def find_latest_tesseract_installer_url():
    req = urllib.request.Request(TESSERACT_WIKI_URL, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        html = resp.read().decode("utf-8", errors="ignore")
    m = re.search(
        r'href="(https://github\.com/tesseract-ocr/tesseract/releases/download/[^"]*w64-setup[^"]*\.exe)"',
        html,
    )
    if m:
        return m.group(1)
    return None


def download_file(url, dest_path, progress_cb=None, should_cancel=None):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp:
        total = int(resp.headers.get("Content-Length", 0) or 0)
        downloaded = 0
        chunk_size = 256 * 1024
        with open(dest_path, "wb") as f:
            while True:
                if should_cancel and should_cancel():
                    raise Cancelled("下载已取消")
                chunk = resp.read(chunk_size)
                if not chunk:
                    break
                f.write(chunk)
                downloaded += len(chunk)
                if progress_cb:
                    progress_cb(downloaded, total)
    return dest_path


def colors_close(c1, c2, tol=30):
    return all(abs(a - b) <= tol for a, b in zip(c1, c2))


def safe_backup(path):
    ts = time.strftime("%Y%m%d_%H%M%S")
    backup_path = f"{path}.{ts}.bak"
    try:
        shutil.copy2(path, backup_path)
        return backup_path
    except PermissionError as e:
        raise PermissionError(
            f"无法创建备份文件 {backup_path}（{e}）。"
            f"请确认 {path} 所在目录没有被其他程序（Word/杀毒软件/网盘同步等）占用后重试。"
        )


def best_font_size(font_path, target_char_width, sample_text="ABC"):
    best_size, best_diff = 11, float("inf")
    for size in range(8, 28):
        font = ImageFont.truetype(font_path, size)
        bbox = font.getbbox(sample_text)
        w = bbox[2] - bbox[0]
        charw = w / len(sample_text)
        diff = abs(charw - target_char_width)
        if diff < best_diff:
            best_diff = diff
            best_size = size
    return best_size


def draw_spaced_text(draw, x, y, text, font, fill, step):
    cur_x = x
    for ch in text:
        draw.text((cur_x, y), ch, font=font, fill=fill)
        cur_x += step


def find_matches(im, old_str, ocr_upscale=None):
    scale = max(ocr_upscale if ocr_upscale is not None else OCR_UPSCALE, 1)
    base_scale = min(1.0, OCR_MAX_DIMENSION / max(im.width, im.height))
    total_scale = scale * base_scale
    ocr_im = im
    if total_scale != 1:
        # BILINEAR is materially faster for OCR preparation while retaining
        # enough edge detail for the text detector at the default 3x scale.
        ocr_im = im.resize(
            (max(1, round(im.width * total_scale)), max(1, round(im.height * total_scale))),
            Image.Resampling.BILINEAR,
        )

    data = pytesseract.image_to_data(
        ocr_im, output_type=pytesseract.Output.DICT,
        config="--psm 6",
    )

    matches = []
    for i, text in enumerate(data["text"]):
        if old_str and old_str in text:
            idx = text.index(old_str)
            word_left = data["left"][i] / total_scale
            word_top = data["top"][i] / total_scale
            word_width = data["width"][i] / total_scale
            word_height = data["height"][i] / total_scale
            word_len = len(text)
            char_w = word_width / max(word_len, 1)
            start_x = word_left + idx * char_w
            end_x = word_left + (idx + len(old_str)) * char_w

            matches.append({
                "x0": start_x, "x1": end_x,
                "word_top": word_top, "word_bottom": word_top + word_height,
                "word_left": word_left, "word_right": word_left + word_width,
                "char_w": char_w,
            })
    return matches


def pick_fg_color(region, bg):
    colors = Counter(region.getdata())
    for c, _ in colors.most_common(20):
        if colors_close(c, bg):
            continue
        if max(c) - min(c) < 40:
            return c
    for c, _ in colors.most_common(20):
        if not colors_close(c, bg):
            return c
    return (230, 230, 230)


def apply_replacements(im, matches, old_str, new_str, font_path):
    if not matches:
        return 0, None

    img_w, _ = im.size
    draw = ImageDraw.Draw(im)

    for m in matches:
        x0, x1 = m["x0"], m["x1"]
        char_w = m["char_w"]
        wtop, wbottom = int(round(m["word_top"])), int(round(m["word_bottom"]))
        wleft, wright = int(round(m["word_left"])), int(round(m["word_right"]))
        wheight = wbottom - wtop

        pad_top = max(2, round(0.25 * wheight))
        pad_bottom = max(3, round(0.45 * wheight))
        ltop, lbottom = wtop - pad_top, wbottom + pad_bottom

        new_char_w = char_w * (1 + NEW_TEXT_LETTER_SPACING)
        new_text_width = len(new_str) * new_char_w
        extra = new_text_width - (x1 - x0)

        tail_crop = im.crop((int(round(x1)), ltop, img_w, lbottom))

        word_crop = im.crop((wleft, wtop, wright + 1, wbottom + 1))
        colors = Counter(word_crop.getdata())
        bg = colors.most_common(1)[0][0] if colors else (0, 0, 0)
        fg = pick_fg_color(word_crop, bg)

        draw.rectangle((x0, ltop, img_w, lbottom), fill=bg)
        im.paste(tail_crop, (int(round(x1 + extra)), ltop))
        draw = ImageDraw.Draw(im)

        size = best_font_size(font_path, char_w)
        font = ImageFont.truetype(font_path, size)
        draw_spaced_text(draw, x0, wtop - 1, new_str, font, fg, new_char_w)

    return len(matches), im


def add_watermark(im, text, font_path=None):
    if not text:
        return im

    im = im.convert("RGBA")
    w, h = im.size
    overlay = Image.new("RGBA", im.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    font_size = max(20, int(min(w, h) * 0.045))
    fp = font_path or find_watermark_font()
    try:
        font = ImageFont.truetype(fp, font_size) if fp else ImageFont.load_default()
    except Exception:
        font = ImageFont.load_default()

    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

    margin = 12
    cx, cy = w // 2, h // 2
    max_dx = max(0, (w - tw) // 2 - margin)
    max_dy = max(0, (h - th) // 2 - margin)
    dx = random.randint(-max_dx, max_dx)
    dy = random.randint(-max_dy, max_dy)

    x = cx - tw // 2 + dx
    y = cy - th // 2 + dy

    draw.text((x, y), text, font=font, fill=(220, 30, 30, 235))

    combined = Image.alpha_composite(im, overlay)
    return combined.convert("RGB")


def finalize_image(im, old_str, new_str, font_path, watermark_text=None, watermark_font_path=None,
                    ocr_upscale=None, matches=None):
    if matches is None:
        matches = find_matches(im, old_str, ocr_upscale=ocr_upscale)
    count, _ = apply_replacements(im, matches, old_str, new_str, font_path)
    if watermark_text:
        im = add_watermark(im, watermark_text, watermark_font_path)
    changed = count > 0 or bool(watermark_text)
    return count, changed, im


DOCX_IMAGE_EXTS = {"png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff"}


def _natural_sort_key(path):
    m = re.search(r"(\d+)", path.stem)
    num = int(m.group(1)) if m else -1
    return (num, path.name)


def extract_docx_images(docx_path, tmp_root):
    with zipfile.ZipFile(docx_path, "r") as z:
        z.extractall(tmp_root)
    media_dir = Path(tmp_root) / "word" / "media"
    if not media_dir.exists():
        return []
    images = [p for p in media_dir.iterdir()
              if p.is_file() and p.suffix.lstrip(".").lower() in DOCX_IMAGE_EXTS]
    images.sort(key=_natural_sort_key)
    return images


def repack_docx(tmp_root, output_path):
    tmp_zip = str(output_path) + ".tmp"
    with zipfile.ZipFile(tmp_zip, "w", zipfile.ZIP_DEFLATED) as zf:
        for file in Path(tmp_root).rglob("*"):
            if file.is_file():
                zf.write(file, file.relative_to(tmp_root))
    try:
        os.replace(tmp_zip, str(output_path))
    except PermissionError:
        if os.path.exists(tmp_zip):
            os.remove(tmp_zip)
        raise PermissionError(
            f"无法写入 {output_path}，文件可能正被 Word/WPS 等程序打开，"
            f"请先关闭该文档再重新运行脚本。"
        )


def process_docx(docx_path, old_str, new_str, font_path, output_path=None,
                  watermark_text=None, watermark_font_path=None, log=print, ocr_upscale=None, progress_cb=None,
                  should_cancel=None):
    docx_path = Path(docx_path)
    output_path = Path(output_path) if output_path else docx_path

    with tempfile.TemporaryDirectory() as tmp:
        images = extract_docx_images(docx_path, tmp)
        if not images:
            log("文档里没有找到任何嵌入图片，未做任何修改。")
            return {}, 0, False

        total_images = len(images)
        preview = {}
        matches_cache = {}

        for i, img_path in enumerate(images):
            if should_cancel and should_cancel():
                raise Cancelled("已取消")
            try:
                im = Image.open(img_path).convert("RGB")
            except Exception as e:
                log(f"  [跳过] {img_path.name} 无法打开：{e}")
                continue
            matches = find_matches(im, old_str, ocr_upscale=ocr_upscale) if old_str else []
            matches_cache[img_path] = matches
            if matches:
                preview[img_path.name] = len(matches)
                log(f"[识别 {i + 1}/{total_images}] {img_path.name} -> 命中 {len(matches)} 处")
            if progress_cb:
                progress_cb(i + 1, total_images, "识别中")

        if not preview and not watermark_text:
            log(f"没有图片包含 “{old_str}”，且未开启水印，未做任何修改。")
            return preview, sum(preview.values()), False

        targets = images if watermark_text else [p for p in images if p.name in preview]

        for i, img_path in enumerate(targets):
            if should_cancel and should_cancel():
                raise Cancelled("已取消")
            try:
                im = Image.open(img_path).convert("RGB")
            except Exception as e:
                log(f"  [跳过] {img_path.name} 无法打开：{e}")
                continue
            count, changed, new_im = finalize_image(im, old_str, new_str, font_path, watermark_text,
                                                      watermark_font_path, ocr_upscale=ocr_upscale,
                                                      matches=matches_cache.get(img_path))
            if progress_cb:
                progress_cb(i + 1, len(targets), "处理中")
            if changed and new_im is not None:
                new_im.save(img_path)
                log(f"[完成 {i + 1}/{len(targets)}] {img_path.name} -> 替换 {count} 处")

        if output_path.resolve() == docx_path.resolve():
            safe_backup(docx_path)

        repack_docx(tmp, output_path)
        return preview, sum(preview.values()), True


PREVIEW_MAX_SIZE = (420, 320)

EMPTY_PREVIEW_TEXT = "（还没有预览，点上面的「预览」按钮）"

HINT_COLOR = "#5B6672"

OCR_ZOOM = 4
OCR_ZOOM_CTX_LEFT = 50
OCR_ZOOM_CTX_RIGHT = 150


def build_ocr_zoom_preview(im, matches):
    im = im.convert("RGB")
    if not matches:
        return im.copy()

    img_w, img_h = im.size
    crops = []
    for i, m in enumerate(matches):
        x0, x1 = m["x0"], m["x1"]
        top, bottom = m["word_top"], m["word_bottom"]
        h = bottom - top
        pad_v = max(6, int(h * 0.6))

        box = (
            max(0, int(x0 - OCR_ZOOM_CTX_LEFT)),
            max(0, int(top - pad_v)),
            min(img_w, int(x1 + OCR_ZOOM_CTX_RIGHT)),
            min(img_h, int(bottom + pad_v)),
        )
        crop = im.crop(box)
        crop = crop.resize((max(crop.width * OCR_ZOOM, 1), max(crop.height * OCR_ZOOM, 1)), Image.LANCZOS)

        draw = ImageDraw.Draw(crop)
        rel_x0 = (x0 - box[0]) * OCR_ZOOM - 6
        rel_x1 = (x1 - box[0]) * OCR_ZOOM + 6
        rel_top = (top - box[1]) * OCR_ZOOM - 6
        rel_bottom = (bottom - box[1]) * OCR_ZOOM + 6
        draw.rectangle((rel_x0, rel_top, rel_x1, rel_bottom), outline=(255, 210, 0), width=3)
        draw.text((4, 2), f"#{i + 1}", fill=(255, 210, 0))
        crops.append(crop)

    gap = 10
    max_w = max(c.width for c in crops)
    total_h = sum(c.height for c in crops) + gap * (len(crops) - 1)
    canvas = Image.new("RGB", (max_w, total_h), (32, 32, 32))
    y = 0
    for c in crops:
        canvas.paste(c, (0, y))
        y += c.height + gap
    return canvas


def to_preview_photo(im, max_size=PREVIEW_MAX_SIZE):
    im2 = im.convert("RGB").copy()
    im2.thumbnail(max_size, Image.LANCZOS)
    return ImageTk.PhotoImage(im2)


class App:
    def __init__(self, root):
        self.root = root
        root.title("拯救大专课堂作业计划 · Word 作业截图批量改名与水印神器")
        root.geometry("900x900")
        root.minsize(700, 860)
        root.protocol("WM_DELETE_WINDOW", self._on_close)

        # sv_ttk (Sun Valley) redraws every widget from PNG assets on each
        # WM_SIZE/WM_MOVE tick, which made window drag/maximize/minimize
        # visibly stutter. The native theme is a thin wrapper over the OS's
        # own visual-styles renderer, so it stays smooth during those.
        style = ttk.Style(root)
        for theme in ("vista", "xpnative", "winnative"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break

        # Use the supplied RK mark as both the window icon and compact title
        # branding.  Keep a reference so Tk does not garbage-collect it.
        self._logo_photo = None
        logo_path = _resource_path("app_logo.jpg")
        try:
            if logo_path.exists():
                logo_im = Image.open(logo_path).convert("RGB")
                icon_im = logo_im.copy()
                icon_im.thumbnail((64, 64), Image.Resampling.LANCZOS)
                self._logo_photo = ImageTk.PhotoImage(icon_im)
                root.iconphoto(True, self._logo_photo)
        except Exception:
            self._logo_photo = None

        self.font_path = find_font()
        self.watermark_font_path = find_watermark_font()
        self.tesseract_ready = False

        self.docx_path_var = tk.StringVar()
        self.output_path_var = tk.StringVar()
        self.old_str_var = tk.StringVar(value=DEFAULT_OLD)
        self.new_str_var = tk.StringVar()
        self.watermark_text_var = tk.StringVar()
        self.replace_enabled = tk.BooleanVar(value=self.tesseract_ready)
        self.watermark_enabled = tk.BooleanVar(value=not self.tesseract_ready)
        self.ocr_upscale_var = tk.IntVar(value=OCR_UPSCALE)

        self._ocr_photo = None
        self._out_photo = None
        self._ocr_full_im = None
        self._out_full_im = None
        self._resize_after_ids = {"ocr": None, "out": None}
        self._busy = False
        self._cancel_requested = False
        self._log_queue = deque()
        self._log_flush_scheduled = False
        self._last_progress_ui = (0, 0, "")
        self._last_progress_at = 0.0
        self._progress_pending = None
        self._progress_drain_scheduled = False

        self._preview_tmpdir = None
        self._preview_images = []
        self._preview_index = 0
        self._preview_docx_path = None
        self._ocr_cache = {}

        self._build_widgets()
        self._load_settings()
        self._on_toggle_replace()
        self._on_toggle_watermark()
        self._update_tesseract_ui()
        threading.Thread(target=self._init_tesseract_worker, daemon=True).start()

        if not self.font_path:
            self.log("警告：没在系统里找到 Consolas / Lucida Console / Courier New 字体，"
                      "终端替换功能画出来的新文字可能显示不正常，建议安装其中一种或修改 FONT_CANDIDATES。")
        if not self.watermark_font_path:
            self.log("提示：没找到微软雅黑/黑体/宋体等中文字体，水印文字如果含中文可能显示不出来。")
        # OCR is initialized asynchronously; avoid showing a transient
        # failure message during startup.

    def _config_path(self):
        # Keep mutable settings out of the EXE directory: it may be read-only
        # and onefile extraction is temporary.
        base_dir = os.environ.get("LOCALAPPDATA") or tempfile.gettempdir()
        config_dir = Path(base_dir) / APP_CONFIG_DIRNAME
        try:
            config_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            config_dir = Path(tempfile.gettempdir()) / APP_CONFIG_DIRNAME
            config_dir.mkdir(parents=True, exist_ok=True)
        return str(config_dir / "settings.json")

    def _init_tesseract_worker(self):
        """Resolve/copy the bundled OCR runtime without blocking the UI."""
        global TESSERACT_CMD
        try:
            TESSERACT_CMD = resolve_tesseract_cmd()
            if TESSERACT_CMD:
                pytesseract.pytesseract.tesseract_cmd = TESSERACT_CMD
            ready = is_tesseract_available()
        except Exception:
            ready = False
        self.tesseract_ready = ready
        self.root.after(0, self._update_tesseract_ui)

    def _load_settings(self):
        path = self._config_path()
        if not os.path.exists(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        self.docx_path_var.set(data.get("docx_path", ""))
        self.output_path_var.set(data.get("output_path", ""))
        self.old_str_var.set(data.get("old_str", DEFAULT_OLD))
        self.new_str_var.set(data.get("new_str", ""))
        self.watermark_text_var.set(data.get("watermark_text", ""))
        self.replace_enabled.set(bool(data.get("replace_enabled", self.tesseract_ready)))
        self.watermark_enabled.set(bool(data.get("watermark_enabled", False)))
        try:
            self.ocr_upscale_var.set(int(data.get("ocr_upscale", OCR_UPSCALE)))
        except (ValueError, TypeError):
            self.ocr_upscale_var.set(OCR_UPSCALE)

    def _save_settings(self):
        data = {
            "docx_path": self.docx_path_var.get(),
            "output_path": self.output_path_var.get(),
            "old_str": self.old_str_var.get(),
            "new_str": self.new_str_var.get(),
            "watermark_text": self.watermark_text_var.get(),
            "replace_enabled": self.replace_enabled.get(),
            "watermark_enabled": self.watermark_enabled.get(),
        }
        try:
            data["ocr_upscale"] = int(self.ocr_upscale_var.get())
        except (tk.TclError, ValueError):
            data["ocr_upscale"] = OCR_UPSCALE
        try:
            with open(self._config_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except Exception as e:
            self.log(f"保存设置失败：{e}")

    def _on_close(self):
        if self._busy:
            if not messagebox.askyesno("确认关闭", "有任务正在进行中，确定要取消并关闭吗？"):
                return
            self._cancel_requested = True
            self.root.after(200, self._close_when_idle)
            return
        self._save_settings()
        if self._preview_tmpdir:
            self._preview_tmpdir.cleanup()
        self.root.destroy()

    def _close_when_idle(self):
        if self._busy:
            self.root.after(200, self._close_when_idle)
            return
        self._save_settings()
        if self._preview_tmpdir:
            self._preview_tmpdir.cleanup()
        self.root.destroy()

    def _build_widgets(self):
        pad = {"padx": 6, "pady": 4}
        section_pad = {"padx": 6, "pady": (10, 4)}

        self.root.grid_columnconfigure(0, weight=1)
        self.root.grid_rowconfigure(7, weight=3)
        self.root.grid_rowconfigure(8, weight=1)

        self.tess_frame = ttk.LabelFrame(self.root, text="Tesseract OCR 状态")
        self.tess_frame.grid(row=0, column=0, sticky="ew", padx=6, pady=(6, 4))
        tess_row = ttk.Frame(self.tess_frame)
        tess_row.pack(fill="x", **pad)
        self.tess_status_label = ttk.Label(tess_row, text="检测中...")
        self.tess_status_label.pack(side="left")
        self.tess_install_btn = ttk.Button(tess_row, text="一键下载安装", command=self._on_install_tesseract)
        self.tess_install_btn.pack(side="left", padx=12)
        # OCR is bundled with the standalone build, so this implementation
        # detail does not need a prominent panel in the main workflow.
        # Keep the widgets available for diagnostics/fallback installation,
        # but remove the whole status row from the normal UI.
        self.tess_frame.grid_remove()

        replace_frame = ttk.LabelFrame(self.root, text="终端替换")
        replace_frame.grid(row=1, column=0, sticky="ew", **section_pad)

        row1 = ttk.Frame(replace_frame)
        row1.pack(fill="x", **pad)
        self.replace_chk = ttk.Checkbutton(
            row1, text="启用", variable=self.replace_enabled, command=self._on_toggle_replace,
        )
        self.replace_chk.pack(side="left")
        ttk.Label(row1, text="原字符串：").pack(side="left", padx=(12, 2))
        self.old_str_entry = ttk.Entry(row1, textvariable=self.old_str_var, width=16)
        self.old_str_entry.pack(side="left")
        self.old_str_entry.bind("<Return>", lambda e: self._on_preview())
        ttk.Label(row1, text="新字符串：").pack(side="left", padx=(12, 2))
        self.new_str_entry = ttk.Entry(row1, textvariable=self.new_str_var, width=16)
        self.new_str_entry.pack(side="left")
        self.new_str_entry.bind("<Return>", lambda e: self._on_preview())
        self.replace_hint_label = ttk.Label(
            replace_frame,
            text="例如把 root@admin 替换为 root@abc；建议只输入 admin 或 abc，不要带前缀。",
            foreground=HINT_COLOR,
            wraplength=760,
            justify="left",
        )
        self.replace_hint_label.pack(fill="x", padx=6, pady=(0, 4))
        replace_frame.bind(
            "<Configure>",
            lambda e: (
                self.replace_hint_label.configure(wraplength=max(240, e.width - 12)),
                self.ocr_hint_label.configure(wraplength=max(240, e.width - 12)),
            ),
        )

        row1b = ttk.Frame(replace_frame)
        row1b.pack(fill="x", **pad)
        ttk.Label(row1b, text="OCR 放大倍数：").pack(side="left", padx=(0, 2))
        self.ocr_upscale_spin = ttk.Spinbox(
            row1b, from_=1, to=15, increment=1, textvariable=self.ocr_upscale_var, width=5,
        )
        self.ocr_upscale_spin.pack(side="left")
        self.ocr_hint_label = ttk.Label(
            replace_frame,
            text="识别不到时可调大；改完点「预览」立即看效果，不用重启程序。",
            foreground=HINT_COLOR,
            wraplength=760,
            justify="left",
        )
        self.ocr_hint_label.pack(fill="x", padx=6, pady=(0, 4))

        watermark_frame = ttk.LabelFrame(self.root, text="水印")
        watermark_frame.grid(row=2, column=0, sticky="ew", **section_pad)

        row2 = ttk.Frame(watermark_frame)
        row2.pack(fill="x", **pad)
        self.watermark_chk = ttk.Checkbutton(
            row2, text="启用（红色，随机位置）", variable=self.watermark_enabled,
            command=self._on_toggle_watermark,
        )
        self.watermark_chk.pack(side="left")
        ttk.Label(row2, text="水印文字：").pack(side="left", padx=(12, 2))
        self.watermark_entry = ttk.Entry(row2, textvariable=self.watermark_text_var, width=30)
        self.watermark_entry.pack(side="left")
        self.watermark_entry.bind("<Return>", lambda e: self._on_preview())
        self.watermark_hint_label = ttk.Label(
            watermark_frame,
            text="不依赖 OCR，即使没装 Tesseract 也能用；可以和终端替换同时开启，也可以单独用。",
            foreground=HINT_COLOR,
            wraplength=760,
            justify="left",
        )
        self.watermark_hint_label.pack(fill="x", padx=6, pady=(0, 4))
        watermark_frame.bind(
            "<Configure>",
            lambda e: self.watermark_hint_label.configure(wraplength=max(240, e.width - 12)),
        )

        path_frame = ttk.LabelFrame(self.root, text="Word 文档（会读取里面嵌入的所有图片）")
        path_frame.grid(row=3, column=0, sticky="ew", **section_pad)

        row3 = ttk.Frame(path_frame)
        row3.pack(fill="x", **pad)
        ttk.Label(row3, text="文档路径：").pack(side="left")
        ttk.Entry(row3, textvariable=self.docx_path_var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row3, text="浏览...", command=self._browse_docx).pack(side="left")

        row4 = ttk.Frame(path_frame)
        row4.pack(fill="x", **pad)
        ttk.Label(row4, text="输出路径：").pack(side="left")
        ttk.Entry(row4, textvariable=self.output_path_var).pack(side="left", fill="x", expand=True, padx=4)
        ttk.Button(row4, text="另存为...", command=self._browse_output).pack(side="left")

        self.doc_hint_label = ttk.Label(
            path_frame,
            text="默认另存为新文件，不覆盖原文档，这样即使原文档还开在 Word 里也不影响；"
                 "如果确实要直接覆盖原文档，把输出路径改成跟文档路径一样即可（会自动生成 .bak 备份）。",
            foreground=HINT_COLOR, wraplength=850, justify="left",
        )
        self.doc_hint_label.pack(fill="x", padx=6, pady=(0, 4))
        path_frame.bind(
            "<Configure>",
            lambda e: self.doc_hint_label.configure(wraplength=max(240, e.width - 12)),
        )

        btn_frame = ttk.Frame(self.root)
        btn_frame.grid(row=4, column=0, sticky="ew", **section_pad)
        self.preview_btn = ttk.Button(btn_frame, text="预览", command=self._on_preview)
        self.preview_btn.pack(side="left", padx=4)
        self.execute_btn = ttk.Button(
            btn_frame, text="执行", command=self._on_execute, style="Accent.TButton",
        )
        self.execute_btn.pack(side="left", padx=4)
        self.cancel_btn = ttk.Button(btn_frame, text="取消", command=self._on_cancel, state="disabled")
        self.cancel_btn.pack(side="left", padx=4)
        self.status_label = ttk.Label(btn_frame, text="")
        self.status_label.pack(side="left", padx=12)

        progress_frame = ttk.Frame(self.root)
        progress_frame.grid(row=5, column=0, sticky="ew", **section_pad)
        self.progress_bar = ttk.Progressbar(progress_frame, mode="determinate", maximum=100, value=0)
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(0, 8))
        self.progress_label = ttk.Label(progress_frame, text="", width=22, anchor="w")
        self.progress_label.pack(side="left")

        nav_frame = ttk.Frame(self.root)
        nav_frame.grid(row=6, column=0, sticky="ew", **section_pad)
        self.prev_img_btn = ttk.Button(nav_frame, text="◀ 上一张", command=self._on_prev_image, state="disabled")
        self.prev_img_btn.pack(side="left", padx=(0, 4))
        self.next_img_btn = ttk.Button(nav_frame, text="下一张 ▶", command=self._on_next_image, state="disabled")
        self.next_img_btn.pack(side="left", padx=(0, 12))
        self.preview_nav_label = ttk.Label(nav_frame, text=EMPTY_PREVIEW_TEXT)
        self.preview_nav_label.pack(side="left")

        preview_frame = ttk.Frame(self.root)
        preview_frame.grid(row=7, column=0, sticky="nsew", **section_pad)

        ocr_box = ttk.LabelFrame(preview_frame, text="OCR 检测预览（点击看大图）")
        ocr_box.pack(side="left", fill="both", expand=True, padx=4)
        self.ocr_box = ocr_box
        ttk.Label(
            ocr_box, text="局部放大；黄圈 = 识别到的匹配位置", foreground=HINT_COLOR,
        ).pack(fill="x", padx=4, pady=(2, 0))
        self.ocr_preview_label = ttk.Label(ocr_box, text=EMPTY_PREVIEW_TEXT, anchor="center", cursor="hand2")
        self.ocr_preview_label.pack(fill="both", expand=True, padx=4, pady=4)
        self.ocr_preview_label.bind("<Button-1>", lambda e: self._open_image_viewer(self._ocr_full_im, "OCR 检测预览（大图）"))
        ocr_box.bind("<Configure>", lambda e: self._on_preview_box_resize("ocr", e.width, e.height))

        out_box = ttk.LabelFrame(preview_frame, text="输出预览图（处理后的效果，点击看大图）")
        out_box.pack(side="left", fill="both", expand=True, padx=4)
        self.out_box = out_box
        self.out_preview_label = ttk.Label(out_box, text=EMPTY_PREVIEW_TEXT, anchor="center", cursor="hand2")
        self.out_preview_label.pack(fill="both", expand=True, padx=4, pady=4)
        self.out_preview_label.bind("<Button-1>", lambda e: self._open_image_viewer(self._out_full_im, "输出效果预览（大图）"))
        out_box.bind("<Configure>", lambda e: self._on_preview_box_resize("out", e.width, e.height))

        log_frame = ttk.LabelFrame(self.root, text="处理日志")
        log_frame.grid(row=8, column=0, sticky="nsew", **section_pad)
        log_inner = ttk.Frame(log_frame)
        log_inner.pack(fill="both", expand=True, padx=4, pady=4)
        self.log_text = tk.Text(log_inner, height=10, wrap="word", state="disabled")
        scroll = ttk.Scrollbar(log_inner, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")

        self.root.bind("<Left>", self._on_key_prev_image)
        self.root.bind("<Right>", self._on_key_next_image)

    def _on_key_prev_image(self, event):
        if isinstance(self.root.focus_get(), (tk.Entry, tk.Spinbox, tk.Text)):
            return
        self._on_prev_image()

    def _on_key_next_image(self, event):
        if isinstance(self.root.focus_get(), (tk.Entry, tk.Spinbox, tk.Text)):
            return
        self._on_next_image()

    def _on_toggle_replace(self):
        state = "normal" if self.replace_enabled.get() else "disabled"
        self.old_str_entry.configure(state=state)
        self.new_str_entry.configure(state=state)
        self.ocr_upscale_spin.configure(state=state)

    def _on_toggle_watermark(self):
        state = "normal" if self.watermark_enabled.get() else "disabled"
        self.watermark_entry.configure(state=state)

    def _update_tesseract_ui(self):
        if self.tesseract_ready:
            self.tess_status_label.configure(
                text="✓ 已检测到 Tesseract OCR，终端替换功能可用。", foreground="#0a7a0a",
            )
            self.tess_install_btn.configure(state="disabled")
            self.replace_chk.configure(state="normal")
        else:
            self.tess_status_label.configure(
                text="✗ 未检测到 Tesseract OCR，终端替换功能暂不可用（不影响水印功能）。",
                foreground="#c00000",
            )
            self.tess_install_btn.configure(state="normal")
            self.replace_chk.configure(state="disabled")
            self.replace_enabled.set(False)
            self._on_toggle_replace()

    def _on_install_tesseract(self):
        if self._busy:
            return
        if not messagebox.askyesno(
            "确认下载",
            "即将从 GitHub 官方发布页下载 Tesseract OCR 安装包（约 30MB），\n"
            "下载完成后会自动打开安装向导，需要你手动点击完成安装步骤。\n\n是否继续？",
        ):
            return
        self._set_busy(True, "正在下载 Tesseract...")
        self.tess_install_btn.configure(state="disabled")
        threading.Thread(target=self._install_tesseract_worker, daemon=True).start()

    def _install_tesseract_worker(self):
        try:
            self._gui_log("正在获取最新版本的下载链接...")
            url = find_latest_tesseract_installer_url()
            if not url:
                self._gui_log(f"没能自动找到下载链接，请手动前往官网下载：{TESSERACT_WIKI_URL}")
                self.root.after(0, lambda: messagebox.showerror(
                    "错误", f"没能自动找到下载链接，请手动前往：\n{TESSERACT_WIKI_URL}"))
                return

            self._gui_log(f"下载地址：{url}")
            dest = os.path.join(tempfile.gettempdir(), os.path.basename(url))

            last_pct = [-1]

            def progress(down, total):
                if total:
                    pct = down * 100 // total
                    if pct != last_pct[0] and pct % 10 == 0:
                        last_pct[0] = pct
                        self._gui_log(f"下载进度：{pct}%")

            download_file(url, dest, progress_cb=progress, should_cancel=lambda: self._cancel_requested)
            self._gui_log(f"下载完成：{dest}")
            self._gui_log("正在启动安装向导，请在弹出的窗口里手动完成安装（一路 Next 就行）...")

            proc = subprocess.Popen([dest])
            while proc.poll() is None:
                if self._cancel_requested:
                    proc.terminate()
                    raise Cancelled("已取消安装")
                time.sleep(0.3)

            self._gui_log("安装向导已关闭，重新检测 Tesseract...")
            pytesseract.pytesseract.tesseract_cmd = "tesseract"
            self.tesseract_ready = is_tesseract_available()
            if self.tesseract_ready:
                self._gui_log("检测成功：Tesseract OCR 已可用，终端替换功能已解锁。")
            else:
                self._gui_log(
                    "还是没检测到 Tesseract，可能是安装没完成、装到了非默认路径，或者需要重启程序才能生效。"
                    "如果确定装好了，可以把脚本顶部 TESSERACT_CMD 改成实际安装路径后重新运行。"
                )
            self.root.after(0, self._update_tesseract_ui)
        except Cancelled:
            self._gui_log("已取消 Tesseract 安装。")
            try:
                if os.path.exists(dest):
                    os.remove(dest)
            except OSError:
                pass
            self.root.after(0, lambda: messagebox.showinfo("已取消", "已取消 Tesseract 安装。"))
            self.root.after(0, self._update_tesseract_ui)
        except Exception as e:
            err_msg = str(e)
            self._gui_log(f"[安装出错] {err_msg}")
            self.root.after(0, lambda: messagebox.showerror("错误", err_msg))
        finally:
            self.root.after(0, self._set_busy, False, "")

    def _browse_docx(self):
        path = filedialog.askopenfilename(
            title="选择 Word 文档", filetypes=[("Word 文档", "*.docx"), ("所有文件", "*.*")],
        )
        if not path:
            return
        self.docx_path_var.set(path)
        p = Path(path)
        self.output_path_var.set(str(p.with_name(p.stem + "_replaced" + p.suffix)))

    def _browse_output(self):
        initial = self.output_path_var.get() or self.docx_path_var.get()
        initial_dir = str(Path(initial).parent) if initial else None
        initial_file = Path(initial).name if initial else "output.docx"
        path = filedialog.asksaveasfilename(
            title="另存为", defaultextension=".docx", filetypes=[("Word 文档", "*.docx")],
            initialdir=initial_dir, initialfile=initial_file,
        )
        if path:
            self.output_path_var.set(path)

    def log(self, msg):
        self.log_text.configure(state="normal")
        self.log_text.insert("end", str(msg) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def _gui_log(self, msg):
        # Queue background messages and paint them in batches. Updating a
        # Tk Text widget for every OCR/image event made the whole UI stutter.
        self._log_queue.append(str(msg))
        if not self._log_flush_scheduled:
            self._log_flush_scheduled = True
            self.root.after(50, self._flush_log_queue)

    def _flush_log_queue(self):
        self._log_flush_scheduled = False
        if not self._log_queue:
            return
        batch = []
        while self._log_queue and len(batch) < 80:
            batch.append(self._log_queue.popleft())
        self.log_text.configure(state="normal")
        self.log_text.insert("end", "\n".join(batch) + "\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")
        # Keep the Text widget bounded during long batch runs.
        try:
            line_count = int(self.log_text.index("end-1c").split(".")[0])
            if line_count > 1000:
                self.log_text.configure(state="normal")
                self.log_text.delete("1.0", f"{line_count - 1000}.0")
                self.log_text.configure(state="disabled")
        except (tk.TclError, ValueError):
            pass
        if self._log_queue:
            self._log_flush_scheduled = True
            self.root.after(50, self._flush_log_queue)

    def _set_busy(self, busy, status=""):
        self._busy = busy
        if busy:
            self._cancel_requested = False
        state = "disabled" if busy else "normal"
        self.preview_btn.configure(state=state)
        self.execute_btn.configure(state=state)
        self.cancel_btn.configure(state="normal" if busy else "disabled")
        self.status_label.configure(text=status)

    def _on_cancel(self):
        if not self._busy or self._cancel_requested:
            return
        self._cancel_requested = True
        self.cancel_btn.configure(state="disabled")
        self.log("正在取消，请稍候...")

    def _update_progress(self, done, total, phase):
        if total <= 0:
            self.progress_bar.configure(value=0)
            self.progress_label.configure(text="")
            return
        pct = done * 100 // total
        now = time.monotonic()
        current = (pct, total, phase)
        if current != self._last_progress_ui and (now - self._last_progress_at < 0.08) and done < total:
            return
        self._last_progress_ui = current
        self._last_progress_at = now
        self.progress_bar.configure(value=pct)
        self.progress_label.configure(text=f"{phase}：{done} / {total}")

    def _queue_progress(self, done, total, phase):
        self._progress_pending = (done, total, phase)
        if not self._progress_drain_scheduled:
            self._progress_drain_scheduled = True
            self.root.after(80, self._drain_progress)

    def _drain_progress(self):
        self._progress_drain_scheduled = False
        pending = self._progress_pending
        self._progress_pending = None
        if pending:
            self._update_progress(*pending)
        if self._progress_pending is not None:
            self._progress_drain_scheduled = True
            self.root.after(80, self._drain_progress)

    def _collect_inputs(self):
        docx_path = self.docx_path_var.get().strip()
        if not docx_path or not os.path.exists(docx_path):
            messagebox.showwarning("提示", "请先选择一个存在的 Word 文档。")
            return None

        replace_on = self.replace_enabled.get()
        watermark_on = self.watermark_enabled.get()
        if not replace_on and not watermark_on:
            messagebox.showwarning("提示", "终端替换和打水印至少要开启一个。")
            return None

        old_str = self.old_str_var.get().strip() if replace_on else ""
        new_str = self.new_str_var.get().strip() if replace_on else ""
        if replace_on and (not old_str or not new_str):
            messagebox.showwarning("提示", "开启了终端替换，原字符串和新字符串都不能为空。")
            return None
        if replace_on and not self.font_path:
            messagebox.showerror("错误", "系统里没找到可用的等宽字体，无法进行终端替换。"
                                          "请取消勾选终端替换，或安装 Consolas 等字体后重试。")
            return None
        if replace_on and not self.tesseract_ready:
            messagebox.showerror("错误", "还没检测到 Tesseract OCR，无法进行终端替换。"
                                          "请先点「一键下载安装」，或取消勾选终端替换只用水印功能。")
            return None

        watermark_text = self.watermark_text_var.get().strip() if watermark_on else ""
        if watermark_on and not watermark_text:
            messagebox.showwarning("提示", "开启了打水印，水印文字不能为空。")
            return None

        ocr_upscale = OCR_UPSCALE
        if replace_on:
            try:
                ocr_upscale = int(self.ocr_upscale_var.get())
            except (tk.TclError, ValueError):
                messagebox.showwarning("提示", "OCR 放大倍数必须是整数。")
                return None
            if ocr_upscale < 1:
                messagebox.showwarning("提示", "OCR 放大倍数至少是 1。")
                return None

        return {
            "docx_path": docx_path,
            "old_str": old_str,
            "new_str": new_str,
            "watermark_text": watermark_text or None,
            "ocr_upscale": ocr_upscale,
        }

    def _on_preview(self):
        if self._busy:
            return
        inputs = self._collect_inputs()
        if not inputs:
            return
        self._set_busy(True, "正在生成预览...")
        need_reload = (inputs["docx_path"] != self._preview_docx_path) or not self._preview_images
        start_index = 0 if need_reload else self._preview_index
        threading.Thread(target=self._preview_worker, args=(inputs, need_reload, start_index), daemon=True).start()

    def _on_prev_image(self):
        self._navigate_preview(-1)

    def _on_next_image(self):
        self._navigate_preview(1)

    def _navigate_preview(self, delta):
        if self._busy or not self._preview_images:
            return
        inputs = self._collect_inputs()
        if not inputs:
            return
        new_index = self._preview_index + delta
        if new_index < 0 or new_index >= len(self._preview_images):
            return
        self._set_busy(True, "正在生成预览...")
        threading.Thread(target=self._preview_worker, args=(inputs, False, new_index), daemon=True).start()

    def _preview_worker(self, inputs, need_reload, index):
        try:
            if need_reload:
                self._gui_log("正在解压文档、读取图片列表...")
                self._ocr_cache.clear()
                if self._preview_tmpdir:
                    self._preview_tmpdir.cleanup()
                self._preview_tmpdir = tempfile.TemporaryDirectory()
                self._preview_images = extract_docx_images(inputs["docx_path"], self._preview_tmpdir.name)
                self._preview_docx_path = inputs["docx_path"]
                if not self._preview_images:
                    self._gui_log("文档里没有找到任何嵌入图片。")
                    return

            images = self._preview_images
            index = max(0, min(index, len(images) - 1))
            self._preview_index = index
            sample_path = images[index]
            im = Image.open(sample_path).convert("RGB")

            cache_key = (str(sample_path), inputs["old_str"], inputs["ocr_upscale"])
            if inputs["old_str"]:
                matches = self._ocr_cache.get(cache_key)
                if matches is None:
                    matches = find_matches(im, inputs["old_str"], ocr_upscale=inputs["ocr_upscale"])
                    self._ocr_cache[cache_key] = matches
            else:
                matches = []
            self._gui_log(f"预览第 {index + 1}/{len(images)} 张：{sample_path.name}" + (
                f"，OCR 放大 {inputs['ocr_upscale']} 倍，命中 {len(matches)} 处 \u201c{inputs['old_str']}\u201d"
                if inputs["old_str"] else "（未开启终端替换，仅预览水印效果）"
            ))

            ocr_preview_im = build_ocr_zoom_preview(im, matches)

            out_im = im.copy()
            _, _, out_im = finalize_image(
                out_im, inputs["old_str"], inputs["new_str"],
                self.font_path, inputs["watermark_text"], self.watermark_font_path,
                # Reuse the OCR result above; running Tesseract a second time
                # was the main source of the sluggish preview interaction.
                ocr_upscale=inputs["ocr_upscale"], matches=matches,
            )

            self.root.after(0, self._show_previews, ocr_preview_im, out_im, index, len(images), sample_path.name)
        except Exception as e:
            self._gui_log(f"[预览出错] {e}")
        finally:
            self.root.after(0, self._set_busy, False, "")

    def _show_previews(self, ocr_im, out_im, index, total, name):
        self._ocr_full_im = ocr_im
        self._out_full_im = out_im
        self._ocr_photo = to_preview_photo(ocr_im, max_size=self._preview_box_size(self.ocr_box))
        self._out_photo = to_preview_photo(out_im, max_size=self._preview_box_size(self.out_box))
        self.ocr_preview_label.configure(image=self._ocr_photo, text="")
        self.out_preview_label.configure(image=self._out_photo, text="")
        self.preview_nav_label.configure(text=f"第 {index + 1} / {total} 张：{name}")
        self.prev_img_btn.configure(state="normal" if index > 0 else "disabled")
        self.next_img_btn.configure(state="normal" if index < total - 1 else "disabled")

    def _preview_box_size(self, box):
        w, h = box.winfo_width(), box.winfo_height()
        if w <= 1 or h <= 1:
            return PREVIEW_MAX_SIZE
        return (max(w - 16, 50), max(h - 32, 50))

    def _on_preview_box_resize(self, which, box_w, box_h):
        prev_id = self._resize_after_ids.get(which)
        if prev_id:
            self.root.after_cancel(prev_id)
        self._resize_after_ids[which] = self.root.after(
            220, lambda: self._redraw_preview_pane(which, box_w, box_h))

    def _redraw_preview_pane(self, which, box_w, box_h):
        self._resize_after_ids[which] = None
        full_im = self._ocr_full_im if which == "ocr" else self._out_full_im
        if full_im is None:
            return
        max_size = (max(box_w - 16, 50), max(box_h - 32, 50))
        photo = to_preview_photo(full_im, max_size=max_size)
        if which == "ocr":
            self._ocr_photo = photo
            self.ocr_preview_label.configure(image=photo)
        else:
            self._out_photo = photo
            self.out_preview_label.configure(image=photo)

    def _open_image_viewer(self, im, title):
        if im is None:
            return
        top = tk.Toplevel(self.root)
        top.title(title)

        screen_w = self.root.winfo_screenwidth()
        screen_h = self.root.winfo_screenheight()
        max_w = int(screen_w * 0.92)
        max_h = int(screen_h * 0.88)

        disp_im = im.convert("RGB")
        if disp_im.width > max_w or disp_im.height > max_h:
            disp_im = disp_im.copy()
            disp_im.thumbnail((max_w, max_h), Image.LANCZOS)

        photo = ImageTk.PhotoImage(disp_im)
        top._photo_ref = photo

        canvas = tk.Canvas(top, width=disp_im.width, height=disp_im.height,
                            scrollregion=(0, 0, disp_im.width, disp_im.height))
        canvas.pack(fill="both", expand=True)
        canvas.create_image(0, 0, anchor="nw", image=photo)

        top.geometry(f"{disp_im.width}x{disp_im.height}")

    def _on_execute(self):
        if self._busy:
            return
        inputs = self._collect_inputs()
        if not inputs:
            return

        output_path = self.output_path_var.get().strip()
        if not output_path:
            p = Path(inputs["docx_path"])
            output_path = str(p.with_name(p.stem + "_replaced" + p.suffix))
            self.output_path_var.set(output_path)

        overwrite = str(Path(output_path).resolve()) == str(Path(inputs["docx_path"]).resolve())
        msg = f"确认开始处理？\n\n文档：{inputs['docx_path']}\n输出：{output_path}"
        if overwrite:
            msg += "\n\n注意：输出路径和原文档相同，将直接覆盖原文档（会自动生成 .bak 备份）。"
        if not messagebox.askyesno("确认", msg):
            return

        self._save_settings()
        self._set_busy(True, "正在处理...")
        threading.Thread(target=self._execute_worker, args=(inputs, output_path), daemon=True).start()

    def _execute_worker(self, inputs, output_path):
        try:
            self._gui_log("===== 开始处理 =====")
            self._gui_log(f"用 OCR（放大 {inputs['ocr_upscale']} 倍）识别并处理，图片较多时会需要一点时间...")

            def progress(done, total, phase):
                # Keep only the newest progress sample; one Tk callback drains
                # it at a steady cadence instead of queueing hundreds of jobs.
                self._queue_progress(done, total, phase)

            preview, total, wrote = process_docx(
                inputs["docx_path"], inputs["old_str"], inputs["new_str"], self.font_path,
                output_path=output_path,
                watermark_text=inputs["watermark_text"], watermark_font_path=self.watermark_font_path,
                log=self._gui_log, ocr_upscale=inputs["ocr_upscale"], progress_cb=progress,
                should_cancel=lambda: self._cancel_requested,
            )

            if not wrote:
                self.root.after(0, lambda: messagebox.showinfo(
                    "完成", "没有可处理的内容，未做任何修改，详情见上方日志。"))
                return

            if preview:
                self._gui_log(f"共 {len(preview)} 张图片命中，合计 {total} 处。")
            if inputs["watermark_text"]:
                self._gui_log("水印已盖在文档里的全部图片上（不止命中文字替换的那些）。")

            self._gui_log(f"完成：{len(preview)} 张图片、合计 {total} 处，已写入 {output_path}")
            self.root.after(0, lambda: messagebox.showinfo("完成", f"处理完成，已写入：\n{output_path}"))
        except Cancelled:
            self._gui_log("已取消，未写入任何内容。")
            self.root.after(0, lambda: messagebox.showinfo("已取消", "已取消处理，未做任何修改。"))
        except PermissionError as e:
            err_msg = str(e)
            self._gui_log(f"[失败] {err_msg}")
            self.root.after(0, lambda: messagebox.showerror("错误", err_msg))
        except Exception as e:
            err_msg = str(e)
            self._gui_log(f"[错误] {err_msg}")
            self.root.after(0, lambda: messagebox.showerror("错误", err_msg))
        finally:
            self.root.after(0, self._set_busy, False, "")
            self.root.after(0, self._update_progress, 0, 0, "")


def main():
    _enable_dpi_awareness()
    root = tk.Tk()
    if STARTUP_PASSWORD:
        root.withdraw()
        password = simpledialog.askstring(
            "启动密码", "请输入启动密码：", show="*", parent=root,
        )
        if password is None or password.casefold() != STARTUP_PASSWORD.casefold():
            messagebox.showerror("密码错误", "启动密码不正确。", parent=root)
            root.destroy()
            return
        root.deiconify()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

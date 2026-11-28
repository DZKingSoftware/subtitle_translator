"""
Subtitr tarjimon (real vaqt, lokal AI)
Ekranning belgilangan joyidagi subtitrni o'qiydi (OCR), lokal NLLB-200
(CTranslate2) modeli orqali tarjima qiladi va tarjimani sozlanadigan
to'rtburchak (ko'chiriladigan va o'lchami o'zgaradigan) ichida ko'rsatadi.

Dastur ochilganda avval loader (logotip + yuklanish chizig'i) chiqadi,
og'ir kutubxonalar va model yuklanib bo'lgach asosiy oyna ochiladi.
"""
import sys
import os
import io
import re
import json
import time
import queue
import base64
import difflib
import threading
import ctypes
import tkinter as tk
from tkinter import ttk, colorchooser, messagebox

# Windows'da DPI (ekran masshtabi) muammosini oldini olish
if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

if sys.platform == "win32":
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("SubtitleTranslator.App")
    except Exception:
        pass

# --- Og'ir kutubxonalar loader ichida (load_heavy) yuklanadi ---
mss = None
pytesseract = None
Image = ImageStat = ImageChops = ImageOps = None
ctranslate2 = None
AutoTokenizer = None
snapshot_download = None

TESS_WIN = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

# Til nomi: (NLLB kodi, Tesseract kodi)
LANGS = {
    "English": ("eng_Latn", "eng"),
    "Русский": ("rus_Cyrl", "rus"),
    "O'zbek": ("uzn_Latn", "uzb"),
}
MODES = {
    "Och rangli matn (oq / sariq)": "light",
    "To'q rangli matn": "dark",
}
KEY = "#010101"  # shaffoflik uchun maxsus rang
CFG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "settings.json")
MODEL_REPO = "Tushe/nllb-200-600M-ct2-int8"
TOKENIZER_REPO = "facebook/nllb-200-distilled-600M"

BOX_MIN_W = 140      # tarjima shaklining minimal eni
BOX_MIN_H = 44       # tarjima shaklining minimal bo'yi
BOX_PAD = 8          # shakl ichidagi chekka
FONT_MIN = 8         # matn sig'masa shrift shu o'lchamgacha kichrayadi

# Loader ranglari
SPLASH_BG = "#12161d"
SPLASH_TRACK = "#262c38"
SPLASH_ACCENT = "#00c853"
SPLASH_TEXT = "#e8ecf1"
SPLASH_MUTED = "#8b95a5"

DEFAULTS = {
    "src": "English", "dst": "O'zbek",
    "fg": "#ffffff", "bg": "#000000",
    "transparent": False, "size": 22,
    "mode": "Och rangli matn (oq / sariq)",
    "box": None,     # [x, y, eni, bo'yi] - tarjima shaklining saqlangan holati
}

# Subtitrda shovqin sifatida chiqadigan ortiqcha belgilar
NOISE_CHARS_RE = re.compile(r"[@#\$%\^&\*\+=<>~`|\\\/\[\]\{\}_]")


def clean_ocr_text(raw: str) -> str:
    # Ortiqcha belgilarni olib tashlash
    s = NOISE_CHARS_RE.sub(" ", raw)
    # Ketma-ket chiziqcha yoki nuqtalarni tartiblash
    s = re.sub(r"[-–—]{2,}", " ", s)
    s = re.sub(r"\s+", " ", s).strip()

    # Harflar sonini tekshiramiz (faqat raqam/belgi bo'lsa - axlat)
    letters = sum(ch.isalpha() for ch in s)
    if letters < 2:
        return ""

    # Har bir so'zni tozalab, ma'nosiz qisqa "axlat" tokenlarni chiqaramiz
    cleaned_words = []
    for tok in s.split():
        # So'z boshidagi va oxiridagi ortiqcha belgilarni olib tashlash
        t = tok.strip(".,!?:;\"'()«»—–-")
        if not t:
            continue
        # Agar faqat raqamlardan iborat bo'lsa (masalan "98") o'tkazib yuboramiz
        if t.isdigit():
            continue
        # Agar 1 harf bo'lsa va u "I" yoki "a" bo'lmasa (masalan "x", "z")
        if len(t) == 1 and t.isalpha() and t.lower() not in ("i", "a"):
            continue
        cleaned_words.append(t)

    result = " ".join(cleaned_words).strip()
    if sum(ch.isalpha() for ch in result) < 2:
        return ""
    return result


def load_cfg():
    cfg = dict(DEFAULTS)
    try:
        with open(CFG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_cfg(cfg):
    try:
        with open(CFG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


def resource_path(rel_path: str) -> str:
    """PyInstaller (.exe) va oddiy Python rejimida fayl yo'lini to'g'ri topadi."""
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel_path)


def exclude_from_capture(win):
    """
    Tarjima oynasini ekran tasvirini olishdan (OCR'dan) yashiradi, shunda
    shakl subtitr ustiga tushib qolsa ham dastur o'z tarjimasini o'qib olmaydi.
    Windows 10 (2004+) da ishlaydi; boshqa hollarda e'tiborsiz qoldiriladi.
    """
    if sys.platform != "win32":
        return
    try:
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, 0x11)  # WDA_EXCLUDEFROMCAPTURE
    except Exception:
        pass


def load_heavy(step):
    """Og'ir kutubxonalarni bosqichma-bosqich yuklaydi (loader fonida)."""
    global mss, pytesseract, Image, ImageStat, ImageChops, ImageOps
    global ctranslate2, AutoTokenizer, snapshot_download

    step("Kutubxonalar yuklanmoqda...", 0.00, 0.15)
    import mss
    import pytesseract
    from PIL import Image, ImageStat, ImageChops, ImageOps
    if os.path.exists(TESS_WIN):
        pytesseract.pytesseract.tesseract_cmd = TESS_WIN

    step("Tarjima dvigateli yuklanmoqda...", 0.15, 0.30)
    import ctranslate2

    step("Til kutubxonalari yuklanmoqda...", 0.30, 0.60)
    from huggingface_hub import snapshot_download
    from transformers import AutoTokenizer


# ======================= LOADER (splash) =======================
_LOGO_PIL = None


def logo_pil():
    """logo.png yoki icon.ico dan (eng katta kadr) PIL rasmini oladi."""
    global _LOGO_PIL
    if _LOGO_PIL is not None:
        return _LOGO_PIL
    try:
        from PIL import Image as PILImage
        for name in ("logo.png", "icon.ico"):
            path = resource_path(name)
            if os.path.exists(path):
                _LOGO_PIL = PILImage.open(path).convert("RGBA")
                return _LOGO_PIL
    except Exception:
        pass
    return None


def pil_to_photo(im, size):
    """PIL rasmini kvadratga keltirib, tk.PhotoImage qiladi (ImageTk kerak emas)."""
    from PIL import Image as PILImage
    side = max(im.size)
    canvas = PILImage.new("RGBA", (side, side), (0, 0, 0, 0))
    canvas.paste(im, ((side - im.width) // 2, (side - im.height) // 2))
    canvas = canvas.resize((size, size), PILImage.LANCZOS)
    buf = io.BytesIO()
    canvas.save(buf, "PNG")
    return tk.PhotoImage(data=base64.b64encode(buf.getvalue()))


def load_logo(size=120):
    im = logo_pil()
    if im is None:
        return None
    try:
        return pil_to_photo(im, size)
    except Exception:
        return None


def apply_window_icon(root):
    """Oyna sarlavhasi, vazifalar paneli (taskbar) va Alt+Tab uchun logotipni o'rnatadi."""
    ico = resource_path("icon.ico")
    if os.path.exists(ico):
        try:
            root.iconbitmap(default=ico)
        except Exception:
            pass
    im = logo_pil()
    if im is not None:
        try:
            photos = [pil_to_photo(im, sz) for sz in (128, 48, 32, 16)]
            root._icon_refs = photos          # rasmlar o'chib ketmasligi uchun
            root.iconphoto(True, *photos)     # True - keyingi barcha oynalarga ham
        except Exception:
            pass


class Splash:
    """Logotip + pastida yuklanish chizig'i. Chiziq to'lgach on_done() chaqiriladi."""
    W, H = 460, 300
    BAR_H = 6

    def __init__(self, root, on_done):
        self.root = root
        self.on_done = on_done
        self.floor, self.ceil = 0.0, 0.10
        self.text = "Ishga tushirilmoqda..."
        self.shown = 0.0
        self.finish_requested = False
        self.error = None
        self._closing = False
        self._last_text = None

        win = tk.Toplevel(root)
        self.win = win
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        win.geometry(f"{self.W}x{self.H}+{(sw - self.W) // 2}+{(sh - self.H) // 2}")
        win.configure(bg=SPLASH_BG)

        self.logo_img = load_logo(120)
        if self.logo_img is not None:
            tk.Label(win, image=self.logo_img, bg=SPLASH_BG, bd=0).place(relx=0.5, y=26, anchor="n")
        tk.Label(win, text="Subtitle Translator", bg=SPLASH_BG, fg=SPLASH_TEXT,
                 font=("Segoe UI", 16, "bold")).place(relx=0.5, y=162, anchor="n")
        self.status_lbl = tk.Label(win, text=self.text, bg=SPLASH_BG, fg=SPLASH_MUTED,
                                   font=("Segoe UI", 10))
        self.status_lbl.place(relx=0.5, y=206, anchor="n")
        self.pct_lbl = tk.Label(win, text="0%", bg=SPLASH_BG, fg=SPLASH_MUTED,
                                font=("Segoe UI", 9))
        self.pct_lbl.place(relx=0.5, y=232, anchor="n")

        self.bar = tk.Canvas(win, width=self.W, height=self.BAR_H, bg=SPLASH_TRACK,
                             highlightthickness=0, bd=0)
        self.bar.place(x=0, y=self.H - self.BAR_H)
        self.fill = self.bar.create_rectangle(0, 0, 0, self.BAR_H, fill=SPLASH_ACCENT, width=0)

        win.update()          # loader darhol ko'rinishi uchun
        self._tick()

    # --- yuklovchi oqimdan chaqiriladi (faqat oddiy atributlarni o'zgartiradi) ---
    def set_step(self, text, start, end):
        self.text = text
        self.ceil = end
        self.floor = start

    def finish(self):
        self.text = "Tayyor!"
        self.finish_requested = True

    def fail(self, err):
        self.error = err

    # --- asosiy oqimda ---
    def _tick(self):
        if self.error is not None:
            err = self.error
            try:
                self.win.destroy()
            except Exception:
                pass
            messagebox.showerror("Dasturni yuklashda xato", str(err))
            self.root.destroy()
            return

        goal = 1.0 if self.finish_requested else self.floor
        if self.shown < goal:
            self.shown = min(goal, self.shown + max((goal - self.shown) * 0.18, 0.0025))
        elif not self.finish_requested and self.shown < self.ceil:
            # bosqich uzoq davom etsa ham chiziq "qotib qolmasligi" uchun sekin siljiydi
            self.shown += (self.ceil - self.shown) * 0.006

        self.bar.coords(self.fill, 0, 0, int(self.W * self.shown), self.BAR_H)
        self.pct_lbl.config(text=f"{int(self.shown * 100)}%")
        if self.text != self._last_text:
            self._last_text = self.text
            self.status_lbl.config(text=self.text)

        if self.finish_requested and self.shown >= 0.999 and not self._closing:
            self._closing = True
            self.root.after(250, self._close)
        if not self._closing:
            self.root.after(25, self._tick)

    def _close(self):
        try:
            self.win.destroy()
        except Exception:
            pass
        self.on_done()


# ======================= TARJIMON =======================
class LocalNLLBTranslator:
    """Lokal NLLB-200 modelini CTranslate2 orqali yuklaydi va tarjima qiladi."""

    def __init__(self, step_cb=None):
        self.step = step_cb or (lambda *a: None)
        self._lock = threading.Lock()
        self.translator = None
        self.tokenizer = None
        self._load()

    def _load(self):
        # 1) Avval faqat lokal keshdan qidiramiz (internetga murojaat qilmaydi - tez)
        self.step("Tarjima modeli yuklanmoqda...", 0.60, 0.85)
        try:
            model_dir = snapshot_download(repo_id=MODEL_REPO, local_files_only=True)
        except Exception:
            # 2) Kesh yo'q bo'lsa (birinchi ishga tushirish) - internetdan yuklab olamiz
            self.step("Model yuklab olinmoqda (birinchi marta, internet kerak)...", 0.60, 0.85)
            model_dir = snapshot_download(repo_id=MODEL_REPO)

        self.step("Tarjimon ishga tushirilmoqda...", 0.85, 0.93)
        device = "cuda" if "cuda" in ctranslate2.get_supported_compute_types("cuda") else "cpu"
        compute_type = "int8_float16" if device == "cuda" else "int8"
        try:
            self.translator = ctranslate2.Translator(model_dir, device=device, compute_type=compute_type)
        except Exception:
            self.translator = ctranslate2.Translator(model_dir, device="cpu", compute_type="int8")

        self.step("Tokenizer yuklanmoqda...", 0.93, 0.99)
        try:
            self.tokenizer = AutoTokenizer.from_pretrained(TOKENIZER_REPO, local_files_only=True)
        except Exception:
            self.step("Tokenizer yuklab olinmoqda (birinchi marta)...", 0.93, 0.99)
            self.tokenizer = AutoTokenizer.from_pretrained(TOKENIZER_REPO)

    def translate(self, text: str, src_lang: str, dst_lang: str) -> str:
        if not text.strip() or src_lang == dst_lang:
            return text
        with self._lock:
            self.tokenizer.src_lang = src_lang
            encoded = self.tokenizer(text, truncation=True, max_length=256)
            tokens = self.tokenizer.convert_ids_to_tokens(encoded["input_ids"])
            results = self.translator.translate_batch(
                [tokens],
                target_prefix=[[dst_lang]],
                beam_size=2,
                max_decoding_length=200,
            )
            out_tokens = results[0].hypotheses[0]
            if out_tokens and out_tokens[0] == dst_lang:
                out_tokens = out_tokens[1:]
            out_ids = self.tokenizer.convert_tokens_to_ids(out_tokens)
            return self.tokenizer.decode(out_ids, skip_special_tokens=True).strip()


class Worker(threading.Thread):
    """Ekranni o'qiydi -> OCR -> tozalash -> lokal tarjima -> navbatga qo'yadi."""

    def __init__(self, app, local_model):
        super().__init__(daemon=True)
        self.app = app
        self.local_model = local_model
        self.stop_ev = threading.Event()

    def prep(self, img):
        gray = img.convert("L")
        if gray.width < 1500:
            gray = gray.resize((gray.width * 2, gray.height * 2), Image.LANCZOS)
        if self.app.mode == "light":
            out = gray.point(lambda p: 0 if p > 175 else 255)
        else:
            out = gray.point(lambda p: 0 if p < 85 else 255)
        return ImageOps.expand(out, border=14, fill=255)

    def run(self):
        app = self.app
        last_thumb = None
        shown_text = ""
        pending = ""
        pending_count = 0
        empty = 0
        cache = {}
        MIN_GAP = 0.35

        src_code = LANGS[app.src][0]
        dst_code = LANGS[app.dst][0]
        last_req = 0.0

        MSS = getattr(mss, "MSS", None) or mss.mss
        with MSS() as sct:
            while not self.stop_ev.is_set():
                self.stop_ev.wait(0.18)
                try:
                    l, t, r, b = app.region
                    shot = sct.grab({"left": l, "top": t, "width": r - l, "height": b - t})
                    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
                    binimg = self.prep(img)

                    thumb = binimg.resize((96, 24))
                    changed = True
                    if last_thumb is not None:
                        diff = ImageStat.Stat(ImageChops.difference(thumb, last_thumb)).mean[0]
                        changed = diff >= 3.5
                    if changed:
                        last_thumb = thumb
                        src_ocr = LANGS[app.src][1]
                        raw = pytesseract.image_to_string(binimg, lang=src_ocr, config="--psm 6")
                        text = clean_ocr_text(raw)

                        if not text:
                            empty += 1
                            pending, pending_count = "", 0
                            if empty >= 2 and shown_text != "":
                                shown_text = ""
                                app.q.put("")
                            continue
                        empty = 0
                        if pending and difflib.SequenceMatcher(None, text.lower(), pending.lower()).ratio() > 0.88:
                            pending_count += 1
                            pending = text
                        else:
                            pending, pending_count = text, 1
                    else:
                        if not pending:
                            continue
                        pending_count += 1

                    if pending_count < 2:
                        continue
                    text = pending

                    if shown_text and difflib.SequenceMatcher(None, text.lower(), shown_text.lower()).ratio() > 0.82:
                        pending, pending_count = "", 0
                        continue

                    key = (text.lower(), src_code, dst_code)
                    if key not in cache:
                        now = time.time()
                        if (now - last_req) < MIN_GAP:
                            continue
                        last_req = now
                        translated = self.local_model.translate(text, src_code, dst_code)
                        cache[key] = translated
                        if len(cache) > 500:
                            cache.pop(next(iter(cache)))

                    shown_text = text
                    pending, pending_count = "", 0
                    app.q.put(cache[key] or "")
                except Exception as e:
                    print("Xato:", e)


# ======================= ASOSIY ILOVA =======================
class App:
    def __init__(self, root, local_model):
        self.cfg = load_cfg()
        self.q = queue.Queue()
        self.worker = None
        self.local_model = local_model
        self.region = None
        self.src = self.cfg["src"]
        self.dst = self.cfg["dst"]
        self.mode = MODES.get(self.cfg["mode"], "light")

        # Tarjima shakli: None bo'lsa - standart (subtitr joyining tepasi)
        self.box = None
        b = self.cfg.get("box")
        if isinstance(b, (list, tuple)) and len(b) == 4:
            try:
                self.box = [int(v) for v in b]
            except Exception:
                self.box = None
        self.editor = None
        self.last_text = ""

        self.root = root
        self.root.title("Subtitr tarjimon (Lokal)")
        self.root.resizable(False, False)
        self.root.attributes("-topmost", True)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)

        self.fg = self.cfg["fg"]
        self.bg = self.cfg["bg"]
        self.transparent_var = tk.BooleanVar(value=self.cfg["transparent"])
        self.size_var = tk.IntVar(value=self.cfg["size"])
        self.mode_var = tk.StringVar(value=self.cfg["mode"])

        self.overlay = None
        self.label = None

        self.build_setup()
        self.build_settings()
        self.show_frame(self.setup_frame)
        self.root.after(80, self.poll)
        self.root.deiconify()

    # ---------- Oynalar ----------
    def show_frame(self, frame):
        for f in (self.setup_frame, self.settings_frame):
            f.pack_forget()
        frame.pack(padx=18, pady=16, fill="both")

    def build_setup(self):
        f = ttk.Frame(self.root)
        self.setup_frame = f
        ttk.Label(f, text="Tillarni tanlang", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=3, pady=(0, 12))

        names = list(LANGS.keys())
        ttk.Label(f, text="Qaysi tildan:").grid(row=1, column=0, sticky="w")
        self.src_cb = ttk.Combobox(f, values=names, state="readonly", width=14)
        self.src_cb.set(self.src)
        self.src_cb.grid(row=2, column=0, padx=(0, 6))

        ttk.Button(f, text="⇄", width=3, command=self.swap).grid(row=2, column=1)

        ttk.Label(f, text="Qaysi tilga:").grid(row=1, column=2, sticky="w", padx=(6, 0))
        self.dst_cb = ttk.Combobox(f, values=names, state="readonly", width=14)
        self.dst_cb.set(self.dst)
        self.dst_cb.grid(row=2, column=2, padx=(6, 0))

        ttk.Button(f, text="Next", command=self.on_next).grid(
            row=3, column=0, columnspan=3, pady=(16, 4), ipadx=30)

    def build_settings(self):
        f = ttk.Frame(self.root)
        self.settings_frame = f
        ttk.Label(f, text="Sozlamalar", font=("Segoe UI", 13, "bold")).grid(
            row=0, column=0, columnspan=2, pady=(0, 10))

        ttk.Label(f, text="Matn rangi:").grid(row=1, column=0, sticky="w", pady=3)
        self.fg_btn = tk.Button(f, width=10, bg=self.fg, command=self.pick_fg)
        self.fg_btn.grid(row=1, column=1, sticky="e")

        ttk.Label(f, text="Fon rangi:").grid(row=2, column=0, sticky="w", pady=3)
        self.bg_btn = tk.Button(f, width=10, bg=self.bg, command=self.pick_bg)
        self.bg_btn.grid(row=2, column=1, sticky="e")

        ttk.Checkbutton(f, text="Transparent (fonsiz)", variable=self.transparent_var,
                        command=self.apply_style).grid(row=3, column=0, columnspan=2, sticky="w", pady=3)

        ttk.Label(f, text="Shrift o'lchami:").grid(row=4, column=0, sticky="w", pady=3)
        ttk.Spinbox(f, from_=10, to=72, width=6, textvariable=self.size_var,
                    command=self.apply_style).grid(row=4, column=1, sticky="e")
        self.size_var.trace_add("write", lambda *a: self.apply_style())

        ttk.Label(f, text="Subtitr turi:").grid(row=5, column=0, sticky="w", pady=3)
        cb = ttk.Combobox(f, values=list(MODES.keys()), textvariable=self.mode_var,
                          state="readonly", width=26)
        cb.grid(row=6, column=0, columnspan=2, sticky="we")
        cb.bind("<<ComboboxSelected>>", lambda e: setattr(self, "mode", MODES[self.mode_var.get()]))

        self.box_btn = ttk.Button(f, text="Tarjima joyini sozlash", command=self.toggle_edit)
        self.box_btn.grid(row=7, column=0, columnspan=2, sticky="we", pady=(12, 3))
        ttk.Button(f, text="Tarjima joyini standartga qaytarish", command=self.reset_box).grid(
            row=8, column=0, columnspan=2, sticky="we", pady=(0, 3))

        ttk.Button(f, text="Subtitr hududini qayta belgilash", command=self.reselect).grid(
            row=9, column=0, columnspan=2, sticky="we", pady=(8, 3))
        ttk.Button(f, text="Orqaga (tillar)", command=self.back).grid(
            row=10, column=0, columnspan=2, sticky="we")

    # ---------- Harakatlar ----------
    def swap(self):
        a, b = self.src_cb.get(), self.dst_cb.get()
        self.src_cb.set(b)
        self.dst_cb.set(a)

    def on_next(self):
        s, d = self.src_cb.get(), self.dst_cb.get()
        if s == d:
            messagebox.showwarning("Diqqat", "Ikki xil til tanlang.")
            return
        try:
            have = pytesseract.get_languages(config="")
        except Exception:
            messagebox.showerror(
                "Tesseract topilmadi",
                "Tesseract OCR o'rnatilmagan.\nUni o'rnating: github.com/UB-Mannheim/tesseract/wiki")
            return
        need = LANGS[s][1]
        if need not in have:
            messagebox.showerror(
                "Til paketi yo'q",
                f"Tesseract'da '{need}' til paketi yo'q.\nTesseract'ni qayta o'rnatib, shu tilni belgilang.")
            return
        self.src, self.dst = s, d
        self.root.withdraw()
        self.root.after(50, lambda: self.select_region(self.after_select))

    def after_select(self, region):
        if region is None:
            self.root.deiconify()
            if self.region is None:
                self.show_frame(self.setup_frame)
            return
        self.region = region
        self.ensure_overlay()
        self.start_worker()
        self.show_frame(self.settings_frame)
        self.root.deiconify()

    def reselect(self):
        self.stop_edit()
        if self.overlay:
            self.overlay.withdraw()
        self.root.withdraw()
        self.root.after(50, lambda: self.select_region(self.after_select))

    def back(self):
        self.stop_edit()
        self.stop_worker()
        if self.overlay:
            self.overlay.withdraw()
        self.region = None
        self.show_frame(self.setup_frame)

    # ---------- Hudud tanlash ----------
    def select_region(self, callback):
        sel = tk.Toplevel(self.root)
        sel.overrideredirect(True)
        sw = sel.winfo_screenwidth()
        sh = sel.winfo_screenheight()
        sel.geometry(f"{sw}x{sh}+0+0")
        sel.attributes("-topmost", True)
        try:
            sel.attributes("-alpha", 0.30)
        except Exception:
            pass
        sel.configure(bg="black")

        c = tk.Canvas(sel, bg="black", highlightthickness=0, cursor="crosshair")
        c.pack(fill="both", expand=True)
        c.create_text(
            sw // 2, 70,
            text="Subtitr chiqadigan joyni sichqoncha bilan belgilang (Esc - bekor qilish)",
            fill="white", font=("Segoe UI", 18, "bold")
        )
        st = {"x0": 0, "y0": 0, "rx0": 0, "ry0": 0, "rect": None}

        def press(e):
            st["x0"], st["y0"], st["rx0"], st["ry0"] = e.x, e.y, e.x_root, e.y_root
            st["rect"] = c.create_rectangle(e.x, e.y, e.x, e.y, outline="#00ff66", width=3)

        def drag(e):
            if st["rect"]:
                c.coords(st["rect"], st["x0"], st["y0"], e.x, e.y)

        def release(e):
            l, r = sorted((st["rx0"], e.x_root))
            t, b = sorted((st["ry0"], e.y_root))
            sel.destroy()
            if r - l < 20 or b - t < 10:
                callback(None)
            else:
                callback((l, t, r, b))

        def cancel(e=None):
            sel.destroy()
            callback(None)

        c.bind("<ButtonPress-1>", press)
        c.bind("<B1-Motion>", drag)
        c.bind("<ButtonRelease-1>", release)
        sel.bind("<Escape>", cancel)
        sel.update_idletasks()
        sel.focus_force()

    # ---------- Tarjima shakli (box) ----------
    def default_box(self):
        """Standart joy: subtitr hududining tepasi (joy bo'lmasa - pastida)."""
        l, t, r, b = self.region
        w = max(r - l, 300)
        try:
            size = int(self.size_var.get())
        except (tk.TclError, ValueError):
            size = 22
        h = max(size * 3 + 20, 80)
        x = l - (w - (r - l)) // 2
        y = t - h - 6
        if y < 0:
            y = b + 6
        return [x, y, w, h]

    def current_box(self):
        """Joriy shakl (x, y, w, h) - har doim ekran ichida bo'lishi kafolatlanadi."""
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if self.box:
            x, y, w, h = self.box
        elif self.region:
            x, y, w, h = self.default_box()
        else:
            return None
        w = max(BOX_MIN_W, min(w, sw))
        h = max(BOX_MIN_H, min(h, sh))
        x = max(0, min(x, sw - w))
        y = max(0, min(y, sh - h))
        return x, y, w, h

    def reset_box(self):
        self.stop_edit()
        self.box = None
        self.place_overlay()
        if self.last_text:
            self.show_text(self.last_text)

    def toggle_edit(self):
        if self.editor:
            self.stop_edit()
        else:
            self.start_edit()

    def start_edit(self):
        if self.editor or not self.region:
            return
        box = self.current_box()
        if not box:
            return
        x, y, w, h = box
        if self.overlay:
            self.overlay.withdraw()

        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        edge_bg, body_bg = "#00c853", "#1e3a5f"
        ed = tk.Toplevel(self.root)
        ed.overrideredirect(True)
        ed.attributes("-topmost", True)
        try:
            ed.attributes("-alpha", 0.78)
        except Exception:
            pass
        ed.configure(bg=edge_bg)
        ed.geometry(f"{w}x{h}+{x}+{y}")

        inner = tk.Frame(ed, bg=body_bg)
        inner.place(x=3, y=3, relwidth=1, relheight=1, width=-6, height=-6)
        lbl = tk.Label(inner, bg=body_bg, fg="white", font=("Segoe UI", 11, "bold"),
                       justify="center")
        lbl.place(relx=0.5, rely=0.5, anchor="center")
        self.editor = ed

        def refresh_label(e=None):
            ww, hh = ed.winfo_width(), ed.winfo_height()
            lbl.config(
                text=f"Tarjima shu yerda chiqadi\n"
                     f"Tortib ko'chiring · chetlaridan o'lchamini o'zgartiring\n{ww} × {hh}",
                wraplength=max(ww - 30, 40))

        ed.bind("<Configure>", refresh_label)
        refresh_label()

        M = 12  # chet zonasi qalinligi (px)
        cursors = {
            "": "fleur", "tl": "size_nw_se", "br": "size_nw_se",
            "tr": "size_ne_sw", "bl": "size_ne_sw",
            "l": "size_we", "r": "size_we", "t": "size_ns", "b": "size_ns",
        }
        st = {"zone": "", "px": 0, "py": 0, "geo": (0, 0, 0, 0)}

        def zone_at(ex, ey):
            lx = ex - ed.winfo_rootx()
            ly = ey - ed.winfo_rooty()
            ww, hh = ed.winfo_width(), ed.winfo_height()
            z = ""
            if ly < M:
                z += "t"
            elif ly > hh - M:
                z += "b"
            if lx < M:
                z += "l"
            elif lx > ww - M:
                z += "r"
            return z

        def set_cursor(c):
            for wdg in (ed, inner, lbl):
                try:
                    wdg.config(cursor=c)
                except tk.TclError:
                    pass

        def on_motion(e):
            set_cursor(cursors.get(zone_at(e.x_root, e.y_root), "fleur"))

        def on_press(e):
            st["zone"] = zone_at(e.x_root, e.y_root)
            st["px"], st["py"] = e.x_root, e.y_root
            st["geo"] = (ed.winfo_rootx(), ed.winfo_rooty(), ed.winfo_width(), ed.winfo_height())

        def on_drag(e):
            x0, y0, w0, h0 = st["geo"]
            dx, dy = e.x_root - st["px"], e.y_root - st["py"]
            z = st["zone"]
            if not z:  # ko'chirish
                nx = max(0, min(x0 + dx, sw - w0))
                ny = max(0, min(y0 + dy, sh - h0))
                ed.geometry(f"{w0}x{h0}+{nx}+{ny}")
                return
            nx, ny, nw, nh = x0, y0, w0, h0
            if "l" in z:
                nx, nw = x0 + dx, w0 - dx
            if "r" in z:
                nw = w0 + dx
            if "t" in z:
                ny, nh = y0 + dy, h0 - dy
            if "b" in z:
                nh = h0 + dy
            if nw < BOX_MIN_W:
                if "l" in z:
                    nx -= BOX_MIN_W - nw
                nw = BOX_MIN_W
            if nh < BOX_MIN_H:
                if "t" in z:
                    ny -= BOX_MIN_H - nh
                nh = BOX_MIN_H
            if nx < 0:
                nw += nx
                nx = 0
            if ny < 0:
                nh += ny
                ny = 0
            nw = max(BOX_MIN_W, min(nw, sw - nx))
            nh = max(BOX_MIN_H, min(nh, sh - ny))
            ed.geometry(f"{int(nw)}x{int(nh)}+{int(nx)}+{int(ny)}")

        # Toplevel'ga bog'langan hodisalar ichki vidjetlardan ham keladi
        ed.bind("<Motion>", on_motion)
        ed.bind("<ButtonPress-1>", on_press)
        ed.bind("<B1-Motion>", on_drag)

        self.box_btn.config(text="✔ Joyni saqlash")

    def stop_edit(self):
        ed = self.editor
        if not ed:
            return
        ed.update_idletasks()
        self.box = [ed.winfo_rootx(), ed.winfo_rooty(), ed.winfo_width(), ed.winfo_height()]
        ed.destroy()
        self.editor = None
        self.box_btn.config(text="Tarjima joyini sozlash")
        if self.overlay:
            self.place_overlay()
            if self.last_text:
                self.show_text(self.last_text)

    # ---------- Tarjima oynasi (overlay) ----------
    def ensure_overlay(self):
        if self.overlay is None:
            ov = tk.Toplevel(self.root)
            ov.overrideredirect(True)
            ov.attributes("-topmost", True)
            ov.attributes("-transparentcolor", KEY)
            self.label = tk.Label(ov, text="", justify="center", anchor="center")
            self.overlay = ov
            self.overlay.withdraw()
            self.keep_on_top()
        self.apply_style()

    def keep_on_top(self):
        if self.overlay and not self.editor and self.overlay.state() != "withdrawn":
            self.overlay.lift()
            self.overlay.attributes("-topmost", True)
        self.root.after(1000, self.keep_on_top)

    def apply_style(self):
        if not self.label:
            return
        try:
            int(self.size_var.get())
        except (tk.TclError, ValueError):
            return
        bg = KEY if self.transparent_var.get() else self.bg
        self.label.config(fg=self.fg, bg=bg)
        self.overlay.config(bg=bg)
        self.place_overlay()

    def place_overlay(self):
        """Overlay'ni shakl joyiga qo'yadi va matnni shakl ichiga sig'diradi."""
        if not self.overlay or self.editor:
            return
        box = self.current_box()
        if not box:
            return
        x, y, w, h = box
        self.overlay.geometry(f"{w}x{h}+{x}+{y}")
        self.label.place(x=BOX_PAD, y=BOX_PAD,
                         width=max(w - 2 * BOX_PAD, 10), height=max(h - 2 * BOX_PAD, 10))
        self.fit_text(w, h)

    def fit_text(self, w, h):
        """Matn shakldan chiqib ketmasligi uchun shriftni kerak bo'lsa kichraytiradi."""
        if not self.label.cget("text"):
            return
        try:
            size = int(self.size_var.get())
        except (tk.TclError, ValueError):
            size = 22
        avail_w = max(w - 2 * BOX_PAD, 20)
        avail_h = h - 2 * BOX_PAD
        self.label.config(wraplength=avail_w)
        while True:
            self.label.config(font=("Segoe UI", size, "bold"))
            self.label.update_idletasks()
            if self.label.winfo_reqheight() <= avail_h or size <= FONT_MIN:
                break
            size -= 1

    def show_text(self, text):
        self.last_text = text
        if not self.overlay or self.editor:
            return
        if not text:
            self.overlay.withdraw()
            return
        self.label.config(text=text)
        self.place_overlay()
        was_hidden = self.overlay.state() == "withdrawn"
        self.overlay.deiconify()
        self.overlay.lift()
        if was_hidden:
            exclude_from_capture(self.overlay)

    def poll(self):
        latest = None
        try:
            while True:
                latest = self.q.get_nowait()
        except queue.Empty:
            pass
        if latest is not None:
            self.show_text(latest)
        self.root.after(80, self.poll)

    # ---------- Ranglar ----------
    def pick_fg(self):
        c = colorchooser.askcolor(color=self.fg, title="Matn rangi")[1]
        if c:
            self.fg = c
            self.fg_btn.config(bg=c)
            self.apply_style()

    def pick_bg(self):
        c = colorchooser.askcolor(color=self.bg, title="Fon rangi")[1]
        if c:
            self.bg = c
            self.bg_btn.config(bg=c)
            self.transparent_var.set(False)
            self.apply_style()

    # ---------- Worker ----------
    def start_worker(self):
        self.stop_worker()
        self.worker = Worker(self, self.local_model)
        self.worker.start()

    def stop_worker(self):
        if self.worker:
            self.worker.stop_ev.set()
            self.worker = None

    def on_close(self):
        self.stop_edit()
        self.stop_worker()
        try:
            save_cfg({
                "src": self.src_cb.get(), "dst": self.dst_cb.get(),
                "fg": self.fg, "bg": self.bg,
                "transparent": self.transparent_var.get(),
                "size": int(self.size_var.get()),
                "mode": self.mode_var.get(),
                "box": self.box,
            })
        except Exception:
            pass
        self.root.destroy()


# ======================= ISHGA TUSHIRISH =======================
def main():
    root = tk.Tk()
    apply_window_icon(root)  # taskbar va oyna sarlavhasidagi logotip
    root.withdraw()          # asosiy oyna yuklash tugaguncha yashirin
    state = {"model": None, "app": None}

    def on_done():
        if state["model"] is None:
            root.destroy()
            return
        state["app"] = App(root, state["model"])

    splash = Splash(root, on_done)

    def work():
        try:
            load_heavy(splash.set_step)
            state["model"] = LocalNLLBTranslator(step_cb=splash.set_step)
            splash.finish()
        except Exception as e:
            splash.fail(e)

    threading.Thread(target=work, daemon=True).start()
    root.mainloop()


if __name__ == "__main__":
    main()
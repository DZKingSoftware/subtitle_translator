<p align="center">
  <img src="subtitle.jpg" alt="Subtitle Translator Logo" width="120" />
</p>

<h1 align="center">Subtitle Translator (Local AI)</h1>

<p align="center">
  Real-time on-screen subtitle translator for Windows powered by <strong>Tesseract OCR</strong> and a local <strong>NLLB-200 (CTranslate2)</strong> model.
</p>

---

## Features

- **Real-Time Screen OCR:** Captures a user-selected screen region and extracts subtitle text continuously.
- **Offline AI Translation:** Uses Meta's quantized NLLB-200 (`Tushe/nllb-200-600M-ct2-int8`) via `CTranslate2` (supports both CPU and CUDA GPU).
- **Supported Languages:** English, Russian (`Русский`), and Uzbek (`O'zbek`).
- **Customizable Overlay:** Adjust text color, background color, transparent mode, font size, and light/dark subtitle detection mode.
- **Smart OCR Noise Filtering:** Filters out visual artifacts and stabilizes rapidly changing frames before translating.

---

## Quick Start (Windows `.exe`)

1. **Install Tesseract OCR:**
   - Download and install [Tesseract OCR for Windows](https://github.com/UB-Mannheim/tesseract/wiki) to the default path (`C:\Program Files\Tesseract-OCR\tesseract.exe`).
   - During installation, make sure to select the required language packs (`eng`, `rus`, `uzb`).
2. **Download the Release:**
   - Go to the [**Releases**](../../releases) section and download the latest `.zip` archive.
   - Extract the entire folder and run `SubtitleTranslator.exe`.
3. **First Launch:**
   - An internet connection is required on the first run to download the local NLLB-200 model (~600 MB). Subsequent runs work completely offline.

---

## Run from Source

1. Clone this repository:
   ```bash
   git clone [https://github.com/DZKingSoftware/subtitle_translator.git](https://github.com/DZKingSoftware/subtitle_translator.git)
   cd subtitle_translator
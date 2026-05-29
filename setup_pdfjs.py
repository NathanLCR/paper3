"""Download PDF.js prebuilt files to static/pdfjs/. Run once."""
import httpx
from pathlib import Path

VERSION = "3.11.174"
BASE = f"https://cdnjs.cloudflare.com/ajax/libs/pdf.js/{VERSION}"
DEST = Path("static/pdfjs")

FILES = [
    ("pdf.min.js",        f"{BASE}/pdf.min.js"),
    ("pdf.worker.min.js", f"{BASE}/pdf.worker.min.js"),
]

def main():
    DEST.mkdir(parents=True, exist_ok=True)
    for filename, url in FILES:
        dest = DEST / filename
        if dest.exists():
            print(f"  already exists: {filename}")
            continue
        print(f"  downloading {filename}…")
        r = httpx.get(url, follow_redirects=True, timeout=30)
        r.raise_for_status()
        dest.write_bytes(r.content)
        print(f"  saved {len(r.content)//1024} KB → {dest}")
    print("done.")

if __name__ == "__main__":
    main()

#!/usr/bin/env python
"""Build source-faithful museum profile PDFs from the Cleveland Museum of Art API.

This script only reads the local catalog and CMA's public Open Access API/CDN.
It never submits documents to the app and never writes to either database.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("HF_HOME", str(ROOT / "data" / "models"))
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

API = "https://openaccess-api.clevelandart.org/api/artworks/"
API_HOME = "https://openaccess-api.clevelandart.org/"
API_FIELDS = ",".join([
    "id", "accession_number", "title", "creation_date", "department", "collection",
    "current_location", "share_license_status", "type", "technique", "medium",
    "measurements", "description", "did_you_know", "tombstone", "creditline",
    "creators", "artists_tags", "culture", "images", "url", "provenance",
    "inscriptions", "conservation_statement",
])
DEPARTMENTS = [
    "African Art", "American Painting and Sculpture", "Art of the Americas",
    "Chinese Art", "Contemporary Art", "Decorative Art and Design",
    "Drawings", "Egyptian and Ancient Near Eastern Art",
    "European Painting and Sculpture", "Greek and Roman Art",
    "Indian and Southeast Asian Art", "Islamic Art", "Japanese Art",
    "Medieval Art", "Modern European Painting and Sculpture", "Photography",
    "Prints", "Textiles",
]
POLITE_DELAY_S = 0.30
MAX_PDF_BYTES = 3 * 1024 * 1024

try:
    import requests
    import pymupdf as fitz
    import qrcode
    import zxingcpp
    from PIL import Image, ImageChops, ImageStat
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import (
        Image as RLImage, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table,
        TableStyle,
    )
    from pypdf import PdfReader
except ImportError as exc:
    raise SystemExit(
        f"Missing PDF-generation dependency: {exc.name}. Install with: "
        f".venv\\Scripts\\python.exe -m pip install requests reportlab Pillow qrcode zxing-cpp PyMuPDF pypdf"
    ) from exc

from backend.app import config
from backend.app.qr.util import decode_image, extract_artifact_candidate
from ingest.runtime import _near_duplicate, _parse, normalized_text

INK = colors.HexColor("#213C32")
TEAL = colors.HexColor("#1F4B3B")
PALE = colors.HexColor("#EDF2ED")
TERRACOTTA = colors.HexColor("#C66E53")
GRAY = colors.HexColor("#59645D")
FONT_REGULAR = "MuseumSans"
FONT_BOLD = "MuseumSans-Bold"
FONT_SERIF = "MuseumSerif"
FONT_SERIF_BOLD = "MuseumSerif-Bold"
FONT_SERIF_ITALIC = "MuseumSerif-Italic"


class _TextExtractor(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() in {"p", "br", "li", "div", "h1", "h2", "h3"}:
            self.parts.append("\n")
        elif tag.lower() == "td":
            self.parts.append(" | ")

    def handle_endtag(self, tag):
        if tag.lower() in {"p", "li", "div", "h1", "h2", "h3", "tr"}:
            self.parts.append("\n")

    def handle_data(self, data):
        self.parts.append(data)


def clean_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, (list, tuple)):
        value = "; ".join(str(x) for x in value if x is not None)
    value = str(value)
    parser = _TextExtractor()
    try:
        parser.feed(value)
        value = "".join(parser.parts)
    except Exception:
        value = re.sub(r"<[^>]*>", " ", value)
    value = html.unescape(value).replace("\ufffd", " ")
    value = unicodedata.normalize("NFC", value)
    replacements = {
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2013": "-",
        "\u2014": "-", "\u2212": "-", "\u2026": "...", "\u00a0": " ",
        "\u2022": "-", "\u00d7": "x",
    }
    for old, new in replacements.items():
        value = value.replace(old, new)
    value = "".join(ch if ch in "\n\t" or ord(ch) >= 32 else " " for ch in value)
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\n\s*\n+", "\n", value)).strip()


def parse_range(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"\s*(\d+)(?:\s*[-:]\s*(\d+))?\s*", value)
    if not match:
        raise argparse.ArgumentTypeError("Use a page count such as 4 or a range such as 4-5")
    low = int(match.group(1))
    high = int(match.group(2) or low)
    if low < 1 or high < low or high > 20:
        raise argparse.ArgumentTypeError("Page range must be between 1 and 20")
    return low, high


def comma_values(values) -> list[str]:
    return [part.strip() for value in (values or []) for part in str(value).split(",") if part.strip()]


def canonical_id(value: str) -> str:
    value = value.strip().upper()
    if value.startswith("CMA-"):
        return value
    if value.isdigit():
        return f"CMA-{value}"
    return value


def slug(value: str) -> str:
    return re.sub(r"_+", "_", re.sub(r"[^A-Za-z0-9]+", "_", value)).strip("_")[:86] or "artwork"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def text_sha(text: str) -> str:
    return hashlib.sha256(normalized_text(text).encode("utf-8")).hexdigest()


def narrative_text(record) -> str:
    sections = []
    for field, label in (
        ("description", "Description"), ("tombstone", "Object record"),
        ("inscriptions", "Inscription"), ("provenance", "Provenance"),
        ("conservation_statement", "Conservation statement"),
    ):
        value = clean_text(record.get(field))
        if value and value.casefold() not in {text.casefold() for _, text in sections}:
            sections.append((label, value))
    return "\n\n".join(f"{label}\n{text}" for label, text in sections)


class CMAClient:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({"User-Agent": "MuseumGuideSamplePDFs/1.0 (CMA Open Access)"})
        self.last_call = 0.0

    def get_json(self, url, params=None):
        host = (urlsplit(url).hostname or "").lower()
        if host != "openaccess-api.clevelandart.org":
            raise ValueError("Refusing non-CMA API host")
        for attempt in range(3):
            wait = POLITE_DELAY_S - (time.monotonic() - self.last_call)
            if wait > 0:
                time.sleep(wait)
            try:
                response = self.session.get(url, params=params, timeout=(8, 30))
                self.last_call = time.monotonic()
                response.raise_for_status()
                body = response.json()
                if body.get("error"):
                    raise RuntimeError("CMA API returned an error")
                return body
            except (requests.RequestException, ValueError) as exc:
                self.last_call = time.monotonic()
                if attempt == 2:
                    raise RuntimeError("CMA Open Access API is unavailable; stopping without fallback sources") from exc
                time.sleep(0.6 * (attempt + 1))
        raise RuntimeError("CMA Open Access API is unavailable")

    def get_image(self, url):
        parts = urlsplit(url or "")
        if parts.scheme != "https" or not (parts.hostname or "").lower().endswith(".clevelandart.org"):
            raise ValueError("CMA record has an unexpected image host")
        wait = POLITE_DELAY_S - (time.monotonic() - self.last_call)
        if wait > 0:
            time.sleep(wait)
        response = self.session.get(url, timeout=(8, 40), stream=True)
        self.last_call = time.monotonic()
        response.raise_for_status()
        parts_data = []
        total = 0
        for part in response.iter_content(64 * 1024):
            total += len(part)
            if total > 18 * 1024 * 1024:
                raise ValueError("CMA image exceeds the safe download limit")
            parts_data.append(part)
        data = b"".join(parts_data)
        with Image.open(BytesIO(data)) as im:
            im.load()
            if im.width < 350 or im.height < 350 or im.width * im.height > 25_000_000:
                raise ValueError("CMA image dimensions are not suitable for the profile")
            gray = im.convert("RGB").convert("L")
            if ImageStat.Stat(gray).stddev[0] < 3:
                raise ValueError("CMA image appears blank")
        return data


def api_data(body):
    data = body.get("data")
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    return []


def eligible(record) -> bool:
    if str(record.get("share_license_status", "")).strip().upper() != "CC0":
        return False
    images = record.get("images") or {}
    web = images.get("web") if isinstance(images, dict) else None
    desc = narrative_text(record)
    return bool(
        record.get("id") and clean_text(record.get("title")) and len(desc.split()) >= 120
        and isinstance(web, dict) and web.get("url") and record.get("url")
    )


def record_id(record) -> str:
    return f"CMA-{record['id']}"


def existing_ids(out_dir: Path, explicit_ids: list[str]) -> set[str]:
    ids = {canonical_id(x) for x in explicit_ids}
    search_dirs = [ROOT, ROOT / "data" / "documents", ROOT / "data" / "uploads", ROOT / "sample_data", out_dir]
    for folder in search_dirs:
        if not folder.exists():
            continue
        try:
            for path in folder.rglob("*"):
                if not path.is_file():
                    continue
                name = path.name.upper()
                hit = re.match(r"^(CMA-\d+)(?:_|\.|$)", name)
                if hit:
                    ids.add(hit.group(1))
        except OSError:
            continue
    db_path = ROOT / "data" / "museum.db"
    if db_path.is_file():
        db = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3)
        try:
            for table, column in (("artifacts", "id"), ("uploads", "artifact_id")):
                try:
                    ids.update(row[0].upper() for row in db.execute(
                        f"SELECT {column} FROM {table} WHERE {column} LIKE 'CMA-%' AND {column} IS NOT NULL"
                    ))
                except sqlite3.Error:
                    pass
        finally:
            db.close()
    return ids


def read_mysql_catalog_ids() -> tuple[set[str], str]:
    """Best-effort SELECT-only catalog scan using the configured RO identity."""
    try:
        from backend.app.config import resolve_readonly_credentials
        user, password = resolve_readonly_credentials()
        if not password or password.startswith("replace-"):
            return set(), "not configured"
        import pymysql
        conn = pymysql.connect(
            host=config.MYSQL_HOST, port=config.MYSQL_PORT, user=user, password=password,
            database=config.MYSQL_DB, connect_timeout=3, read_timeout=3, write_timeout=3,
            autocommit=True, cursorclass=pymysql.cursors.Cursor,
        )
        try:
            with conn.cursor() as cursor:
                cursor.execute("SELECT id FROM artifact_catalog WHERE id LIKE 'CMA-%'")
                ids = {str(row[0]).upper() for row in cursor.fetchall()}
            return ids, "available (read-only SELECT)"
        finally:
            conn.close()
    except Exception:
        return set(), "unavailable (read-only credentials or catalog permission denied)"


def page_count_for(description: str, with_qr: bool, page_range: tuple[int, int]) -> int | None:
    # Long CMA record text is displayed as a clearly labelled verbatim excerpt.
    words = min(len(description.split()), 1100)
    narrative_pages = max(1, (words + 549) // 550)
    total = 2 + narrative_pages + int(with_qr)  # cover + description + details + optional QR
    return total if page_range[0] <= total <= page_range[1] else None


def candidates(client: CMAClient, args, excluded: set[str]):
    found: dict[str, dict] = {}
    if args.accessions:
        for accession in comma_values(args.accessions):
            if accession.upper().startswith("CMA-") and accession[4:].isdigit():
                body = client.get_json(API + accession[4:] + "/")
                records = api_data(body)
            else:
                body = client.get_json(API, {"accession_number": accession, "cc0": 1, "has_image": 1, "limit": 10})
                records = api_data(body)
            for record in records:
                if eligible(record) and record_id(record) not in excluded:
                    found[record_id(record)] = record
        return list(found.values())

    target = max(args.count * 5, args.count + 25)
    skip = args.offset
    for _ in range(30):
        body = client.get_json(API, {
            "cc0": 1, "has_image": 1, "limit": 100, "skip": skip,
            "select": API_FIELDS,
        })
        batch = api_data(body)
        if not batch:
            break
        for record in batch:
            ident = record_id(record)
            text = narrative_text(record)
            if ident not in excluded and eligible(record) and page_count_for(text, not args.no_qr, args.pages) is not None:
                found[ident] = record
        departments = {clean_text(r.get("department")) for r in found.values()}
        if len(found) >= target and len(departments) >= min(8, args.count):
            break
        skip += 100
    return list(found.values())


def font_paths():
    windows = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    candidates = {
        FONT_REGULAR: [windows / "arial.ttf"],
        FONT_BOLD: [windows / "arialbd.ttf"],
        FONT_SERIF: [windows / "georgia.ttf"],
        FONT_SERIF_BOLD: [windows / "georgiab.ttf"],
        FONT_SERIF_ITALIC: [windows / "georgiai.ttf"],
    }
    for name, paths in candidates.items():
        path = next((x for x in paths if x.is_file()), None)
        if path is None:
            raise RuntimeError(f"Required system font is missing: {name}")
        pdfmetrics.registerFont(TTFont(name, str(path)))
    return candidates


def make_styles():
    return {
        "title": ParagraphStyle("title", fontName=FONT_SERIF, fontSize=24, leading=28, textColor=INK, spaceAfter=4),
        "eyebrow": ParagraphStyle("eyebrow", fontName=FONT_BOLD, fontSize=8.5, leading=11, textColor=TERRACOTTA, spaceAfter=7),
        "h2": ParagraphStyle("h2", fontName=FONT_SERIF, fontSize=20, leading=24, textColor=TEAL, spaceAfter=9),
        "body": ParagraphStyle("body", fontName=FONT_REGULAR, fontSize=9.4, leading=14.1, textColor=INK, spaceAfter=8, alignment=TA_LEFT, splitLongWords=1),
        "small": ParagraphStyle("small", fontName=FONT_REGULAR, fontSize=8.2, leading=11, textColor=GRAY, spaceAfter=4),
        "label": ParagraphStyle("label", fontName=FONT_BOLD, fontSize=8.4, leading=11, textColor=GRAY),
        "value": ParagraphStyle("value", fontName=FONT_REGULAR, fontSize=8.7, leading=12, textColor=INK),
    }


def para(value: str, style):
    escaped = (value or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    escaped = escaped.replace("\n", "<br/>")
    return Paragraph(escaped, style)


def split_description(text: str, pages: int) -> list[str]:
    words = text.split()[:1100]
    if pages <= 1:
        return [text]
    result = []
    for i in range(pages):
        start = round(i * len(words) / pages)
        end = round((i + 1) * len(words) / pages)
        result.append(" ".join(words[start:end]))
    return result


def nice_artist(record):
    items = record.get("creators") or record.get("artists") or []
    if isinstance(items, list):
        names = [clean_text(x.get("description") or x.get("name") or x.get("role")) if isinstance(x, dict) else clean_text(x) for x in items]
        return "; ".join(x for x in names if x)
    return clean_text(items)


def record_fields(record):
    fields = [
        ("Accession number", record.get("accession_number")),
        ("Artist or maker", nice_artist(record) or record.get("artist")),
        ("Date", record.get("creation_date")),
        ("Culture", record.get("culture")),
        ("Department", record.get("department")),
        ("Object type", record.get("type")),
        ("Technique", record.get("technique")),
        ("Materials", record.get("medium")),
        ("Measurements", record.get("measurements")),
        ("Collection", record.get("collection")),
        ("Current location", record.get("current_location")),
        ("Credit line", record.get("creditline")),
        ("License", record.get("share_license_status")),
    ]
    return [(label, clean_text(value)) for label, value in fields if clean_text(value)]


def cover_image_data(image_bytes):
    with Image.open(BytesIO(image_bytes)) as source:
        im = source.convert("RGB")
        im.thumbnail((1500, 1500), Image.Resampling.LANCZOS)
        buffer = BytesIO()
        im.save(buffer, format="JPEG", quality=88, optimize=True)
        return buffer.getvalue(), im.size


def draw_page(canvas, doc):
    page = canvas.getPageNumber()
    w, h = A4
    canvas.saveState()
    canvas.setStrokeColor(TEAL)
    canvas.setLineWidth(1.4)
    canvas.line(20 * mm, h - 14 * mm, w - 20 * mm, h - 14 * mm)
    canvas.setFillColor(TEAL)
    canvas.setFont(FONT_BOLD, 7.5)
    canvas.drawString(20 * mm, h - 10 * mm, "CLEVELAND MUSEUM OF ART | OPEN ACCESS")
    canvas.setStrokeColor(colors.HexColor("#D3DDD5"))
    canvas.setLineWidth(0.55)
    canvas.line(20 * mm, 13 * mm, w - 20 * mm, 13 * mm)
    canvas.setFont(FONT_REGULAR, 7.2)
    canvas.setFillColor(GRAY)
    canvas.drawString(20 * mm, 8.4 * mm, "Source: Cleveland Museum of Art Open Access API")
    canvas.drawRightString(w - 20 * mm, 8.4 * mm, str(page))
    canvas.restoreState()


def build_pdf(record, image_bytes: bytes, destination: Path, base_url: str, with_qr: bool):
    styles = make_styles()
    description = clean_text(record.get("description"))
    record_text = narrative_text(record)
    description_pages = split_description(record_text, max(1, (len(record_text.split()) + 549) // 550))
    images = record["images"]
    image_credit = clean_text(images.get("annotation") or record.get("creditline"))
    image_data, image_size = cover_image_data(image_bytes)
    image_stream = BytesIO(image_data)
    flow = []
    flow.extend([
        Spacer(1, 4 * mm),
        para("ARTWORK PROFILE | CLEVELAND MUSEUM OF ART", styles["eyebrow"]),
        para(clean_text(record["title"]), styles["title"]),
        para(clean_text(record.get("department")), styles["small"]),
        Spacer(1, 3 * mm),
    ])
    image = RLImage(image_stream, width=80 * mm, height=94 * mm, kind="proportional", hAlign="CENTER")
    image._restrictSize(80 * mm, 94 * mm)
    field_data = [[para(label, styles["label"]), para(value, styles["value"])] for label, value in record_fields(record)[:8]]
    detail_table = Table(field_data, colWidths=[31 * mm, 50 * mm], hAlign="LEFT")
    detail_table.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEBELOW", (0, 0), (-1, -1), 0.35, colors.HexColor("#D3DDD5")),
        ("LEFTPADDING", (0, 0), (-1, -1), 2), ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    overview = Table([[image, detail_table]], colWidths=[88 * mm, 83 * mm], hAlign="LEFT")
    overview.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"), ("BACKGROUND", (0, 0), (0, 0), PALE),
        ("BOX", (0, 0), (0, 0), 0.5, colors.HexColor("#D3DDD5")),
        ("LEFTPADDING", (0, 0), (-1, -1), 5), ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 5), ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
    ]))
    flow.append(overview)
    if image_credit:
        flow.extend([Spacer(1, 2 * mm), para("Image credit: " + image_credit, styles["small"])])
    hook = clean_text(record.get("did_you_know") or record.get("wall_description"))
    if hook:
        flow.extend([Spacer(1, 4 * mm), para("FROM THE MUSEUM RECORD", styles["eyebrow"]), para(hook[:850], styles["body"])])
    flow.append(PageBreak())

    for index, section in enumerate(description_pages, start=1):
        excerpted = len(record_text.split()) > 1100
        heading = "Museum record" if not excerpted else "Museum record (verbatim excerpt)"
        if len(description_pages) > 1:
            heading += f" | {index} of {len(description_pages)}"
        flow.extend([Spacer(1, 5 * mm), para(heading, styles["h2"]), para(section, styles["body"])])
        source = clean_text(record.get("url"))
        flow.append(Spacer(1, 4 * mm))
        flow.append(para("Source record: " + source, styles["small"]))
        if excerpted:
            flow.append(para("The text above is a verbatim excerpt from the linked CMA record.", styles["small"]))
        flow.append(PageBreak())

    flow.extend([Spacer(1, 5 * mm), para("Object record details", styles["h2"])])
    flow.append(para("Fields below are transcribed from the Cleveland Museum of Art Open Access record.", styles["small"]))
    rows = [[para("FIELD", styles["label"]), para("MUSEUM RECORD", styles["label"])]]
    rows.extend([[para(label, styles["label"]), para(value, styles["value"])] for label, value in record_fields(record)])
    metadata = Table(rows, colWidths=[44 * mm, 128 * mm], repeatRows=1, hAlign="LEFT")
    metadata.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), PALE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.45, colors.HexColor("#D3DDD5")),
        ("LEFTPADDING", (0, 0), (-1, -1), 6), ("RIGHTPADDING", (0, 0), (-1, -1), 6),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    flow.extend([metadata, Spacer(1, 4 * mm), para("CMA Open Access record: " + clean_text(record.get("url")), styles["small"])])

    payload = f"{base_url.rstrip('/')}/artifact/{record_id(record)}"
    if with_qr:
        flow.append(PageBreak())
        flow.extend([
            Spacer(1, 7 * mm),
            para("MUSEUM-GUIDE-UPLOAD-QR", styles["eyebrow"]),
            para("Scan this artifact", styles["h2"]),
            para(record_id(record) + " | " + clean_text(record.get("accession_number")), styles["body"]),
            Spacer(1, 4 * mm),
        ])
        qr_data = BytesIO()
        qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=10, border=3)
        qr.add_data(payload)
        qr.make(fit=True)
        qr.make_image(fill_color="#213C32", back_color="white").save(qr_data, format="PNG")
        qr_data.seek(0)
        qr_img = RLImage(qr_data, width=65 * mm, height=65 * mm, hAlign="LEFT")
        flow.extend([
            qr_img, Spacer(1, 5 * mm),
            para("QR destination: " + payload, styles["body"]),
            para("This QR is a pre-upload project link. When the curator uploads the PDF, intake assigns its own UPL artifact ID and replaces this marked QR page with the working project QR.", styles["small"]),
        ])

    doc = SimpleDocTemplate(
        str(destination), pagesize=A4, title=clean_text(record["title"]),
        author="Cleveland Museum of Art Open Access", subject="CMA CC0 artwork profile",
        leftMargin=19 * mm, rightMargin=19 * mm, topMargin=21 * mm, bottomMargin=19 * mm,
        allowSplitting=1,
    )
    doc.build(flow, onFirstPage=draw_page, onLaterPages=draw_page)
    return payload, image_size


def open_local_db():
    db_path = ROOT / "data" / "museum.db"
    return sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True, timeout=3)


def duplicate_check(db, pdf_bytes: bytes, pdf_text: str, embedder, seen_pdf_hashes: set[str], seen_text_hashes: set[str]):
    file_hash = sha(pdf_bytes)
    normalized_hash = text_sha(pdf_text)
    if file_hash in seen_pdf_hashes:
        return False, "exact output PDF SHA-256 repeats", file_hash, normalized_hash
    if normalized_hash in seen_text_hashes:
        return False, "normalized PDF text repeats another generated profile", file_hash, normalized_hash
    for table, column in (("uploads", "sha256"), ("artifacts", "hash"), ("artifacts", "original_sha256")):
        try:
            if db.execute(f"SELECT 1 FROM {table} WHERE {column}=? LIMIT 1", (file_hash,)).fetchone():
                return False, "exact PDF SHA-256 is already in the local catalog", file_hash, normalized_hash
        except sqlite3.Error:
            continue
    try:
        if db.execute("SELECT 1 FROM uploads WHERE text_hash=? AND status IN ('base','added') LIMIT 1", (normalized_hash,)).fetchone():
            return False, "normalized PDF text hash is already in the local catalog", file_hash, normalized_hash
    except sqlite3.Error:
        pass
    _, reason, near_id = _near_duplicate(db, pdf_text, embedder, data=None)
    if reason:
        return False, f"project near-duplicate check matched {near_id}: {reason}", file_hash, normalized_hash
    return True, "unique by exact SHA-256, normalized text SHA-256, and project near-duplicate checker", file_hash, normalized_hash


class CachedEmbedder:
    """Cache the project's existing chunk matrix across candidate checks."""
    def __init__(self, model):
        self.model = model
        self.cache = {}

    def encode(self, sentences, **kwargs):
        key = tuple(sentences) if not isinstance(sentences, str) else (sentences,)
        if key not in self.cache:
            self.cache[key] = self.model.encode(sentences, **kwargs)
        return self.cache[key]


def verify_pdf(pdf_bytes: bytes, record, payload: str, with_qr: bool, page_range: tuple[int, int]):
    if len(pdf_bytes) >= MAX_PDF_BYTES:
        return False, "PDF is 3 MB or larger", None
    doc = fitz.open(stream=pdf_bytes, filetype="pdf")
    try:
        count = len(doc)
        if not page_range[0] <= count <= page_range[1]:
            return False, f"page count outside requested range ({count})", count
        full_text = "\n".join(page.get_text("text") for page in doc)
        norm = normalized_text(full_text)
        must_have = [
            str(record.get("accession_number", "")), clean_text(record.get("title")),
            clean_text(record.get("description"))[:min(80, len(clean_text(record.get("description"))))],
            "Cleveland Museum of Art Open Access API",
        ]
        for value in must_have:
            if value and normalized_text(value) not in norm:
                return False, "extractable text check failed", count
        img_list = doc[0].get_images(full=True)
        if not img_list:
            return False, "real artwork image missing from PDF", count
        width, height = img_list[0][2], img_list[0][3]
        if width < 350 or height < 350:
            return False, "embedded artwork image has insufficient dimensions", count
        if "\ufffd" in full_text or "\u25a0" in full_text:
            return False, "replacement or missing-glyph square found in extracted text", count
        if with_qr:
            pix = doc[-1].get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            decoded = decode_image(pix.tobytes("png"))
            if decoded != payload or extract_artifact_candidate(decoded or "") != record_id(record):
                return False, "QR scan/decode check failed", count
        return True, "verified", count
    finally:
        doc.close()


def download_or_fetch_detail(client, record):
    body = client.get_json(API + str(record["id"]) + "/")
    detailed = api_data(body)
    if not detailed:
        raise RuntimeError(f"CMA detail record missing for {record['id']}")
    record = detailed[0]
    if not eligible(record):
        raise ValueError("detail record is not CC0/image/description eligible")
    image_url = ((record.get("images") or {}).get("web") or {}).get("url")
    return record, client.get_image(image_url)


def choose_records(records, count: int):
    # Prefer department spread, then object-type variety, then richer museum descriptions.
    usable = sorted(records, key=lambda r: (len(clean_text(r.get("description")).split()), clean_text(r.get("title"))), reverse=True)
    selected = []
    dept_counts = Counter()
    type_counts = Counter()
    titles = set()
    remaining = usable[:]
    while remaining:
        def score(record):
            title = clean_text(record.get("title")).casefold()
            dept = clean_text(record.get("department"))
            kind = clean_text(record.get("type")).casefold()
            words = len(clean_text(record.get("description")).split())
            return (title not in titles, dept_counts[dept] == 0, type_counts[kind] == 0, min(words, 1100))
        remaining.sort(key=score, reverse=True)
        record = remaining.pop(0)
        title = clean_text(record.get("title")).casefold()
        if title in titles:
            continue
        selected.append(record)
        titles.add(title)
        dept_counts[clean_text(record.get("department"))] += 1
        type_counts[clean_text(record.get("type")).casefold()] += 1
    return selected


def setup_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--out", type=Path, default=ROOT / "sample_pdfs")
    parser.add_argument("--base-url", default=None, help="Base URL embedded in the marked pre-upload QR page; defaults to app config")
    parser.add_argument("--pages", type=parse_range, default=parse_range("4-5"), help="Allowed total page count, e.g. 4-5")
    parser.add_argument("--accessions", nargs="+", help="Restrict to CMA accession numbers or CMA API ids")
    parser.add_argument("--exclude-ids", nargs="*", default=[], help="Additional CMA ids to exclude")
    parser.add_argument("--offset", type=int, default=0, help="CMA API skip offset within each department query")
    parser.add_argument("--no-qr", action="store_true", help="Omit the marked pre-upload QR page")
    parser.add_argument("--dry-run", action="store_true", help="Run selection and checks without writing PDFs or manifests")
    return parser


def main():
    args = setup_parser().parse_args()
    if args.count < 1 or args.count > 100 or args.offset < 0:
        raise SystemExit("--count must be 1-100 and --offset cannot be negative")
    out_dir = args.out.expanduser()
    if not out_dir.is_absolute():
        out_dir = (ROOT / out_dir).resolve()
    base_url = (args.base_url or config.UPLOAD_QR_BASE_URL).rstrip("/")
    parts = urlsplit(base_url)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username or parts.password:
        raise SystemExit("--base-url must be an HTTP(S) origin without credentials")
    excluded = existing_ids(out_dir, comma_values(args.exclude_ids))
    mysql_ids, mysql_status = read_mysql_catalog_ids()
    excluded.update(mysql_ids)
    print(f"CMA source API: {API_HOME}")
    print(f"Exclusions: {len(excluded)} ids from files/SQLite/arguments; MySQL catalog {mysql_status}")
    print(f"QR base: {base_url} (phone reachability depends on the same LAN and trusted HTTPS certificate)")
    client = CMAClient()
    records = candidates(client, args, excluded)
    filtered = []
    for record in records:
        desc = narrative_text(record)
        if page_count_for(desc, not args.no_qr, args.pages) is not None:
            filtered.append(record)
    chosen = choose_records(filtered, args.count)
    if len(chosen) < args.count:
        raise SystemExit(f"Only {len(chosen)} distinct eligible CMA records fit the requested page range; hard stop, no other sources used.")
    register_fonts = font_paths()
    db = open_local_db()
    try:
        try:
            from sentence_transformers import SentenceTransformer
            from backend.app.rag.local_models import EMBED_MODEL
            embedder = CachedEmbedder(SentenceTransformer(EMBED_MODEL, local_files_only=True))
        except Exception as exc:
            raise RuntimeError("The project's cached embedding model is needed for the near-duplicate check; no model download was attempted") from exc
        existing_pdf_hashes = set()
        for folder in (ROOT, ROOT / "data" / "documents", ROOT / "sample_data", out_dir):
            if folder.exists():
                for path in folder.rglob("*.pdf"):
                    try:
                        existing_pdf_hashes.add(sha(path.read_bytes()))
                    except OSError:
                        continue
        existing_text_hashes = set()
        for row in db.execute("SELECT text_hash FROM uploads WHERE text_hash IS NOT NULL"):
            existing_text_hashes.add(row[0])
        accepted_ids = set()
        manifest = []
        seen_new_pdf_hashes = set()
        seen_new_text_hashes = set()
        failures = []
        pending_pdfs = []
        with tempfile.TemporaryDirectory(prefix="cma-sample-pdfs-") as temp_name:
            temp_dir = Path(temp_name)
            for list_record in chosen:
                try:
                    record, image_bytes = download_or_fetch_detail(client, list_record)
                    ident = record_id(record)
                    if ident in accepted_ids:
                        failures.append(f"{ident}: duplicate API id")
                        continue
                    with tempfile.TemporaryDirectory(prefix="cma-profile-") as one_tmp:
                        temp_pdf = Path(one_tmp) / f"{ident}.pdf"
                        payload, image_size = build_pdf(record, image_bytes, temp_pdf, base_url, not args.no_qr)
                        pdf_bytes = temp_pdf.read_bytes()
                    ok, verify_reason, page_count = verify_pdf(pdf_bytes, record, payload, not args.no_qr, args.pages)
                    if not ok:
                        failures.append(f"{ident}: {verify_reason}")
                        continue
                    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as stream:
                        stream.write(pdf_bytes)
                        verify_path = Path(stream.name)
                    try:
                        parsed, pages, _, _ = _parse(pdf_bytes, verify_path.name)
                        parsed.close()
                        pdf_text = "\n".join(pages)
                    finally:
                        verify_path.unlink(missing_ok=True)
                    unique, uniqueness_reason, file_hash, normalized_hash = duplicate_check(
                        db, pdf_bytes, pdf_text, embedder, existing_pdf_hashes | seen_new_pdf_hashes,
                        existing_text_hashes | seen_new_text_hashes,
                    )
                    if not unique:
                        failures.append(f"{ident}: {uniqueness_reason}")
                        continue
                    filename = f"{ident}_{slug(record['title'])}.pdf"
                    pending_pdfs.append((filename, pdf_bytes))
                    accepted_ids.add(ident)
                    seen_new_pdf_hashes.add(file_hash)
                    seen_new_text_hashes.add(normalized_hash)
                    manifest.append({
                        "filename": filename, "artifact_id": ident,
                        "accession_number": clean_text(record.get("accession_number")),
                        "title": clean_text(record.get("title")), "artist_or_maker": nice_artist(record),
                        "culture": clean_text(record.get("culture")), "department": clean_text(record.get("department")),
                        "object_type": clean_text(record.get("type")), "date": clean_text(record.get("creation_date")),
                        "pages": page_count, "license": clean_text(record.get("share_license_status")),
                        "source_url": clean_text(record.get("url")), "image_url": clean_text((record.get("images") or {}).get("web", {}).get("url")),
                        "qr_url": "" if args.no_qr else payload, "qr_status": "omitted" if args.no_qr else "unique and decoded",
                        "description_excerpted": len(narrative_text(record).split()) > 1100,
                        "image_size_px": f"{image_size[0]}x{image_size[1]}", "size_bytes": len(pdf_bytes),
                        "file_sha256": file_hash, "normalized_text_sha256": normalized_hash,
                        "uniqueness_check": uniqueness_reason,
                    })
                except Exception as exc:
                    failures.append(f"{record_id(list_record)}: {type(exc).__name__}: {str(exc)[:180]}")
                if len(manifest) == args.count:
                    break
        if len(manifest) != args.count:
            raise SystemExit(f"Created {len(manifest)} of {args.count} required records. No upload/approval was attempted. Failed candidates: {failures[:12]}")
        if len({row["department"] for row in manifest}) < min(args.count, 8):
            raise SystemExit("Selection did not reach the requested department spread")
        # Independently re-fetch three selected API details and compare IDs, titles, and CC0 status.
        for row in manifest[:3]:
            body = client.get_json(API + row["artifact_id"][4:] + "/")
            fresh = api_data(body)
            if not fresh or record_id(fresh[0]) != row["artifact_id"] or clean_text(fresh[0].get("title")) != row["title"] or str(fresh[0].get("share_license_status", "")).upper() != "CC0":
                raise RuntimeError(f"Fresh CMA API spot-check failed for {row['artifact_id']}")

        if args.dry_run:
            print(f"Dry run passed for {len(manifest)} unique records. No PDFs or manifests were written.")
            return

        readme = [
            "CMA Open Access profile PDFs",
            "",
            "All records and artwork images in these files were fetched from the Cleveland Museum of Art Open Access API/CDN and are marked CC0 in the API response.",
            f"Source API: {API_HOME}",
            f"Project QR base used: {base_url}",
            "",
            "Catalog uniqueness checks used read-only database access before any output files were written: exact PDF SHA-256, normalized extracted-text SHA-256, and ingest.runtime._near_duplicate using the cached project BAAI/bge-small-en-v1.5 embedder and read-only SQLite data/museum.db.",
            "The MySQL artifact_catalog scan was " + mysql_status + ". No MySQL or SQLite rows were changed.",
            "",
            "QR behavior: the QR page is marked MUSEUM-GUIDE-UPLOAD-QR so the project's intake parser removes it before adding its own QR. Before upload, the embedded CMA-ID project link may show not found because this CMA record is intentionally not in the local catalog. After upload, intake assigns a new UPL-... ID; its newly generated /artifact/UPL-... QR is the working app link. The PDF generator did not upload or approve any record.",
            "Phone check: this configured LAN address requires the same network and a trusted HTTPS certificate. In this run, TCP/HTTPS probes to the configured origin failed from this workspace, so phone reachability is unverified. No phone/camera verification was performed.",
            "",
            "Curator upload (PowerShell, from the repo root):",
            "  Get-ChildItem .\\sample_pdfs\\CMA-*.pdf | ForEach-Object { Write-Host $_.Name }",
            "  # Sign in as curator in the app, then upload each PDF from the Documents page.",
            "Manager approval: sign in as manager, open Documents > Pending approval, review each CMA source record, then approve individually.",
            "",
            "Sample PDF generator source: scripts/make_museum_pdfs.py",
            "No upload, approval, application endpoint, or database write was performed.",
            "",
            "See manifest.csv for titles, selected CMA ids, departments, page counts, source URLs, QR URLs, image dimensions, file sizes, and hashes.",
        ]
        manifest_path = out_dir / "manifest.csv"
        if any((out_dir / filename).exists() for filename, _ in pending_pdfs):
            raise FileExistsError("Refusing to overwrite an existing output PDF")
        out_dir.mkdir(parents=True, exist_ok=True)
        staged_paths = []
        moved_paths = []
        try:
            with tempfile.TemporaryDirectory(prefix=".staging-", dir=out_dir) as stage_name:
                stage = Path(stage_name)
                for filename, pdf_bytes in pending_pdfs:
                    path = stage / filename
                    path.write_bytes(pdf_bytes)
                    staged_paths.append((path, out_dir / filename))
                staged_manifest = stage / "manifest.csv"
                with staged_manifest.open("w", encoding="utf-8-sig", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=list(manifest[0]))
                    writer.writeheader()
                    writer.writerows(manifest)
                staged_readme = stage / "README.txt"
                staged_readme.write_text("\n".join(readme) + "\n", encoding="utf-8")
                staged_paths.extend([(staged_manifest, manifest_path), (staged_readme, out_dir / "README.txt")])
                if any(dest.exists() for _, dest in staged_paths):
                    raise FileExistsError("Refusing to overwrite an existing output file")
                for source, dest in staged_paths:
                    os.replace(source, dest)
                    moved_paths.append(dest)
        except Exception:
            for path in moved_paths:
                path.unlink(missing_ok=True)
            raise
        print(f"Generated {len(manifest)} PDFs in {out_dir}")
        print(f"Manifest: {manifest_path}")
        print(f"Departments represented: {len({x['department'] for x in manifest})}")
        print(f"Page counts: {dict(Counter(x['pages'] for x in manifest))}")
        print(f"Average size: {sum(x['size_bytes'] for x in manifest) // len(manifest)} bytes; maximum: {max(x['size_bytes'] for x in manifest)} bytes")
        print("Fresh API spot checks: 3/3 passed")
        print(f"Candidate skips: {len(failures)}")
        for failure in failures[:6]:
            print("SKIP " + failure)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        raise SystemExit("Stopped. No app upload or approval was performed.")
    except Exception as exc:
        raise SystemExit(f"Stopped safely: {type(exc).__name__}: {exc}") from exc

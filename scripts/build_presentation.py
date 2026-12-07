"""Build the editable 14-slide Museum Guide project deck."""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, MSO_ALIGN
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs" / "presentation"
SHOT = ROOT / "docs" / "screenshots"
W, H = 13.333, 7.5

BG = "152B24"
PANEL = "203A31"
PANEL2 = "29473C"
CREAM = "F3EEDD"
MUTED = "C7D0C4"
ACCENT = "F08A70"
GOLD = "D7B875"
GREEN = "83B69A"
LINE = "496156"
HEAD = "Georgia"
BODY = "Calibri"


def rgb(code):
    return RGBColor.from_string(code)


def shape(slide, kind, x, y, w, h, fill=PANEL, line=None, radius=True):
    shp = slide.shapes.add_shape(kind, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = rgb(fill)
    shp.line.color.rgb = rgb(line or fill)
    if hasattr(shp.line, "width"):
        shp.line.width = Pt(0.8)
    return shp


def textbox(slide, x, y, w, h, content, size=16, color=CREAM, font=BODY, bold=False,
            italic=False, align=MSO_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, margin=0.03):
    box = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = box.text_frame
    tf.clear()
    tf.word_wrap = True
    tf.margin_left = Inches(margin)
    tf.margin_right = Inches(margin)
    tf.margin_top = Inches(margin)
    tf.margin_bottom = Inches(margin)
    tf.vertical_anchor = valign
    for i, line in enumerate(str(content).split("\n")):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.text = line
        p.alignment = align
        p.space_after = Pt(5)
        p.font.name = font
        p.font.size = Pt(size)
        p.font.bold = bold
        p.font.italic = italic
        p.font.color.rgb = rgb(color)
    return box


def card(slide, x, y, w, h, title, body, accent=ACCENT, body_size=15.5):
    shape(slide, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, PANEL, LINE)
    shape(slide, MSO_SHAPE.RECTANGLE, x + 0.18, y + 0.22, 0.055, h - 0.44, accent, accent)
    textbox(slide, x + 0.38, y + 0.22, w - 0.58, 0.42, title, 17, CREAM, HEAD, bold=True)
    textbox(slide, x + 0.38, y + 0.77, w - 0.58, h - 0.95, body, body_size, MUTED)


def arrow(slide, x, y, w=0.34, h=0.3, fill=ACCENT, rotation=0):
    s = shape(slide, MSO_SHAPE.RIGHT_ARROW, x, y, w, h, fill, fill)
    s.rotation = rotation
    return s


def add_footer(slide, n):
    line = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(0.65), Inches(7.12), Inches(12.68), Inches(7.12))
    line.line.color.rgb = rgb(LINE)
    line.line.width = Pt(0.8)
    textbox(slide, 12.18, 7.18, 0.5, 0.18, f"{n:02d}", 11, MUTED, BODY, align=MSO_ALIGN.RIGHT)


def title(slide, eyebrow, heading, subtitle=None):
    textbox(slide, 0.72, 0.34, 11.8, 0.28, eyebrow.upper(), 11.5, ACCENT, BODY, bold=True)
    textbox(slide, 0.72, 0.73, 11.95, 0.6, heading, 30, CREAM, HEAD)
    if subtitle:
        textbox(slide, 0.74, 1.4, 11.7, 0.42, subtitle, 15, MUTED)


def notes(slide, text):
    slide.notes_slide.notes_text_frame.text = text


def add_photo(slide, path, x, y, w, h, line=LINE):
    if not path.exists():
        raise FileNotFoundError(path)
    frame = shape(slide, MSO_SHAPE.ROUNDED_RECTANGLE, x, y, w, h, PANEL, line)
    pic = slide.shapes.add_picture(str(path), Inches(x + 0.05), Inches(y + 0.05), width=Inches(w - 0.1), height=Inches(h - 0.1))
    return frame, pic


def make_deck():
    OUT.mkdir(parents=True, exist_ok=True)
    prs = Presentation()
    prs.slide_width = Inches(W)
    prs.slide_height = Inches(H)
    blank = prs.slide_layouts[6]

    # 1 — cover
    s = prs.slides.add_slide(blank)
    s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    shape(s, MSO_SHAPE.RECTANGLE, 0.8, 0.8, 0.08, 5.8, ACCENT, ACCENT)
    textbox(s, 1.15, 1.15, 6.7, 0.35, "A CLOSER LOOK AT THE COLLECTION", 13, ACCENT, BODY, bold=True)
    textbox(s, 1.12, 1.78, 7.3, 1.65, "Museum\nGuide", 52, CREAM, HEAD)
    textbox(s, 1.17, 3.8, 7.0, 0.75, "Every object has a story.", 27, ACCENT, HEAD, italic=True)
    textbox(s, 1.18, 4.78, 6.1, 0.9, "Scan a QR code, explore the museum record, and ask your own questions.", 19, MUTED)
    shape(s, MSO_SHAPE.OVAL, 9.25, 1.42, 2.8, 2.8, PANEL2, ACCENT)
    shape(s, MSO_SHAPE.OVAL, 9.85, 2.02, 1.6, 1.6, BG, GOLD)
    textbox(s, 9.93, 2.22, 1.45, 1.05, "✳", 58, ACCENT, HEAD, align=MSO_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
    textbox(s, 9.05, 4.65, 3.45, 0.55, "LOCAL-FIRST · EVIDENCE-LED", 13, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER)
    add_footer(s, 1)
    notes(s, "Museum Guide is a local-first QR companion for exploring collection objects. The visitor begins at the object and follows the museum record into a question-led conversation.")

    # 2 — problem
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "The visitor experience", "A label cannot answer every question.", "The object invites curiosity; the printed label has limited room.")
    card(s, 0.72, 2.12, 5.8, 1.65, "01  Limited context", "A short label can identify an object, but visitors may want to know more.")
    card(s, 6.78, 2.12, 5.8, 1.65, "02  Questions vary", "Visitors ask about makers, materials, dates, meanings, and connections.", GOLD)
    card(s, 0.72, 4.05, 5.8, 1.65, "03  Generic chat can drift", "A general chatbot may answer without the museum's object record in view.", GREEN)
    card(s, 6.78, 4.05, 5.8, 1.65, "04  Staff need review", "Imported records and uncertain answers need visible evidence and human oversight.", ACCENT)
    add_footer(s, 2)
    notes(s, "These are product problems described by the project brief, not survey statistics. The guide keeps each question attached to a particular collection record and makes source checks visible.")

    # 3 — audiences
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Who it serves", "One object, several ways to explore.")
    cards = [
        (0.72, 2.0, "Visitors", "Scan an object and ask a question in the chat."),
        (6.78, 2.0, "Families & students", "Use the object card and suggested questions as a starting point."),
        (0.72, 4.0, "Educators", "Bring the collection record into a guided discussion."),
        (6.78, 4.0, "Museum staff", "Review ingest flags and source-backed answers."),
    ]
    for i, (x, y, h, b) in enumerate(cards): card(s, x, y, 5.8, 1.65, h, b, [ACCENT, GOLD, GREEN, ACCENT][i])
    textbox(s, 0.8, 6.05, 11.7, 0.45, "Voice input and read-aloud are available in supported browsers; physical-device behavior still needs manual checks.", 14.5, MUTED)
    add_footer(s, 3)
    notes(s, "The visitor UI supports scan, upload, paste, typed chat, browser speech input, and read-aloud controls. The ingest report gives staff a place to review imported record flags.")

    # 4 — journey with real screenshots
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Solution at a glance", "From QR code to a closer look.")
    steps = ["Scan", "Match", "Artifact card", "Two-line story", "Ask"]
    for i, label in enumerate(steps):
        x = 0.72 + i * 2.52
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 1.72, 2.18, 0.72, PANEL2, LINE)
        textbox(s, x + 0.08, 1.85, 2.0, 0.4, f"0{i+1}  {label}", 15.5, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        if i < 4: arrow(s, x + 2.22, 1.93, 0.25, 0.24, ACCENT)
    add_photo(s, SHOT / "camera-idle-desktop.png", 0.72, 2.72, 7.45, 3.72)
    add_photo(s, SHOT / "web-answer-desktop-sources.png", 8.55, 2.72, 4.05, 3.72)
    textbox(s, 0.78, 6.5, 7.35, 0.3, "Camera idle until the visitor chooses Scan QR code.", 14, MUTED)
    textbox(s, 8.62, 6.5, 3.95, 0.3, "Real answer panel with source link and checks.", 14, MUTED)
    add_footer(s, 4)
    notes(s, "The left capture shows the scanner resting with the camera off; scanning starts only after a click. The right capture is from a real local chat request and shows a source link with integrity checks.")

    # 5 — stack
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Technology", "A local-first web app with a small local model.")
    card(s, 0.72, 1.9, 3.9, 1.75, "Frontend", "React 18.3.1 · React Router 6.28.1\nVite 5.4.21 · TypeScript 5.9.3\njsQR 1.4.0", ACCENT, 14.5)
    card(s, 4.72, 1.9, 3.9, 1.75, "Backend", "Python 3.12\nFastAPI 0.165.0 · Uvicorn 0.55.0\nServer-Sent Events", GOLD, 14.5)
    card(s, 8.72, 1.9, 3.9, 1.75, "Retrieval models", "BAAI/bge-small-en-v1.5\ncross-encoder/ms-marco-MiniLM-L-6-v2\nBM25 + FAISS", GREEN, 14.5)
    card(s, 0.72, 4.0, 3.9, 1.75, "Generation & scoring", "Ollama `museum-guide:1.5b`\nlexical_entity_v1 + isotonic_pav", GOLD, 14.5)
    card(s, 4.72, 4.0, 3.9, 1.75, "Data & ingestion", "SQLite WAL · per-artifact FAISS\nPyMuPDF · zxing-cpp\nIngest review report", ACCENT, 14.5)
    card(s, 8.72, 4.0, 3.9, 1.75, "Voice & testing", "Web Speech API · faster-whisper `tiny.en`\nPlaywright 1.65.2 · pytest", GREEN, 14.5)
    add_footer(s, 5)
    notes(s, "Package versions come from the project lock files. Model identifiers come from the local configuration and evaluation report; they describe the configured stack, not a claim that each component has been quality-validated for every language or question.")

    # 6 — request path
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Request architecture", "The browser sends one question to one chat pipeline.")
    xs = [0.72, 3.2, 5.68, 8.16, 10.64]
    labels = [
        ("React UI", "Scan, artifact card,\nchat + voice controls"),
        ("REST", "/api/match\n/api/artifacts/{id}"),
        ("FastAPI", "/api/chat\nSSE: status, token,\nsources, done, scores"),
        ("Evidence", "SQLite · FAISS\nBM25 · web registry"),
        ("Ollama", "museum-guide:1.5b\nstreamed answer"),
    ]
    for i, (h, b) in enumerate(labels):
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, xs[i], 2.55, 2.0, 1.6, PANEL2 if i in (0, 2, 4) else PANEL, LINE)
        textbox(s, xs[i] + 0.12, 2.8, 1.76, 0.42, h, 17, CREAM, HEAD, bold=True, align=MSO_ALIGN.CENTER)
        textbox(s, xs[i] + 0.12, 3.35, 1.76, 0.65, b, 14.2, MUTED, BODY, align=MSO_ALIGN.CENTER)
        if i < 4: arrow(s, xs[i] + 2.08, 3.16, 0.3, 0.24, ACCENT)
    textbox(s, 2.0, 4.85, 9.4, 0.75, "SSE streams the status and answer to the same chat view. Sources and scores arrive with the completed response.", 17, MUTED, BODY, align=MSO_ALIGN.CENTER)
    add_footer(s, 6)
    notes(s, "The frontend uses the REST API for QR matching and artifact details, then keeps typed and voice questions on the same `/api/chat` SSE endpoint. The backend streams the response and final source and score events back to the browser.")

    # 7 — ingestion pipeline diagram
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Offline data pipeline", "Prepare each artifact before a visitor scans it.")
    boxes = [
        (0.72, 2.0, "PDFs", "Collection catalogue\nfiles"),
        (4.72, 2.0, "Extract", "Text, images,\nQR candidates"),
        (8.72, 2.0, "Associate", "Normalize QR payload\nto artifact ID"),
        (0.72, 4.35, "Enrich", "Structured fields,\ntwo-line summary,\nsuggested questions"),
        (4.72, 4.35, "Index", "Chunks, embeddings,\nBM25 + per-record\nFAISS"),
        (8.72, 4.35, "Review", "SQLite, images, QRs,\ningest report"),
    ]
    for i, (x, y, h, b) in enumerate(boxes):
        card(s, x, y, 3.35, 1.55, h, b, [ACCENT, GOLD, GREEN][i % 3], 14.5)
    for x in (4.2, 8.2): arrow(s, x, 2.63, 0.32, 0.25)
    for x in (4.2, 8.2): arrow(s, x, 4.98, 0.32, 0.25)
    textbox(s, 0.82, 6.35, 11.6, 0.42, "An ingest report is generated so uncertain QR associations and records can be reviewed.", 14.5, MUTED)
    add_footer(s, 7)
    notes(s, "The ingest command reads PDFs, extracts text and images, detects QR codes, and records any flags for review. Enrichment and per-artifact indexing produce the SQLite records, embeddings, BM25 corpus, and FAISS indexes used at chat time.")

    # 8 — CRAG branches
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Corrective RAG", "Grade the evidence before deciding how to answer.")
    top = [(0.72, "Question"), (3.15, "Artifact-scoped\nhybrid retrieval"), (6.02, "Cross-encoder\ngrade")]
    for i, (x, label) in enumerate(top):
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, x, 1.9, 2.15, 0.92, PANEL2, LINE)
        textbox(s, x + 0.1, 2.08, 1.95, 0.56, label, 15, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER, valign=MSO_ANCHOR.MIDDLE)
        if i < 2: arrow(s, x + 2.22, 2.24, 0.25, 0.22)
    # three CRAG bands
    card(s, 0.72, 3.35, 3.4, 1.35, "CORRECT", "Refine supported sentences\nand continue locally.", GREEN, 14.5)
    card(s, 4.62, 3.35, 3.4, 1.35, "AMBIGUOUS", "Run same-PDF Tier-2 and\nweb search in parallel.", GOLD, 14.5)
    card(s, 8.52, 3.35, 4.05, 1.35, "INCORRECT", "Rewrite once, retry local evidence,\nthen Tier-2 / web or refuse.", ACCENT, 14.5)
    # shared integrity and response rail
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, 1.02, 5.35, 2.45, 0.88, PANEL, LINE)
    textbox(s, 1.16, 5.55, 2.17, 0.5, "Integrity gate", 15, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER)
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, 5.15, 5.35, 2.65, 0.88, PANEL, LINE)
    textbox(s, 5.28, 5.55, 2.38, 0.5, "Stream generation", 15, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER)
    shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, 9.35, 5.35, 2.7, 0.88, PANEL, LINE)
    textbox(s, 9.48, 5.55, 2.42, 0.5, "Scores + sources", 15, CREAM, BODY, bold=True, align=MSO_ALIGN.CENTER)
    arrow(s, 3.6, 5.65, 1.35, 0.22, ACCENT)
    arrow(s, 7.9, 5.65, 1.35, 0.22, ACCENT)
    textbox(s, 0.82, 6.48, 11.8, 0.34, "A structured field question can bypass generation and answer directly from the record.", 14.2, MUTED)
    add_footer(s, 8)
    notes(s, "The pipeline labels retrieved evidence CORRECT, AMBIGUOUS, or INCORRECT without changing its calibrated thresholds in this task. CORRECT answers are refined locally; ambiguous cases search in parallel with same-PDF retrieval; incorrect cases get a rewrite and another local retrieval before web or refusal.")

    # 9 — ingestion explanations
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Pipeline steps · ingestion", "Why each offline step exists.")
    rows = [
        ("Parse PDFs", "Extract page text and source images.", "ingest/__main__.py · PyMuPDF"),
        ("Read QR codes", "Decode the printed object identifier; flag ambiguous pages.", "zxing-cpp · ingest/__main__.py"),
        ("Normalize + match", "Associate a QR payload with one artifact record.", "backend/app/qr/util.py"),
        ("Enrich records", "Keep structured details, two-sentence summary, suggested questions.", "ingest/enrich.py"),
        ("Index + report", "Chunk, embed, build BM25/FAISS, and make an ingest review report.", "ingest/vectorize.py · data/ingest_report.html"),
    ]
    y = 1.88
    for i, (step, what, where) in enumerate(rows):
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, 0.72, y, 11.85, 0.84, PANEL if i % 2 else PANEL2, LINE)
        textbox(s, 0.92, y + 0.16, 2.0, 0.48, step, 15.5, ACCENT if i % 2 == 0 else GOLD, BODY, bold=True)
        textbox(s, 3.05, y + 0.14, 5.0, 0.53, what, 14.5, CREAM)
        textbox(s, 8.18, y + 0.14, 4.1, 0.53, where, 14, MUTED)
        y += 0.95
    add_footer(s, 9)
    notes(s, "The ingestion modules favor an inspectable record: PDFs create text and image content, QR decoding associates object IDs, and the report carries flags for staff review. The vector indexes are rebuilt from this stored record corpus.")

    # 10 — runtime explanation
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Pipeline steps · runtime", "The live answer keeps its evidence attached.")
    rows = [
        ("Warm + cache", "Prepare local model state; reuse safe eligible results.", "backend/app/main.py"),
        ("Retrieve", "Query one artifact with FAISS, BM25, and reranking.", "rag/retrieve.py · rag/crag.py"),
        ("Grade + refine", "Choose a CRAG branch and retain selected sentence IDs.", "rag/grade.py · rag/refine.py"),
        ("Gate + generate", "Re-read stored evidence; require verbatim prompt text before first token.", "rag/integrity.py · rag/generate.py"),
        ("Post-check + score", "Check model usage, citations, answer, faithfulness, estimated accuracy.", "main.py · scoring/scorer.py"),
    ]
    y = 1.88
    for i, (step, what, where) in enumerate(rows):
        shape(s, MSO_SHAPE.ROUNDED_RECTANGLE, 0.72, y, 11.85, 0.84, PANEL if i % 2 else PANEL2, LINE)
        textbox(s, 0.92, y + 0.16, 2.0, 0.48, step, 15.5, ACCENT if i % 2 == 0 else GOLD, BODY, bold=True)
        textbox(s, 3.05, y + 0.14, 5.0, 0.53, what, 14.5, CREAM)
        textbox(s, 8.18, y + 0.14, 4.1, 0.53, where, 14, MUTED)
        y += 0.95
    add_footer(s, 10)
    notes(s, "The chat trace records actual retrieval, CRAG grading, refinement, generation, and scoring data. The integrity gate runs before model generation and the post-check rejects a timeout or malformed answer rather than returning partial text as a successful answer.")

    # 11 — trust
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Trust features", "Show what was checked—and where it is weak.")
    card(s, 0.72, 1.95, 5.8, 1.65, "Evidence gate", "Stored chunk IDs, artifact scope, hashes, and verbatim prompt text are checked before the first LLM token.", GREEN, 14.5)
    card(s, 6.78, 1.95, 5.8, 1.65, "Refusal path", "Off-topic and low-evidence requests can stop before generation; web failures return a refusal.", GOLD, 14.5)
    card(s, 0.72, 3.92, 5.8, 1.65, "Internet source checks", "Consent, public-host allowlist, SSRF protections, injection filtering, citations, and passage hashes.", ACCENT, 14.5)
    card(s, 6.78, 3.92, 5.8, 1.65, "Automatic scores", "Faithfulness is a lexical/entity check, not semantic proof. Low results ask visitors to verify.", GOLD, 14.5)
    textbox(s, 0.82, 5.98, 11.7, 0.53, "Live web plumbing passed; 9 of 10 sampled web answers still looked vague or wrong.", 16, ACCENT, BODY, bold=True, align=MSO_ALIGN.CENTER)
    add_footer(s, 11)
    notes(s, "The integrity gate verifies that the evidence placed in a prompt matches stored records and source hashes. The live web test proves the path and source provenance, while the 9-of-10 manual quality review is a clear warning that the current answer quality needs work.")

    # 12 — extra features
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Extra features", "Useful on a phone; honest about the hardware checks.")
    card(s, 0.72, 1.95, 3.9, 1.7, "Click-to-scan", "Camera requests only after Scan QR code; stops on exit, match, or hidden tab.", ACCENT, 14.5)
    card(s, 4.72, 1.95, 3.9, 1.7, "Image input", "Upload, drag/drop, and clipboard paste do not open the camera.", GOLD, 14.5)
    card(s, 8.72, 1.95, 3.9, 1.7, "Voice question", "Browser recognition or a local faster-whisper fallback uses the same chat API.", GREEN, 14.5)
    card(s, 0.72, 4.05, 3.9, 1.7, "Read aloud", "Speech synthesis offers play, pause, resume, and stop controls.", GREEN, 14.5)
    card(s, 4.72, 4.05, 3.9, 1.7, "Accessibility", "Keyboard focus, labels, transcript announcements, and mobile tap targets.", ACCENT, 14.5)
    card(s, 8.72, 4.05, 3.9, 1.7, "Manual checks", "Webcam LED, phone camera, and real mic/speaker playback remain unverified.", GOLD, 14.5)
    add_footer(s, 12)
    notes(s, "Browser tests use a mocked webcam and mocked speech APIs, so they verify the application flow but not physical hardware. Chrome's built-in SpeechRecognition may send audio to its provider; server mode uses local Whisper processing.")

    # 13 — results and limits
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Results & limits", "Measured performance is not a promise of perfect answers.")
    card(s, 0.72, 1.78, 5.95, 4.55, "Held-out quality", "Answerable accuracy\n112/156 · 71.8% · 95% CI 64.3–78.3\n\nDecision accuracy\n148/192 · 77.1% · 95% CI 70.6–82.5\n\nCorrect refusals\n36/36 · 100% · 95% CI 90.4–100\n\nAll claims supported\n109/126 · 86.5% · 95% CI 79.5–91.4", ACCENT, 14.5)
    card(s, 6.88, 1.78, 5.7, 4.55, "Latency & limits", "Warm local chat TTFT (n=30)\np50/p95: 1,995 / 2,972 ms\n\nIntegrity gate (n=30)\np50/p95: 5.27 / 5.56 ms\n\nFalse refusals: 30/156 (19.2%)\nHindi/Bengali retrieval probes: 0/12 answered\n\nLive web review: 9/10 vague or wrong", GOLD, 14.5)
    textbox(s, 0.82, 6.48, 11.7, 0.35, "All measured figures are from a local CPU-class PC; see source notes and sample sizes in FACT_CHECK.md.", 13.5, MUTED, BODY, italic=True)
    add_footer(s, 13)
    notes(s, "The held-out metrics come from a 192-question evaluation and use deterministic scoring heuristics, so they do not equal expert review. Latencies are small local samples; the web quality count comes from ten real model answers and manual source/question review.")

    # 14 — future
    s = prs.slides.add_slide(blank); s.background.fill.solid(); s.background.fill.fore_color.rgb = rgb(BG)
    title(s, "Next steps", "Make the guide more useful by making its evidence stronger.")
    card(s, 0.72, 2.0, 5.8, 1.6, "Improve web relevance", "Find better object-specific sources; refuse when a page only shares a broad culture.", ACCENT, 14.5)
    card(s, 6.78, 2.0, 5.8, 1.6, "Review with people", "Have curators check weak web answers and ingest flags before broader use.", GOLD, 14.5)
    card(s, 0.72, 4.0, 5.8, 1.6, "Verify languages", "Enable additional languages only after real retrieval and voice testing.", GREEN, 14.5)
    card(s, 6.78, 4.0, 5.8, 1.6, "Test real devices", "Check webcam, phone camera, microphone, and speakers with a human tester.", ACCENT, 14.5)
    textbox(s, 0.8, 6.13, 11.7, 0.55, "Questions?", 28, CREAM, HEAD, italic=True, align=MSO_ALIGN.CENTER)
    add_footer(s, 14)
    notes(s, "The next priority is answer quality, especially source relevance in the internet path. Broader language or device support should follow real testing, not assumptions based on a browser mock.")

    assert len(prs.slides) == 14
    for slide in prs.slides:
        assert slide.notes_slide.notes_text_frame.text.strip()
    path = OUT / "Museum_Guide.pptx"
    prs.save(path)
    print(path)


if __name__ == "__main__":
    make_deck()

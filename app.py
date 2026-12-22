"""RedPen: photograph a finished math worksheet and get it back graded in red."""
import csv
import hashlib
import hmac
import io
import json
import re
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import streamlit as st
from PIL import Image

import imaging
from grading import VERDICTS, mark, score
from reader import MODELS, ReadError, make_client, read_page, test_models

HERE = Path(__file__).parent
MAX_PAGES = 40
st.set_page_config(page_title="RedPen", page_icon="🖍️", layout="centered")


def secret(name):
    try:
        return str(st.secrets.get(name, "")).strip()
    except Exception:  # No secrets file, as when running locally.
        return ""


# ---------- Who can use it ----------

owner_key, access_code = secret("GEMINI_API_KEY"), secret("ACCESS_CODE")
unlocked = bool(owner_key and access_code) and st.session_state.get("unlocked", False)

with st.sidebar:
    st.header("Settings")
    if unlocked:
        api_key = owner_key
        st.success("Ready to grade")
    elif owner_key and access_code:
        with st.form("unlock", border=False):
            code = st.text_input("Access code", type="password")
            if st.form_submit_button("Unlock"):
                if hmac.compare_digest(code.strip().encode(), access_code.encode()):
                    st.session_state.unlocked = True
                    st.rerun()
                st.error("That code isn't right.")
        api_key = ""
    else:
        if owner_key:
            st.warning("Owner: add an ACCESS_CODE secret too. Until then the shared key stays off, "
                       "so strangers can't use it up.")
        api_key = st.text_input("Google Gemini API key", type="password",
                                help="Free from aistudio.google.com. It's kept only for this visit.").strip()
    models = MODELS[st.selectbox("Reading model", list(MODELS),
                                 help="If one model is busy or used up, the app tries the next.")]
    if api_key and st.button("Check connection", help="Sends a tiny test to each of Google's models."):
        with st.spinner("Checking Google's models…"):
            for name, result in test_models(make_client(api_key)).items():
                (st.success if result.startswith("working") else st.warning)(f"{name}: {result}")
    ticks = st.toggle("Tick correct answers", True)
    letter = st.toggle("Show letter grade", True)
    straighten = st.toggle("Straighten photos", True, help="Finds the paper and flattens it. Turn off if it crops badly.")
    st.caption("Photos are sent to Google's Gemini to be read. On the free plan Google may use them to improve "
               "its products, and people may review them, so always cover names. This app doesn't save photos: "
               "they're gone when you close or refresh the page.")

papers = st.session_state.setdefault("papers", [])


def remember(kind, make, *args):
    """Reuse slow results within this visit only. Streamlit's own cache is shared
    between visitors, which isn't right for student work."""
    store = st.session_state.setdefault(f"memory-{kind}", {})
    key = hashlib.sha256(repr(args).encode()).hexdigest()
    if key not in store:
        while len(store) >= 80:
            del store[next(iter(store))]
        store[key] = make(*args)
    return store[key]


def plain(text):
    """Escape text read from a page so it can't act as Markdown."""
    return re.sub(r"([\\`*_{}\[\]()<>#+\-.!|$~:])", r"\\\1", text)


def open_photo(data, straighten):
    """A flattened page as JPEG, or None if the file isn't a photo."""
    try:
        return imaging.jpeg(imaging.prepare(data, straighten))
    except Exception:
        return None


def covered(jpeg, percent):
    return imaging.jpeg(imaging.cover_top(Image.open(io.BytesIO(jpeg)).convert("RGB"), percent))


# ---------- Grading ----------

def grade_paper(client, models, name, pages, cover, progress):
    """Runs in a worker thread, so it must not touch Streamlit."""
    paper = {"id": uuid.uuid4().hex, "name": name, "pages": [], "error": "", "retry": (pages, cover)}
    try:
        for number, jpeg in enumerate(pages, 1):
            size = Image.open(io.BytesIO(jpeg)).size
            where = f"page {number} of {len(pages)}, " if len(pages) > 1 else ""
            items = read_page(client, models, covered(jpeg, cover), *size,
                              status=lambda text, where=where: progress.update({name: where + text}))
            paper["pages"].append({"jpeg": jpeg, "problems": [mark(p, *size) for p in items]})
        paper["retry"] = None
    except ReadError as e:
        paper["error"], paper["pages"] = str(e), []
    except Exception as e:
        print(f"Grading failed: {e!r}", flush=True)
        paper["error"], paper["pages"] = f"Something went wrong grading this paper ({type(e).__name__}).", []
    progress.pop(name, None)
    return paper


def grade_all(jobs):
    client = make_client(api_key)
    start, progress = time.monotonic(), {}
    with st.status("Reading and grading…", expanded=True) as box:
        bar, line = st.progress(0.0), st.empty()
        with ThreadPoolExecutor(3) as pool:
            futures = [pool.submit(grade_paper, client, models, *job, progress) for job in jobs]
            waiting = futures
            while waiting:
                finished = len(futures) - len(waiting)
                bar.progress(finished / len(futures), f"{finished} of {len(futures)} graded, "
                                                      f"{time.monotonic() - start:.0f} seconds so far")
                line.markdown("\n".join(f"- {plain(n)}: {plain(t)}" for n, t in list(progress.items())) or "Starting…")
                waiting = wait(waiting, timeout=1).not_done
        box.update(label="Finished", state="complete")
    return [f.result() for f in futures]


def add_sample():
    data = (HERE / "sample.jpg").read_bytes()
    img = imaging.prepare(data, straighten=False)
    original = Image.open(io.BytesIO(data)).size
    scale = img.width / original[0]
    items = json.loads((HERE / "sample.json").read_text(encoding="utf-8"))["problems"]
    for item in items:
        item["answer_box"] = {k: v * scale for k, v in item["answer_box"].items()}
    papers.insert(0, {"id": uuid.uuid4().hex, "name": "Sample worksheet", "error": "", "retry": None,
                      "pages": [{"jpeg": imaging.jpeg(img), "problems": [mark(i, *img.size) for i in items]}]})
    st.session_state.chosen = None


# ---------- Page ----------

st.title("RedPen")
st.write("Photograph finished math worksheets and get them back graded in red. No answer key needed.")

# A new key empties the uploader once its photos are graded.
upload_key = f"upload-{st.session_state.setdefault('round', 0)}"
uploads = st.file_uploader("Worksheet photos", type=["jpg", "jpeg", "png", "heic", "heif", "webp"],
                           accept_multiple_files=True, key=upload_key,
                           help="On a phone, tap here and choose Take Photo.")
one_student = False
if len(uploads) > 1:
    one_student = st.radio("These photos are", ["Different students", "Pages from one student"], horizontal=True) != "Different students"

too_many = len(uploads) > MAX_PAGES
pages, cover, names_hidden = [], 0, False
if uploads and not too_many:
    st.subheader("Hide names")
    cover = st.slider("Cover the top of each page", 0, 40, 15, format="%d%%",
                      help="Only the copy sent to Google is covered. Your graded pages stay complete.")
    with st.spinner("Preparing photos…"):
        for u in uploads:
            page = remember("page", open_photo, u.getvalue(), straighten)
            if page:
                pages.append(page)
            else:
                st.error(f"{plain(u.name)} couldn't be opened as a photo, so it will be skipped.")
    grid = st.columns(3)
    for i, page in enumerate(pages):
        grid[i % 3].image(remember("covered", covered, page, cover), width="stretch")
    st.caption("This is exactly what Google will see. Keep the directions and problems uncovered, or they won't be used.")
    # Changing the photos or the cover asks again.
    check = hashlib.sha256(repr((pages, cover)).encode()).hexdigest()[:16]
    names_hidden = st.checkbox("No names or personal details are showing above", key=f"hidden-{check}")

left, right = st.columns(2)
if left.button("Grade", type="primary", disabled=not (pages and api_key and names_hidden), width="stretch"):
    first = st.session_state.get("students", 0) + 1
    if one_student or len(pages) == 1:
        jobs = [(f"Student {first}", pages, cover)]
    else:
        jobs = [(f"Student {first + i}", [p], cover) for i, p in enumerate(pages)]
    st.session_state.students = first + len(jobs) - 1
    st.session_state.papers = grade_all(jobs) + papers
    st.session_state.round += 1
    st.session_state.chosen = None  # Open the first new paper.
    st.rerun()
if right.button("Try a sample", width="stretch"):
    add_sample()
    st.rerun()

if too_many:
    st.error(f"Grade up to {MAX_PAGES} photos at a time.")
elif uploads and not api_key:
    st.info("Open Settings (the arrow at the top left) and enter your "
            + ("access code" if owner_key and access_code else "Google Gemini API key") + " to grade these.")


def marked_page(jpeg, problems, final, ticks, letter):
    img = Image.open(io.BytesIO(jpeg)).convert("RGB")
    return imaging.jpeg(imaging.draw_marks(img, problems, final, ticks, letter))


def marked_pages(paper):
    everything = [p for page in paper["pages"] for p in page["problems"]]
    return [remember("marked", marked_page, page["jpeg"], page["problems"], everything if i == 0 else None, ticks, letter)
            for i, page in enumerate(paper["pages"])]


def make_pdf(pages):
    return imaging.pdf([Image.open(io.BytesIO(p)) for p in pages])


def show(paper):
    pid = paper["id"]
    paper["name"] = st.text_input("Student name", paper["name"], key=f"name-{pid}")
    if paper["error"]:
        st.error(paper["error"])
        if st.button("Try again", key=f"retry-{pid}", disabled=not api_key):
            fresh = grade_all([(paper["name"], *paper["retry"])])[0]
            papers[papers.index(paper)] = fresh
            st.rerun()
        return

    problems = [p for page in paper["pages"] for p in page["problems"]]
    slot = st.container()  # Filled last, so it reflects edits made just below.

    st.subheader("Change a mark")
    st.caption("Edit any mark or answer. The grade updates straight away.")
    rows = [{"No.": p["label"], "Question": p["question"], "Mark": p["verdict"], "Student wrote": p["student"],
             "Correct answer": p["correct"], "Please check": p["reason"]} for p in problems]
    # The editor replays its edits over the rows it started from, so those rows must
    # stay fixed while it's on screen and refresh when the paper is opened again.
    if f"edit-{pid}" not in st.session_state:
        st.session_state[f"rows-{pid}"] = rows
    start = st.session_state[f"rows-{pid}"]
    edited = st.data_editor(
        start, key=f"edit-{pid}", hide_index=True, width="stretch", num_rows="fixed",
        disabled=["No.", "Question", "Please check"],
        column_config={"Mark": st.column_config.SelectboxColumn(options=VERDICTS, required=True)})
    for p, row in zip(problems, edited):
        p["verdict"] = row["Mark"]
        p["student"] = row["Student wrote"] or ""
        p["correct"] = row["Correct answer"] or ""

    with slot:
        right, total, percent, grade = score(problems)
        a, b, c = st.columns(3)
        a.metric("Score", f"{right}/{total}")
        b.metric("Percent", f"{percent}%")
        if letter:
            c.metric("Grade", grade)
        st.caption(f"{len(problems)} problems found. Check that this matches the worksheet.")
        flagged = [p for p in problems if p["reason"]]
        if flagged:
            st.warning("**Please check**\n\n" + "\n".join(
                f"- Problem {plain(p['label'])}: {plain(p['reason'])}" for p in flagged))
        pages = marked_pages(paper)
        for page in pages:
            st.image(page, width="stretch")
        st.download_button("Download graded PDF", remember("pdf", make_pdf, pages), f"{file_name(paper['name'])} graded.pdf",
                           "application/pdf", key=f"pdf-{pid}", type="primary", width="stretch")

    if st.button("Remove this paper", key=f"remove-{pid}"):
        papers.remove(paper)
        st.rerun()


def file_name(name):
    return re.sub(r"[^\w -]", "", name).strip() or "Worksheet"


def cell(text):
    """Stop spreadsheet programs treating a typed name as a formula."""
    return "'" + text if text[:1] in "=+-@" and text else text


if papers:
    st.divider()

    def title(paper):
        name = paper["name"] or "Unnamed student"
        if paper["error"]:
            return f"{name} (not graded)"
        return f"{name}: {score([p for g in paper['pages'] for p in g['problems']])[2]}%"

    # Pick by id: the titles change as names and marks are edited.
    by_id = {p["id"]: p for p in papers}
    ids = list(by_id)
    chosen = st.session_state.get("chosen")
    if chosen not in by_id:
        chosen = ids[0]
    if len(papers) > 1:
        # Changing a label rebuilds the list, so say which paper was open.
        picked = st.selectbox("Paper", ids, index=ids.index(chosen),
                              format_func=lambda i: f"{ids.index(i) + 1}. {title(by_id[i])}")
        if picked != chosen:
            # Redraw with the new position now, or the next pick would be ignored.
            st.session_state.chosen = picked
            st.rerun()
    st.session_state.chosen = chosen
    before = title(by_id[chosen])
    show(by_id[chosen])
    if len(papers) > 1 and title(by_id[chosen]) != before:
        st.rerun()  # Refresh the name and percent in the list above.

    graded = [p for p in papers if not p["error"]]
    if len(graded) > 1:
        st.divider()
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow(["Student", "Correct", "Total", "Percent", "Grade"])
        for p in graded:
            writer.writerow([cell(p["name"]), *score([q for g in p["pages"] for q in g["problems"]])])
        a, b = st.columns(2)
        a.download_button("Download all grades (CSV)", "\ufeff" + out.getvalue(), "grades.csv", "text/csv", width="stretch")
        if b.button("Prepare one PDF of every paper", width="stretch"):
            st.download_button("Download class PDF", make_pdf([i for p in graded for i in marked_pages(p)]),
                               "class graded.pdf", "application/pdf", type="primary")

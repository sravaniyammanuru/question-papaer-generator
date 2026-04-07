import hashlib
import hmac
import logging
import os
import random
import re
import secrets
import smtplib
import time
from datetime import timedelta
from email.mime.text import MIMEText
from pathlib import Path

import joblib
import pandas as pd
import pdfplumber
from cryptography.fernet import Fernet, InvalidToken
from flask import Flask, flash, redirect, render_template, request, send_file, session, url_for
from fpdf import FPDF
from werkzeug.utils import secure_filename

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_FOLDER = BASE_DIR / "uploads"
MODELS_DIR = BASE_DIR / "models"
ENCRYPTION_DIR = BASE_DIR / "encryption"
LOG_FILE = BASE_DIR / "app.log"
KEY_FILE = ENCRYPTION_DIR / "encryption.key"

ALLOWED_EXTENSIONS = {"pdf"}
MAX_CONTENT_LENGTH = 16 * 1024 * 1024
BLOOM_LEVELS = ["K1", "K2", "K3", "K4", "K5", "K6"]
OTP_TIMEOUT_SECONDS = 600
OTP_RATE_LIMIT_SECONDS = 60
MAX_OTP_ATTEMPTS = 3
SESSION_TIMEOUT_SECONDS = 3600
SHOW_TEST_OTP_ON_SCREEN = bool(os.getenv("SHOW_TEST_OTP_ON_SCREEN", "").lower() == "true")

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", secrets.token_hex(32))
app.config["UPLOAD_FOLDER"] = str(UPLOAD_FOLDER)
app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = bool(os.getenv("SESSION_COOKIE_SECURE", "").lower() == "true")
app.permanent_session_lifetime = timedelta(hours=1)

UPLOAD_FOLDER.mkdir(parents=True, exist_ok=True)
ENCRYPTION_DIR.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    filename=str(LOG_FILE),
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)

otp_storage = {}
otp_attempts = {}
otp_requests = {}
model = None
vectorizer = None


def require_login():
    if "user" not in session:
        flash("Please login to continue.", "error")
        return False
    return True


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def hash_password(plain_password):
    salt = os.getenv("AUTH_SALT", "paperwise-salt").encode("utf-8")
    return hashlib.pbkdf2_hmac("sha256", plain_password.encode("utf-8"), salt, 200000).hex()


def verify_password(input_password):
    configured_hash = os.getenv("APP_PASSWORD_HASH")
    if configured_hash:
        return hmac.compare_digest(hash_password(input_password), configured_hash)
    default_password = os.getenv("APP_PASSWORD", "paperwise123")
    return hmac.compare_digest(input_password, default_password)


def load_model_and_vectorizer():
    global model, vectorizer
    if model is not None and vectorizer is not None:
        return
    model = joblib.load(MODELS_DIR / "random_forest_model.pkl")
    vectorizer = joblib.load(MODELS_DIR / "tfidf_vectorizer.pkl")


def ensure_encryption_key():
    try:
        if not KEY_FILE.exists() or KEY_FILE.stat().st_size < 44:
            KEY_FILE.write_bytes(Fernet.generate_key())
            return
        Fernet(KEY_FILE.read_bytes())
    except Exception:
        KEY_FILE.write_bytes(Fernet.generate_key())


def get_cipher():
    ensure_encryption_key()
    return Fernet(KEY_FILE.read_bytes())


def encrypt_bytes(content):
    return get_cipher().encrypt(content)


def decrypt_bytes(content):
    return get_cipher().decrypt(content)


def extract_candidate_questions(pdf_path):
    raw_lines = []
    with pdfplumber.open(pdf_path) as pdf:
        for page in pdf.pages:
            page_text = page.extract_text() or ""
            raw_lines.extend(page_text.splitlines())

    candidates = []
    for line in raw_lines:
        cleaned = re.sub(r"\s+", " ", line).strip()
        if len(cleaned) < 12:
            continue
        cleaned = re.sub(r"^[\d\.\)\-\s]+", "", cleaned)
        if cleaned:
            candidates.append(cleaned)

    if len(candidates) < 8:
        merged_text = " ".join(raw_lines)
        sentence_split = re.split(r"(?<=[\.\?\!])\s+", merged_text)
        for sentence in sentence_split:
            cleaned = re.sub(r"\s+", " ", sentence).strip()
            if len(cleaned) >= 20:
                candidates.append(cleaned)

    deduped = list(dict.fromkeys(candidates))
    return deduped[:500]


def get_exam_meta_from_request():
    return {
        "college_name": request.args.get("college_name", "").strip(),
        "year_of_study": request.args.get("year_of_study", "").strip(),
        "semester": request.args.get("semester", "").strip(),
        "branch": request.args.get("branch", "").strip(),
        "subject": request.args.get("subject", "").strip(),
        "time_duration": request.args.get("time_duration", "").strip(),
        "marks": request.args.get("marks", "").strip(),
        "regulation": request.args.get("regulation", "").strip(),
    }


def predict_bloom_levels(question_bank):
    if not question_bank:
        raise ValueError("No usable content found in the uploaded PDF.")
    load_model_and_vectorizer()
    try:
        features = vectorizer.transform(question_bank).toarray()
        predictions = model.predict(features)
        df = pd.DataFrame({"Question": question_bank, "BloomLevel": predictions})
    except Exception as model_error:
        logging.warning("ML prediction failed, using rule-based fallback: %s", model_error)
        keyword_map = {
            "K1": ["define", "list", "state", "name", "what"],
            "K2": ["explain", "summarize", "describe", "differentiate"],
            "K3": ["apply", "solve", "use", "calculate", "demonstrate"],
            "K4": ["analyze", "compare", "contrast", "classify", "examine"],
            "K5": ["evaluate", "justify", "critique", "assess"],
            "K6": ["design", "create", "develop", "propose", "construct"],
        }
        fallback_levels = []
        for idx, question in enumerate(question_bank):
            q = question.lower()
            mapped = None
            for level, words in keyword_map.items():
                if any(word in q for word in words):
                    mapped = level
                    break
            if not mapped:
                mapped = BLOOM_LEVELS[idx % len(BLOOM_LEVELS)]
            fallback_levels.append(mapped)
        df = pd.DataFrame({"Question": question_bank, "BloomLevel": fallback_levels})
    df["BloomLevel"] = df["BloomLevel"].astype(str).str.upper().str.strip()
    return df


def select_questions_covering_all_levels(predicted_df):
    selected_rows = []
    # Ensure at least one question per Bloom level (when available).
    for level in BLOOM_LEVELS:
        level_rows = predicted_df[predicted_df["BloomLevel"] == level]
        if not level_rows.empty:
            selected_rows.append(level_rows.sample(n=1, random_state=random.randint(1, 99999)))

    remaining_needed = max(0, 12 - sum(len(x) for x in selected_rows))
    if remaining_needed > 0:
        pool = predicted_df.drop(index=pd.concat(selected_rows).index) if selected_rows else predicted_df
        if not pool.empty:
            selected_rows.append(pool.sample(n=min(remaining_needed, len(pool)), random_state=42))

    if not selected_rows:
        raise ValueError("Could not select questions from uploaded file.")

    selected = pd.concat(selected_rows).drop_duplicates(subset=["Question"]).reset_index(drop=True)
    selected.index = selected.index + 1
    return selected


def render_question_paper_pdf(question_df, output_path, exam_meta):
    pdf = FPDF()
    pdf.add_page()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_font("Arial", "B", size=11)
    pdf.cell(0, 7, txt=(exam_meta.get("subject") or "QUESTION PAPER"), ln=True, align="C")
    pdf.set_font("Arial", "B", size=12)
    pdf.cell(0, 7, txt=(exam_meta.get("college_name") or "COLLEGE NAME"), ln=True, align="C")
    pdf.set_font("Arial", size=10)
    course_line = (
        f"{exam_meta.get('year_of_study', 'Year')} Year "
        f"{exam_meta.get('semester', 'Semester')} Semester "
        f"{exam_meta.get('branch', 'Branch')}".strip()
    )
    regulation = exam_meta.get("regulation", "").strip()
    if regulation:
        course_line = f"{course_line}  ({regulation})"
    pdf.cell(0, 6, txt=course_line, ln=True, align="C")
    pdf.ln(2)
    pdf.cell(0, 6, txt=f"Time: {exam_meta.get('time_duration', '3 Hours')} mins", ln=False)
    pdf.cell(0, 6, txt=f"Max. Marks: {exam_meta.get('marks', '75')}", ln=True, align="R")
    pdf.ln(2)
    pdf.set_font("Arial", "B", size=11)
    pdf.cell(0, 7, txt="PART-A", ln=True, align="C")
    pdf.set_font("Arial", size=11)
    pdf.cell(0, 8, txt="Bloom's Taxonomy Coverage: K1 to K6", ln=True, align="C")
    pdf.ln(4)

    for idx, row in question_df.iterrows():
        line = f"Q{idx}. [{row['BloomLevel']}] {row['Question']}"
        safe_line = line.encode("latin-1", "replace").decode("latin-1")
        pdf.multi_cell(0, 8, txt=safe_line)
        pdf.ln(1)

    pdf.output(str(output_path))


def generate_and_encrypt_question_paper(source_pdf_path, user_email, exam_meta):
    questions = extract_candidate_questions(source_pdf_path)
    predicted_df = predict_bloom_levels(questions)
    selected_df = select_questions_covering_all_levels(predicted_df)

    timestamp = int(time.time())
    plain_pdf_path = UPLOAD_FOLDER / f"generated_{timestamp}_{secure_filename(user_email)}.pdf"
    encrypted_pdf_path = UPLOAD_FOLDER / f"generated_{timestamp}_{secure_filename(user_email)}.bin"

    render_question_paper_pdf(selected_df, plain_pdf_path, exam_meta)
    encrypted_pdf_path.write_bytes(encrypt_bytes(plain_pdf_path.read_bytes()))
    plain_pdf_path.unlink(missing_ok=True)
    return encrypted_pdf_path


def generate_otp():
    return f"{random.randint(100000, 999999)}"


def send_email(receiver_mail, subject, body):
    sender_mail = os.getenv("SMTP_EMAIL")
    sender_password = os.getenv("SMTP_PASSWORD")
    smtp_server = os.getenv("SMTP_SERVER", "smtp.gmail.com")
    smtp_port = int(os.getenv("SMTP_PORT", "587"))
    if not sender_mail or not sender_password:
        raise RuntimeError("SMTP credentials not configured.")

    msg = MIMEText(body)
    msg["Subject"] = subject
    msg["From"] = sender_mail
    msg["To"] = receiver_mail
    with smtplib.SMTP(smtp_server, smtp_port) as server:
        server.starttls()
        server.login(sender_mail, sender_password)
        server.sendmail(sender_mail, receiver_mail, msg.as_string())


def send_otp_email(receiver_mail, otp):
    send_email(receiver_mail, "OTP for Question Paper Download", f"Your OTP is: {otp}")


def is_rate_limited(email):
    now = time.time()
    if email in otp_requests and now - otp_requests[email] < OTP_RATE_LIMIT_SECONDS:
        return True
    otp_requests[email] = now
    return False


def cleanup_old_files():
    cutoff = time.time() - (48 * 3600)
    for file_path in UPLOAD_FOLDER.glob("*"):
        if file_path.is_file() and file_path.stat().st_mtime < cutoff:
            file_path.unlink(missing_ok=True)


@app.before_request
def secure_session_timeout():
    cleanup_old_files()
    login_time = session.get("login_time")
    if login_time and (time.time() - login_time > SESSION_TIMEOUT_SECONDS):
        session.clear()
        flash("Session expired. Please login again.", "error")
        return redirect(url_for("login"))


@app.route("/")
def index():
    return render_template("home.html")


@app.route("/home")
def home():
    return render_template("home.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "GET":
        return render_template("login.html")

    email = request.form.get("email", "").strip().lower()
    password = request.form.get("password", "")
    configured_email = os.getenv("APP_LOGIN_EMAIL", "yammanurusravani@gmail.com").strip().lower()
    allowed_emails_raw = os.getenv(
        "APP_ALLOWED_EMAILS",
        "yammanurusravani@gmail.com,sravaniyammanuru123@gmail.com",
    )
    allowed_emails = {e.strip().lower() for e in allowed_emails_raw.split(",") if e.strip()}

    if not email or not password:
        flash("Email and password are required.", "error")
        return redirect(url_for("login"))

    email_allowed = (email == configured_email) or (email in allowed_emails)
    password_ok = verify_password(password)
    if not email_allowed or not password_ok:
        logging.warning(
            "Failed login attempt for email=%s (email_allowed=%s, password_ok=%s, configured_email=%s)",
            email,
            email_allowed,
            password_ok,
            configured_email,
        )
        flash("Invalid credentials.", "error")
        return redirect(url_for("login"))

    session.clear()
    session["user"] = email
    session["login_time"] = time.time()
    session.permanent = True
    flash("Login successful.", "success")
    return redirect(url_for("contents"))


@app.route("/verify_token", methods=["POST"])
def verify_token():
    # Keeps existing frontend path compatible.
    return {"success": False, "message": "Token login is disabled. Use email/password login."}, 400


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out successfully.", "success")
    return redirect(url_for("login"))


@app.route("/dashboard")
def dashboard():
    if not require_login():
        return redirect(url_for("login"))
    return redirect(url_for("contents"))


@app.route("/about")
def about():
    return render_template("about.html")


@app.route("/contact")
def contact():
    return render_template("contact.html")


@app.route("/contents")
def contents():
    if not require_login():
        return redirect(url_for("login"))
    return render_template("contents.html")


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if not require_login():
        return redirect(url_for("login"))

    if request.method == "GET":
        session["exam_meta"] = get_exam_meta_from_request()
        return render_template("upload.html")

    if "file" not in request.files:
        flash("Please select a PDF file.", "error")
        return redirect(url_for("upload"))

    file = request.files["file"]
    if file.filename == "":
        flash("No file selected.", "error")
        return redirect(url_for("upload"))
    if not allowed_file(file.filename):
        flash("Only PDF files are allowed.", "error")
        return redirect(url_for("upload"))

    safe_name = f"input_{int(time.time())}_{secure_filename(file.filename)}"
    source_pdf_path = UPLOAD_FOLDER / safe_name
    try:
        file.save(source_pdf_path)
        exam_meta = session.get("exam_meta", {})
        encrypted_pdf_path = generate_and_encrypt_question_paper(source_pdf_path, session["user"], exam_meta)
        otp = generate_otp()
        otp_storage[session["user"]] = {
            "otp": otp,
            "otp_timestamp": time.time(),
            "download_timestamp": None,
            "encrypted_pdf_path": str(encrypted_pdf_path),
            "show_otp_fallback": False,
        }
        otp_attempts[session["user"]] = 0

        try:
            send_otp_email(session["user"], otp)
            otp_storage[session["user"]]["show_otp_fallback"] = False
            flash("OTP sent to your email.", "success")
        except Exception as email_error:
            logging.warning("Email OTP failed: %s", email_error)
            otp_storage[session["user"]]["show_otp_fallback"] = True
            flash("Email OTP unavailable. Showing OTP on this page for local testing.", "warning")

        return redirect(url_for("otp_verification"))
    except Exception as e:
        logging.exception("Upload processing failed: %s", e)
        flash("Failed to process PDF. Please try another valid PDF file.", "error")
        return redirect(url_for("upload"))
    finally:
        source_pdf_path.unlink(missing_ok=True)


@app.route("/otp", methods=["GET"])
def otp_verification():
    if not require_login():
        return redirect(url_for("login"))
    otp_info = otp_storage.get(session["user"], {})
    otp_value = otp_info.get("otp") if (SHOW_TEST_OTP_ON_SCREEN or otp_info.get("show_otp_fallback")) else None
    return render_template("otp_verification.html", otp=otp_value)


@app.route("/send_otp", methods=["POST"])
def send_otp_route():
    if not require_login():
        return redirect(url_for("login"))

    email = session["user"]
    otp_info = otp_storage.get(email)
    if not otp_info:
        flash("Generate a paper first, then request OTP.", "error")
        return redirect(url_for("upload"))

    if is_rate_limited(email):
        flash("OTP request is rate-limited. Please wait a minute.", "error")
        return redirect(url_for("otp_verification"))

    otp = generate_otp()
    otp_info["otp"] = otp
    otp_info["otp_timestamp"] = time.time()
    otp_info["download_timestamp"] = None
    otp_attempts[email] = 0
    otp_info["show_otp_fallback"] = False

    try:
        send_otp_email(email, otp)
        otp_info["show_otp_fallback"] = False
        flash("OTP sent successfully.", "success")
    except Exception as email_error:
        logging.warning("Resend OTP failed: %s", email_error)
        otp_info["show_otp_fallback"] = True
        flash("Email OTP unavailable. Showing OTP on this page for local testing.", "warning")

    return redirect(url_for("otp_verification"))


@app.route("/verify_otp", methods=["POST"])
def verify_otp():
    if not require_login():
        return redirect(url_for("login"))

    email = session["user"]
    user_otp = request.form.get("otp", "").strip()
    otp_info = otp_storage.get(email)

    if not otp_info:
        flash("OTP not generated. Please upload a PDF first.", "error")
        return redirect(url_for("upload"))

    if time.time() - otp_info["otp_timestamp"] > OTP_TIMEOUT_SECONDS:
        otp_storage.pop(email, None)
        flash("OTP expired. Please generate a new one.", "error")
        return redirect(url_for("upload"))

    otp_attempts[email] = otp_attempts.get(email, 0)
    if not hmac.compare_digest(user_otp, otp_info["otp"]):
        otp_attempts[email] += 1
        if otp_attempts[email] >= MAX_OTP_ATTEMPTS:
            otp_storage.pop(email, None)
            otp_attempts[email] = 0
            flash("Too many invalid OTP attempts. Start again.", "error")
            return redirect(url_for("upload"))
        flash("Invalid OTP.", "error")
        return redirect(url_for("otp_verification"))

    if otp_info.get("download_timestamp"):
        flash("Download link already used. Generate a new paper.", "error")
        return redirect(url_for("upload"))

    encrypted_path = Path(otp_info["encrypted_pdf_path"])
    if not encrypted_path.exists():
        flash("Generated paper is unavailable. Please regenerate.", "error")
        return redirect(url_for("upload"))

    try:
        decrypted_content = decrypt_bytes(encrypted_path.read_bytes())
        ready_path = UPLOAD_FOLDER / f"decrypted_{int(time.time())}.pdf"
        ready_path.write_bytes(decrypted_content)
        otp_info["download_timestamp"] = time.time()
        return send_file(ready_path, as_attachment=True, download_name="Question_Paper.pdf")
    except InvalidToken:
        logging.exception("Invalid encryption token while decrypting.")
        flash("Paper security check failed. Regenerate paper.", "error")
        return redirect(url_for("upload"))
    except Exception as e:
        logging.exception("Download decryption failed: %s", e)
        flash("Failed to decrypt/download paper.", "error")
        return redirect(url_for("upload"))


@app.route("/upload_page")
def upload_page():
    return redirect(url_for("upload"))


@app.route("/download_success")
def download_success():
    return render_template("download_success.html")


if __name__ == "__main__":
    ensure_encryption_key()
    # Disable the auto-reloader so runtime env vars
    # (SMTP creds, allowed emails) remain consistent.
    app.run(debug=True, use_reloader=False)
# PaperWise — Automatic Question Paper Generator

PaperWise is a Flask-based web app that generates a question paper from an uploaded PDF (textbook/questions), labels questions by Bloom’s taxonomy level (K1–K6), and produces a downloadable PDF.  
The generated paper is encrypted at rest and released only after OTP verification.

## Features

- PDF upload (text extraction via `pdfplumber`)
- Bloom’s taxonomy classification (ML model if compatible, rule-based fallback otherwise)
- Question selection to cover K1–K6
- Exam details form (college, year, semester, branch, subject, time, marks, regulation) printed in output PDF header
- OTP-protected download
- Encryption at rest using `cryptography` (Fernet)

## Run locally (Windows)

From the project folder:

```powershell
cd "C:\Users\yamma\Downloads\PaperWise-1\PaperWise-1"
.\.venv\Scripts\python.exe app.py
```

Open:

- `http://127.0.0.1:5000`

## Login

Login is email + password (configured via environment variables).

### Defaults

- Allowed emails include: `yammanurusravani@gmail.com`, `sravaniyammanuru123@gmail.com`
- Default password: `paperwise123`

### Configure (recommended)

Set these environment variables before running:

- `APP_LOGIN_EMAIL`: primary allowed email
- `APP_ALLOWED_EMAILS`: comma-separated allowed emails
- `APP_PASSWORD`: login password (or `APP_PASSWORD_HASH` for hashed)
- `SECRET_KEY`: Flask secret key

## OTP email (SMTP)

To send OTP to the login email address, configure:

- `SMTP_EMAIL`
- `SMTP_PASSWORD` (Gmail App Password recommended)
- `SMTP_SERVER` (e.g. `smtp.gmail.com`)
- `SMTP_PORT` (e.g. `587`)

If SMTP is not configured or fails, the app can fall back to showing OTP on the OTP page for local testing.

## Security notes

- Do **not** commit `.venv/`, `uploads/`, logs, or encryption keys — they are ignored by `.gitignore`.
- Use environment variables for all secrets (SMTP password, Flask secret key, etc.).


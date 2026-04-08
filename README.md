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

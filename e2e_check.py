import http.cookiejar
import re
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


def main():
    boundary = "----WebKitFormBoundary" + uuid.uuid4().hex
    pdf_bytes = Path("uploads/test_input.pdf").read_bytes()
    pre = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="test_input.pdf"\r\n'
        "Content-Type: application/pdf\r\n\r\n"
    ).encode("utf-8")
    post = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = pre + pdf_bytes + post

    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    opener.addheaders = [("User-Agent", "Mozilla/5.0")]

    login_data = urllib.parse.urlencode(
        {"email": "admin@paperwise.com", "password": "paperwise123"}
    ).encode("utf-8")
    login_response = opener.open("http://127.0.0.1:5000/login", data=login_data)
    print("login_url", login_response.geturl())

    upload_request = urllib.request.Request(
        "http://127.0.0.1:5000/upload",
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Content-Length": str(len(body)),
        },
    )
    upload_response = opener.open(upload_request)
    upload_html = upload_response.read().decode("utf-8", "ignore")
    print("upload_url", upload_response.geturl())

    otp_match = re.search(r"Testing OTP:</strong>\s*(\d{6})", upload_html)
    if not otp_match:
        raise RuntimeError("OTP not found in /upload response")
    otp = otp_match.group(1)
    print("otp", otp)

    verify_data = urllib.parse.urlencode({"otp": otp}).encode("utf-8")
    verify_response = opener.open("http://127.0.0.1:5000/verify_otp", data=verify_data)
    content = verify_response.read()
    print("verify_url", verify_response.geturl())
    print("content_type", verify_response.headers.get("Content-Type", ""))
    print("bytes", len(content))

    out_path = Path("uploads/e2e_downloaded_question_paper.pdf")
    out_path.write_bytes(content)
    print("saved", out_path.as_posix())


if __name__ == "__main__":
    main()

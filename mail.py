"""Sends email from the account set in .env."""
import os
import smtplib
import ssl
from email.message import EmailMessage


def send_code(to: str, code: str):
    """Emails a sign-up code. Raises OSError if that fails (smtplib's errors are OSErrors)."""
    sender = os.environ.get("SMTP_USER")
    if not sender:
        print(f"\n*** No email account in .env, so nothing was sent. Code for {to}: {code} ***\n", flush=True)
        return

    message = EmailMessage()
    message["Subject"] = f"{code} is your Revalue code"
    message["From"] = f"Revalue <{sender}>"
    message["To"] = to
    message.set_content(
        f"Your code is {code}\n\n"
        "Enter it in the Revalue app to finish signing up. It works for 15 minutes.\n\n"
        "If you did not sign up for Revalue, ignore this email. Never share the code with anyone.\n"
    )
    host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.environ.get("SMTP_PORT") or 465)
    with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
        server.login(sender, os.environ.get("SMTP_PASSWORD", ""))
        server.send_message(message)

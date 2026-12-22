"""Sends email from the account set in .env."""
import os
import smtplib
import ssl
from email.message import EmailMessage


def send_code(to: str, code: str, is_reset: bool):
    """Emails a code to sign up, or to reset a password. Raises OSError if that fails (smtplib's errors are OSErrors)."""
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
        f"Enter it in the Revalue app to {'set your new password' if is_reset else 'finish signing up'}. "
        "It works for 15 minutes.\n\n"
        "If this was not you, ignore this email and nothing will change. Never share the code with anyone.\n"
    )
    host = os.environ.get("SMTP_HOST") or "smtp.gmail.com"
    port = int(os.environ.get("SMTP_PORT") or 465)
    with smtplib.SMTP_SSL(host, port, timeout=15, context=ssl.create_default_context()) as server:
        server.login(sender, os.environ.get("SMTP_PASSWORD", ""))
        server.send_message(message)

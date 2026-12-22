import os
import tempfile

# Set before the app is imported, so tests never touch the real database or need a .env file.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="revalue-test-")
# Set but empty, so the values in .env are not used and no email is ever sent.
os.environ["COLLEGE_EMAIL_DOMAIN"] = os.environ["SMTP_USER"] = ""
os.environ["SECRET_KEY"] = "only-for-tests-" + "x" * 32

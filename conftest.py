import os
import tempfile

# Set before the app is imported, so tests never touch the real database or need a .env file.
os.environ["DATABASE_URL"] = "sqlite://"
os.environ["UPLOAD_DIR"] = tempfile.mkdtemp(prefix="revalue-test-")
os.environ["SECRET_KEY"] = "only-for-tests-" + "x" * 32

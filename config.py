import os

BASE = os.path.dirname(os.path.abspath(__file__))

DB_PATH = os.environ.get("EMP_DB", os.path.join(BASE, "emp.db"))
SECRET_KEY = os.environ.get("SECRET_KEY", "dev-secret-change-me")
TOKEN_AGE = 8 * 3600  # token validity in seconds

# The single pre-existing admin (created programmatically by init_db)
ADMIN_EMAIL = os.environ.get("ADMIN_EMAIL", "admin@emp.com")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin123")

# Redis: cache (db 0) + Celery broker (db 1) + Celery result backend (db 2)
REDIS_URL = os.environ.get("REDIS_URL", "redis://127.0.0.1:6379/0")
CELERY_BROKER = os.environ.get("CELERY_BROKER", "redis://127.0.0.1:6379/1")
CELERY_BACKEND = os.environ.get("CELERY_BACKEND", "redis://127.0.0.1:6379/2")
CACHE_TTL = 60  # seconds - cache expiry

# Output folders
EXPORT_DIR = os.path.join(BASE, "exports")
OUTBOX_DIR = os.path.join(BASE, "outbox")  # emails are saved here if SMTP is unavailable

# Mail (use MailHog / `python -m smtpd` style local server on port 1025 for demos)
SMTP_HOST = os.environ.get("SMTP_HOST", "127.0.0.1")
SMTP_PORT = int(os.environ.get("SMTP_PORT", "1025"))
MAIL_FROM = os.environ.get("MAIL_FROM", "emp@example.com")

# Optional Google Chat incoming-webhook URL for daily reminders
CHAT_WEBHOOK_URL = os.environ.get("CHAT_WEBHOOK_URL", "")

# Celery beat schedule (Asia/Kolkata)
REMINDER_HOUR = 8
REMINDER_MINUTE = 0
TIMEZONE = "Asia/Kolkata"

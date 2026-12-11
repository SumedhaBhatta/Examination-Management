"""Celery tasks + beat schedule.

Run (from the backend folder):
    celery -A tasks worker -l info            (add  -P solo  on Windows)
    celery -A tasks beat -l info
"""
from celery import Celery
from celery.schedules import crontab

import config
import jobs

celery = Celery("emp", broker=config.CELERY_BROKER, backend=config.CELERY_BACKEND)
celery.conf.timezone = config.TIMEZONE
celery.conf.beat_schedule = {
    # (a) daily examination reminder
    "daily-reminder": {
        "task": "tasks.daily_reminder_task",
        "schedule": crontab(hour=config.REMINDER_HOUR, minute=config.REMINDER_MINUTE),
    },
    # (b) monthly report - 1st day of every month
    "monthly-report": {
        "task": "tasks.monthly_report_task",
        "schedule": crontab(day_of_month=1, hour=config.REMINDER_HOUR, minute=30),
    },
}


@celery.task
def daily_reminder_task():
    return jobs.daily_reminders()


@celery.task
def monthly_report_task(year=None, month=None):
    return jobs.monthly_report(year, month)


@celery.task
def export_history_task(student_id):  # (c) user triggered async job
    return jobs.export_history(student_id)


@celery.task
def result_emails_task(exam_id):
    return jobs.result_emails(exam_id)

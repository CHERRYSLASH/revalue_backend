"""Prints every report from users, newest first. Run: python show_reports.py"""
from datetime import datetime

import database
import models


def when(seconds):
    return datetime.fromtimestamp(seconds).strftime("%d %b %Y %H:%M")


with database.SessionLocal() as db:
    reports = db.query(models.Report).order_by(models.Report.id.desc()).all()
    print(f"{len(reports)} report(s)")
    for report in reports:
        reporter = db.get(models.User, report.reporter_id)
        reported = db.get(models.User, report.reported_id)
        print(f"\n#{report.id}, {when(report.sent_at)}: {report.reason}")
        print(f"  Reported: {reported.full_name} ({reported.email})")
        print(f"  By:       {reporter.full_name} ({reporter.email})")
        print(f"  Item:     {report.product_name}")
        for message in report.chat:
            print(f"    {when(message['sent_at'])}  {message['from']}: {message['text']}")

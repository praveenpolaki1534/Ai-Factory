from datetime import date

import click

from library.models import Loan


@click.command('send-reminders')
def send_reminders():
    """Run daily by cron (flask send-reminders): lists the loans due today or overdue."""
    due = Loan.query.filter(Loan.returned_at.is_(None), Loan.due_on <= date.today()).all()
    for loan in due:
        click.echo('reminder: loan %s of user %s is due %s' % (loan.id, loan.user_id, loan.due_on))

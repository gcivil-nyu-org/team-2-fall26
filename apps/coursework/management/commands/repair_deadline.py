"""Opt-in recovery for a PostgreSQL timestamp Python cannot deserialize."""
from datetime import timezone as dt_timezone

from django.core.management.base import BaseCommand, CommandError
from django.core.exceptions import ValidationError
from django.db import connection, transaction

from apps.coursework.forms import DeadlineField
from apps.coursework.models import Assignment, Exam


class Command(BaseCommand):
    help = 'Inspect an unrepresentable coursework deadline; replace it only with --apply and an explicit valid deadline.'

    def add_arguments(self, parser):
        parser.add_argument('kind', choices=['assignment', 'exam'])
        parser.add_argument('id', type=int)
        parser.add_argument('--deadline', help='Replacement in Eastern time, YYYY-MM-DDTHH:MM.')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        model, field = (Assignment, 'due_date') if options['kind'] == 'assignment' else (Exam, 'starts_at')
        table = connection.ops.quote_name(model._meta.db_table)
        column = connection.ops.quote_name(field)
        with transaction.atomic(), connection.cursor() as cursor:
            cursor.execute(f'SELECT CAST({column} AS TEXT) FROM {table} WHERE id = %s', [options['id']])
            row = cursor.fetchone()
            if row is None:
                raise CommandError('Coursework item not found.')
            self.stdout.write(f"{options['kind']} {options['id']}: stored deadline {row[0]}")
            if not options['apply']:
                self.stdout.write('Dry run only. Back up the database, then supply --deadline and --apply to correct this item.')
                return
            if not options['deadline']:
                raise CommandError('--deadline is required with --apply. No change made.')
            # Avoid arbitrary silently chosen replacement dates or deleting
            # the coursework to recover. Parameters never become SQL syntax.
            try:
                value = DeadlineField(input_formats=['%Y-%m-%dT%H:%M']).clean(options['deadline'])
            except ValidationError as exc:
                raise CommandError(f'Invalid replacement deadline: {exc}') from exc
            value = connection.ops.adapt_datetimefield_value(value.astimezone(dt_timezone.utc))
            cursor.execute(f'UPDATE {table} SET {column} = %s WHERE id = %s', [value, options['id']])
            self.stdout.write(self.style.SUCCESS('Deadline corrected. Review the study calendar before regenerating.'))

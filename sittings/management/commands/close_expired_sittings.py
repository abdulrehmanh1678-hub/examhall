import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from sittings.services import close_expired


class Command(BaseCommand):
    help = "Finish and mark every sitting whose time is up. Pages do this too; this covers students who never return."

    def add_arguments(self, parser):
        parser.add_argument("--every", type=int, metavar="SECONDS", help="Keep running, once every so many seconds.")

    def handle(self, *args, **options):
        while True:
            closed = close_expired()
            if closed:
                self.stdout.write(f"Closed {closed}.")
            if not options["every"]:
                return
            time.sleep(options["every"])
            close_old_connections()

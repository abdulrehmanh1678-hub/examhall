from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError

from people.accounts import create_people
from people.models import School, User


class Command(BaseCommand):
    help = "Set up a school and its first admin account."

    def add_arguments(self, parser):
        parser.add_argument("name")
        parser.add_argument("--admin", required=True, metavar="FULL_NAME")
        parser.add_argument("--timezone", default="UTC", help="For example Asia/Karachi")

    def handle(self, *args, **options):
        school = School(name=options["name"], timezone=options["timezone"])
        try:
            school.full_clean()
        except ValidationError as error:
            raise CommandError(" ".join(error.messages)) from error
        school.save()
        _, [slip] = create_people(school, [options["admin"]], User.Role.ADMIN)
        self.stdout.write(f"{school.name} is ready.")
        self.stdout.write(f"Username: {slip.username}")
        self.stdout.write(f"Password: {slip.password} (they choose their own when they first sign in)")

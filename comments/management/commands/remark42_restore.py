"""Django management command to import/restore comments (native, Disqus, WordPress, Commento)."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from comments.services.migrator import MigratorError, import_by_provider
from sites_app.models import CommentSite


class Command(BaseCommand):
    help = "Import comments into a PyRemark42 site from native, Disqus, WordPress, or Commento"

    def add_arguments(self, parser):
        parser.add_argument("--site", required=True, help="Site ID or API key")
        parser.add_argument("--input", required=True, help="Input backup file path")
        parser.add_argument(
            "--provider",
            default="native",
            choices=["native", "remark", "disqus", "wordpress", "commento"],
            help="Import format provider (default: native)",
        )

    def handle(self, *args, **options):
        site = CommentSite.resolve(options["site"])
        if not site:
            raise CommandError(f"Active site {options['site']!r} not found")

        in_path = Path(options["input"])
        if not in_path.is_file():
            raise CommandError(f"Input file not found: {in_path}")

        try:
            count = import_by_provider(site, options["provider"], in_path.read_bytes())
        except MigratorError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {count} comments into {site.effective_site_id} ({options['provider']})"
            )
        )

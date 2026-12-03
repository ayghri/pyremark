"""Django management command to remap post URLs for a PyRemark42 site."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from comments.services.migrator import MigratorError, remap_site_urls
from sites_app.models import CommentSite


class Command(BaseCommand):
    help = "Remap post URLs for a PyRemark42 site using Remark42 URL remap rules"

    def add_arguments(self, parser):
        parser.add_argument("--site", required=True, help="Site ID or API key")
        parser.add_argument("--rules", required=True, help="Path to remap rules file")

    def handle(self, *args, **options):
        site = CommentSite.resolve(options["site"])
        if not site:
            raise CommandError(f"Active site {options['site']!r} not found")

        rules_path = Path(options["rules"])
        if not rules_path.is_file():
            raise CommandError(f"Rules file not found: {rules_path}")

        try:
            count = remap_site_urls(site, rules_path.read_text(encoding="utf-8"))
        except MigratorError as exc:
            raise CommandError(str(exc)) from exc

        self.stdout.write(self.style.SUCCESS(f"Remapped {count} pages on {site.effective_site_id}"))

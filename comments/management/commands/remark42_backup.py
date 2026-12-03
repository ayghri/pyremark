"""Django management command to export a site's comments in Remark42 native format."""

from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from comments.services.migrator import export_native_bytes
from sites_app.models import CommentSite


class Command(BaseCommand):
    help = "Export a PyRemark42 site to Remark42 native NDJSON (or .json.gz) backup format"

    def add_arguments(self, parser):
        parser.add_argument("--site", required=True, help="Site ID or API key")
        parser.add_argument("--output", required=True, help="Output file path (.json or .json.gz)")

    def handle(self, *args, **options):
        site = CommentSite.resolve(options["site"])
        if not site:
            raise CommandError(f"Active site {options['site']!r} not found")

        out_path = Path(options["output"])
        compress = out_path.suffix == ".gz"
        data = export_native_bytes(site, compress=compress)
        out_path.write_bytes(data)
        self.stdout.write(
            self.style.SUCCESS(f"Exported site {site.effective_site_id} to {out_path}")
        )

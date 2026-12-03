"""Management command to recalculate all page comment counts."""

from django.core.management.base import BaseCommand

from pages.models import Page


class Command(BaseCommand):
    help = "Recalculate comment counts for all pages"

    def handle(self, *args, **options):
        pages = Page.objects.all()
        count = pages.count()

        self.stdout.write(f"Recalculating counts for {count} pages...")

        for page in pages:
            old_count = page.comment_count
            page.update_comment_count()
            if page.comment_count != old_count:
                self.stdout.write(f"  {page.url[:50]}: {old_count} -> {page.comment_count}")

        self.stdout.write(self.style.SUCCESS("Done!"))

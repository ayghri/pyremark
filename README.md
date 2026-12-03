# PyRemark42

Self-hosted comment engine for Django implementing the [Remark42](https://remark42.com/) REST API and auth protocol.

## Quick start

```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt

cp .env.example .env
python manage.py makemigrations sites_app pages comments
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

1. Open `http://localhost:8000/admin/` and create a **Comment Site** (e.g. `site_id="remark"`).
2. Open `http://localhost:8000/` to test the demo page.

## Embed snippet

```html
<div id="remark42"></div>
<script>
  var remark_config = {
    host: "http://localhost:8000",
    site_id: "remark",
    components: ["embed"]
  };
</script>
<script src="http://localhost:8000/web/embed.js" defer></script>
```

## Documentation

Full usage guides, authentication setup, embedding options, API reference, management commands, and every configuration setting live in `docs/`:

```bash
pip install -e ".[docs]"
sphinx-build -b html docs docs/_build/html
```

Then open `docs/_build/html/index.html`.

## Testing

```bash
pip install -e ".[dev]"
pytest
ruff check .
```

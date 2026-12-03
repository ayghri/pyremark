Embedding & Formatting
======================

PyRemark42 exposes the same ``/web/*`` endpoints and ``window.remark_config`` contract as
Remark42.

Standard Comment Widget
-----------------------

Add a target container and configuration script to any HTML page:

.. code-block:: html

   <div id="remark42"></div>
   <script>
     var remark_config = {
       host: "https://comments.example.com",
       site_id: "remark",
       components: ["embed"],
       url: window.location.href,
       theme: "light",
       no_footer: false
     };
   </script>
   <script src="https://comments.example.com/web/embed.js" defer></script>

``remark_config`` Options
^^^^^^^^^^^^^^^^^^^^^^^^^

.. list-table::
   :header-rows: 1
   :widths: 22 15 63

   * - Option
     - Default
     - Description
   * - ``host``
     - *(required)*
     - Base URL of your PyRemark42 server (no trailing slash required).
   * - ``site_id``
     - *(required)*
     - ``site_id`` (or ``api_key``) of an active ``CommentSite``.
   * - ``url``
     - ``window.location.href``
     - Canonical URL identifying the comment thread / ``Page``.
   * - ``components``
     - ``["embed"]``
     - Components to load: ``"embed"``, ``"last-comments"``, and/or ``"counter"``.
   * - ``theme``
     - ``"light"``
     - ``"light"`` or ``"dark"``. Can also be switched dynamically at runtime via
       ``window.REMARK42.changeTheme("dark")`` (when using Remark42's compiled frontend) or
       by posting ``{ theme: "dark" }`` to the iframe.
   * - ``no_footer``
     - ``false``
     - Hide the widget footer links.
   * - ``page_title``
     - ``document.title``
     - Optional post title recorded on new comments and pages.

Last Comments Widget
--------------------

Display the most recent site-wide comments anywhere on your site:

.. code-block:: html

   <div class="remark42__last-comments" data-max="15"></div>
   <script>
     var remark_config = {
       host: "https://comments.example.com",
       site_id: "remark",
       components: ["last-comments"]
     };
   </script>
   <script src="https://comments.example.com/web/last-comments.js" defer></script>

Comment Counter
---------------

Show comment counts on index/listing pages using the batch ``POST /api/v1/counts`` API or
Remark42's ``counter.js`` component:

.. code-block:: html

   <span class="remark42__counter" data-url="https://blog.example.com/posts/hello/"></span>

Compiled Remark42 Frontend vs. Built-in Widget
----------------------------------------------

``/web/<filename>`` resolves frontend assets in the following order:

1. ``PYREMARK42_WEB_ROOT`` (if set to a directory containing compiled Remark42 assets).
2. Local ``remark42`` frontend build paths if present in the workspace.
3. PyRemark42's built-in zero-build fallback assets in ``static/js/`` (``embed.js``,
   ``remark.js``, ``last-comments.js``) and ``templates/widget/iframe.html``.

Template placeholders ``{% REMARK_URL %}`` and ``{% SITE_ID %}`` inside served HTML/JS/CSS
files are substituted automatically, and requests for ``*.js`` transparently fall back to
``*.mjs`` when using modern Remark42 builds.

Markdown & LaTeX Math
---------------------

Comments are authored in Markdown and rendered server-side via Python-Markdown, Pygments,
``latex2mathml``, and ``nh3`` sanitization:

- **Standard Markdown**: headings, lists, links, blockquotes, bold/italic, ``~~strikethrough~~``,
  tables, inline code, and fenced code blocks with Pygments highlighting (``class="chroma"``).
- **Auto-links**: bare ``http(s)://`` URLs are auto-linked and long display labels are
  shortened to 48 characters.
- **Relative link rejection**: Markdown link and image targets must begin with ``http://``,
  ``https://``, or ``mailto:``.
- **LaTeX math**: rendered server-side directly to native HTML5 MathML (no client-side
  JavaScript required):

  - Inline math: ``$f(x) = x^2$`` or ``\(f(x) = x^2\)``
  - Display (block) math: ``$$\int_0^1 x^2\,dx = \frac{1}{3}$$``, ``\[...\]``, or fenced
    ``math`` / ``latex`` code blocks
  - Currency values like ``$5 and $10`` and math inside code spans/blocks are left untouched.
  - MathML output is strictly sanitized against an explicit MathML tag/attribute allowlist.
- **Typographic quotes**: SmartyPants replacements are enabled by default and can be turned
  off per site with ``CommentSite.disable_fancy_text_formatting``.
- **Images**: rendered with ``loading="lazy"`` and optionally rewritten through the signed
  ``/api/v1/img`` proxy when ``PYREMARK42_EXTERNAL_IMAGE_PROXY=True``.

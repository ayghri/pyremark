"""Conformance tests ported from Remark42 store & service unit tests.

Sources:
- remark42/backend/app/store/formatter_test.go
- remark42/backend/app/store/comment_test.go
- remark42/backend/app/store/user_test.go
- remark42/backend/app/store/service/restricted_words_test.go
- remark42/backend/app/store/service/tree_test.go
- remark42/backend/app/store/service/title_test.go
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.core.cache import cache

from authentication.tokens import check_username, encode_id
from comments.services.formatting import (
    add_lazy_images,
    format_comment_text,
    sanitize_html,
    sanitize_text,
    sanitize_url,
    shorten_auto_links,
)
from comments.services.restricted_words import (
    _percent_decoded,
    _tokenize,
    _WildcardTrie,
    matches_restricted_words,
)
from comments.services.rss import comment_snippet
from comments.services.title import (
    MAX_TITLE_LEN,
    extract_html_title,
    fetch_page_title,
    is_url_domain_allowed,
)
from comments.services.tree import build_tree
from comments.services.voting import hash_value

REMARK42_ROOT = Path(__file__).resolve().parents[2] / "remark42" / "backend" / "app"


class TestUserConformance:
    """Port of store/user_test.go: EncodeID, HashIP, CheckUserName."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("myid", "6e34471f84557e1713012d64a7477c71bfdac631"),
            ("", "da39a3ee5e6b4b0d3255bfef95601890afd80709"),
            ("blah blah", "135a1e01bae742c4a576b20fd41a683f6483ca43"),
            (
                "da39a3ee5e6b4b0d3255bfef95601890afd80709",
                "da39a3ee5e6b4b0d3255bfef95601890afd80709",
            ),
        ],
    )
    def test_encode_id(self, raw, expected):
        assert encode_id(raw) == expected

    @pytest.mark.parametrize(
        ("ip", "hash_empty_secret", "hash_123456"),
        [
            (
                "127.0.0.1",
                "ae12fe3b5f129b5cc4cdd2b136b7b7947c4d2741",
                "dbc7c999343f003f189f70aaf52cc04443f90790",
            ),
            (
                "8.8.8.8",
                "8cee77c27e32a2b5aec95c29888ac9946618d9a2",
                "70a46afce9633f010b06e129b8ad08243a1c4da9",
            ),
            (
                "8cee77c27e32a2b5aec95c29888ac9946618d9a2",
                "8cee77c27e32a2b5aec95c29888ac9946618d9a2",
                "8cee77c27e32a2b5aec95c29888ac9946618d9a2",
            ),
        ],
    )
    def test_hash_ip_matches_remark42_hmac(self, ip, hash_empty_secret, hash_123456):
        assert hash_value(ip, secret="") == hash_empty_secret
        assert hash_value(ip, secret="123456") == hash_123456

    @pytest.mark.parametrize(
        ("name", "ok"),
        [
            ("abc", True),
            ("Ева", True),
            ("user_1", True),
            ("Ann-Marie O. Smith", True),
            ("a.b-c", True),
            ("Раз_Два  Три_34567", True),
            ("Я" * 33, True),
            ("Ж" * 64, True),
            ("x" * 64, True),
            ("ab", False),
            ("Ян", False),
            ("Ж" * 65, False),
            ("x" * 65, False),
            (" abc", False),
            ("abc ", False),
            ("   ", False),
            ("a\tbc", False),
            ("\tabc", False),
            ("abc\n", False),
            ("Ева\u00a0Ли", False),
            ("山田\u3000太郎", False),
            ("**blah", False),
            ("someone@example.com", False),
            ("a|bc", False),
            ("", False),
        ],
    )
    def test_check_username(self, name, ok):
        err = check_username(name)
        assert (err is None) is ok


class TestFormatterAndSanitizerConformance:
    """Port of store/formatter_test.go & store/comment_test.go."""

    @pytest.mark.parametrize(
        ("maximum", "inp", "expected"),
        [
            (32, "", ""),
            (32, "text", "text"),
            (32, "<p>asd</p>", "<p>asd</p>"),
            (
                5,
                '<a href="incorrect-url">incorrect-url</a>',
                '<a href="incorrect-url">incorrect-url</a>',
            ),
            (
                32,
                '<a href="https://blah.com">some text, not href</a>',
                '<a href="https://blah.com">some text, not href</a>',
            ),
            (
                32,
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
            ),
            (
                31,
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
                '<a href="https://blah.com/a/b/c/d?g=123#anc">https://blah.com/a/b/c/d?g=1...</a>',
            ),
            (
                15,
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
                '<a href="https://blah.com/a/b/c/d?g=123#anc">https://blah.com...</a>',
            ),
            (
                3,
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
                '<a href="https://blah.com/a/b/c/d?g=123#anc">https://blah.com...</a>',
            ),
            # 52 bytes, 36 unicode chars: shorter than 45 chars
            (
                45,
                '<a href="https://example.com/яяяяяяяяяяяяяяяя">'
                "https://example.com/яяяяяяяяяяяяяяяя</a>",
                '<a href="https://example.com/яяяяяяяяяяяяяяяя">'
                "https://example.com/яяяяяяяяяяяяяяяя</a>",
            ),
            (
                25,
                '<a href="https://example.com/яяяяяяяяяяяяяяяя">'
                "https://example.com/яяяяяяяяяяяяяяяя</a>",
                '<a href="https://example.com/яяяяяяяяяяяяяяяя">https://example.com/яя...</a>',
            ),
            (
                -1,
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
                '<a href="https://blah.com/a/b/c/d?g=123#anc">'
                "https://blah.com/a/b/c/d?g=123#anc</a>",
            ),
        ],
    )
    def test_shorten_auto_links(self, maximum, inp, expected):
        assert shorten_auto_links(inp, maximum) == expected

    def test_lazy_images_and_collapsed_details(self):
        out = add_lazy_images(
            'blah <img src="some.png"/> xxx <img src="http://example.com/pp2.jpg">'
        )
        assert out.count('loading="lazy"') == 2

        already = add_lazy_images('<img src="a.png" loading="lazy">')
        assert already.count("loading=") == 1

        # Collapsed <details><summary> survives markdown + sanitizer
        details_html = format_comment_text(
            "<details open><summary>Spoiler</summary>folded</details>"
        )
        assert "<details" in details_html
        assert "<summary>Spoiler</summary>" in details_html
        assert "folded" in details_html

        # Unknown tag stripped, keeping its text
        unknown = format_comment_text("<spoiler>folded</spoiler>")
        assert "<spoiler>" not in unknown
        assert "folded" in unknown

    @pytest.mark.parametrize(
        "hidden_payload",
        [
            '<svg><title><!-- </title><img src="http://attacker.example/h.png" --></title></svg>',
            '<svg><style><!-- </style><img src="http://attacker.example/h.png" --></style></svg>',
            "<svg><textarea><!-- </textarea>"
            '<img src="http://attacker.example/h.png" --></textarea></svg>',
            '<math><title><!-- </title><img src="http://attacker.example/h.png" --></title></math>',
            "<b>" * 520 + '<img src="http://attacker.example/h.png">',
        ],
    )
    def test_hidden_images_in_svg_math_are_stripped_or_lazy(self, hidden_payload):
        rendered = format_comment_text(hidden_payload)
        assert "<svg" not in rendered
        assert "<math" not in rendered
        assert rendered.count("<img") == rendered.count('loading="lazy"')

    def test_sanitize_xss_vectors_and_marks_ugc(self):
        xss = "blah <a href=\"javascript:alert('XSS1')\" onmouseover=\"alert('XSS2')\">XSS</a>"
        clean = sanitize_html(xss)
        assert "javascript:" not in clean
        assert "onmouseover" not in clean
        assert "blah" in clean and "XSS" in clean

        # Turkish dotted-I script bypass
        turkish = "<scrİpt>&lt;img src=x onerror=alert(1)&gt;"
        clean_tr = sanitize_html(turkish)
        assert "<scr" not in clean_tr.lower()
        assert "onerror" not in clean_tr or "&lt;img" in clean_tr

        # Links always get rel="nofollow ugc", replacing commenter's own rel
        for inp in [
            'see <a href="https://example.com">this</a>',
            '<a href="https://example.com" rel="author">this</a>',
        ]:
            out = sanitize_html(inp)
            assert 'rel="nofollow ugc"' in out
            assert 'rel="author"' not in out
            # Idempotent on second pass
            assert sanitize_html(out) == out

        # Tag balancing (unclosed & stray tags)
        balanced = sanitize_html("<div><h1><s>x")
        assert balanced == "<div><h1><s>x</s></h1></div>"
        assert sanitize_html(balanced) == balanced

        # sanitize_text strips scripts and tags cleanly
        assert sanitize_text("<script>alert()</script>something") == "something"
        assert sanitize_text("<a href=javascript:alert(1)//>xxx</a>") == "xxx"
        assert sanitize_text("https://example.com/blah") == "https://example.com/blah"

    @pytest.mark.parametrize(
        ("inp", "valid"),
        [
            ("https://radio-t.com/p/2021/03/23/prep-747/#remark42__comment-abc", True),
            ("mailto:user@example.com", True),
            ("javascript:alert(document.domain)//", False),
            ("<script>alert()</script>", False),
            ("https://radio-t.com/p/?a=b\nc", False),
            ("https://radio-t.com/p/?a=b\x01", False),
            ("//evil.example/path", False),
        ],
    )
    def test_sanitize_url_and_idempotency(self, inp, valid):
        out = sanitize_url(inp)
        if valid:
            assert out != ""
            assert sanitize_url(out) == out
        else:
            assert out == ""

    def test_comment_snippet_block_separation_and_truncation(self):
        assert comment_snippet("", 0) == ""
        assert (
            comment_snippet("<p>one</p><p>two</p><ul><li>three</li><li>four</li></ul>five<br/>six")
            == "one two three four five six"
        )
        assert comment_snippet("un<em>believ</em>able <code>co</code>de") == "unbelievable code"
        assert comment_snippet("<p>quoted</p><script>alert(1)</script>") == "quoted"
        assert comment_snippet("xyz12345 xxx", 5) == "xyz12..."


class TestRestrictedWordsConformance:
    """Port of store/service/restricted_words_test.go."""

    @pytest.mark.parametrize(
        ("inp", "expected"),
        [
            (
                "   word0 word1 word2, word3,,, !word4 !word5? word6-word7 word8",
                ["word0", "word1", "word2", "word3", "word4", "word5", "word6", "word7", "word8"],
            ),
            ("русский 中文 française ไทย", ["русский", "中文", "française", "ไทย"]),
            ("word", ["word"]),
            ("", []),
            ("\t\t\n\t \n\t \r\n    \t ,,, !#$%^&*()", []),
            ("👍", []),
        ],
    )
    def test_tokenize(self, inp, expected):
        assert _tokenize(inp) == expected

    @pytest.mark.parametrize(
        ("patterns", "should_match", "should_not_match"),
        [
            (["abc", "abb", "aab"], ["abc", "abb", "aab"], ["aaa", "aaaa", "a", "ab"]),
            (["abc", "*ck", "*z"], ["abc", "duck", "quack", "ck", "xyz"], ["quacker", "buzzer"]),
            (
                ["abc", "du*", "c*"],
                ["abc", "duck", "dungeon", "du", "cup"],
                ["bbc", "ddu", "scuba"],
            ),
            (
                ["abc", "*uc*", "*x*"],
                ["abc", "duck", "stuck", "uc", "wwxww", "xww", "wwx"],
                ["bbc", "duke"],
            ),
            (
                ["abc", "d*k", "st*ck"],
                ["abc", "duck", "dk", "stck", "stuck", "stiiick"],
                ["bbc", "adka", "st", "ck"],
            ),
            (["abc", "*a*a*"], ["abc", "safari", "banana", "aa"], ["bbc", "car", "a"]),
            (
                ["ложить", "при*", "*ий", "*бег*", "про*жа", "*ไ*ย*", "*請*请*"],
                [
                    "ложить",
                    "приклад",
                    "ихний",
                    "прибегать",
                    "пропажа",
                    "ไทย",
                    "ทไย",
                    "ไยท",
                    "請問请问",
                ],
                ["положить", "гранпри", "бийск", "請", "ยไท"],
            ),
        ],
    )
    def test_wildcard_trie(self, patterns, should_match, should_not_match):
        trie = _WildcardTrie()
        for p in patterns:
            trie.add_pattern(p)
        for tok in should_match:
            assert trie.check(tok) is True, f"expected {tok!r} to match {patterns}"
        for tok in should_not_match:
            assert trie.check(tok) is False, f"expected {tok!r} not to match {patterns}"

    @pytest.mark.parametrize(
        ("rendered_html", "expected"),
        [
            ("<p>What the duck is that?</p>\n", True),
            ("<p>What the du<b></b>ck is that?</p>\n", True),
            ("<p>What the <strong>du</strong>ck is that?</p>\n", True),
            ('<p>What the du<span class="w"></span>ck is that?</p>\n', True),
            ("<p>What the du<!-- -->ck is that?</p>\n", True),
            ("<p>What the du<wbr/>ck is that?</p>\n", True),
            ("<p>What the du<br/>ck is that?</p>\n", True),
            ("<p>What the qu<i></i>acker is that?</p>\n", True),
            ("<p>What the du\u00adck is that?</p>\n", True),
            ("<p>What the du&shy;ck is that?</p>\n", True),
            ("<p>What the du\u200bck is that?</p>\n", True),
            ("<p>What the du&#8203;ck is that?</p>\n", True),
            ("<p>What the du\u200dck is that?</p>\n", True),
            ("<p>What the du\u034fck is that?</p>\n", True),
            ("<p>What the du\ufe0fck is that?</p>\n", True),
            ("<p>What the d&#117;ck is that?</p>\n", True),
            ('<p><a href="https://duck.example.com/" rel="nofollow">link</a></p>\n', True),
            ('<p><img src="https://example.com/duck.png" alt="pic"/></p>\n', True),
            ('<pre><code><span class="nx">du</span><span class="nx">ck</span></code></pre>', True),
            ("<p>What the du ck is that?</p>\n", False),
            ("<p>What the du-ck is that?</p>\n", False),
            ("<p>What the du</p>\n\n<p>ck is that?</p>\n", False),
            ("<p>What the du<br/>\nck is that?</p>\n", False),
            ("<ul>\n<li>du</li>\n<li>ck</li>\n</ul>\n", False),
            ("<p>What the du&lt;b&gt;&lt;/b&gt;ck is that?</p>\n", False),
            ("<p>What the du&amp;shy;ck is that?</p>\n", False),
            ("<p>What the <b>dock</b> is that?</p>\n", False),
            ("<p>What the du\u0600ck is that?</p>\n", False),  # visible Arabic number sign
        ],
    )
    def test_match_rendered_text(self, rendered_html, expected):
        assert matches_restricted_words(["duck", "quack*"], rendered_html) is expected

    @pytest.mark.parametrize(
        ("rendered_html", "expected"),
        [
            ('<p><a href="https://example.com/%D1%83%D1%82%D0%BA%D0%B0">link</a></p>', True),
            ('<p><a href="https://%D1%83%D1%82%D0%BA%D0%B0.example.com/">link</a></p>', True),
            ('<p><img src="https://example.com/%D1%83%D1%82%D0%BA%D0%B0.png" alt="p"/></p>', True),
            ('<p><a href="https://example.com/d%75ck">link</a></p>', True),
            ('<p><a href="https://example.com/%D1%83%D1%82%D0%BA%D0%BE">link</a></p>', False),
            ('<p>100% sure, see <a href="https://example.com/d%75ck">link</a></p>', True),
            ('<p><a href="https://example.com/%D1%83%D1%82%D0%BA%D0%B0%D1">link</a></p>', True),
            ("<p>100% of 50%zz and %D1 alone, then %D1%83%D1</p>", False),
        ],
    )
    def test_match_percent_encoded_address(self, rendered_html, expected):
        assert matches_restricted_words(["duck", "утка"], rendered_html) is expected
        assert "dуck" in _percent_decoded("50%zz and %D1 alone, d%D1%83ck")


class TestTreeConformance:
    """Port of store/service/tree_test.go (including Remark42 testdata JSON fixtures)."""

    @staticmethod
    def _mk(
        cid: str,
        pid: str = "",
        ts: datetime.datetime | None = None,
        score: int = 0,
        controversy: float = 0.0,
        deleted: bool = False,
    ) -> dict:
        t = ts or datetime.datetime(2017, 12, 25, 19, 0, 0, tzinfo=datetime.timezone.utc)
        return {
            "data": {"id": cid, "pid": pid, "delete": deleted},
            "_id": cid,
            "_pid": pid,
            "_ts": t,
            "_score": score,
            "_controversy": controversy,
            "_deleted": deleted,
            "_pin": False,
        }

    @staticmethod
    def _extract_id_tree(nodes: list[dict]) -> list[dict]:
        res = []
        for n in nodes:
            entry: dict = {"id": n["comment"]["id"]}
            if n.get("replies"):
                entry["replies"] = TestTreeConformance._extract_id_tree(n["replies"])
            res.append(entry)
        return res

    def test_make_tree_matches_reference_fixture(self):
        fixture = REMARK42_ROOT / "store/service/testdata/tree.json"
        if not fixture.is_file():
            pytest.skip("remark42 reference testdata not present")
        ts = lambda m, s: datetime.datetime(2017, 12, 25, 19, m, s, tzinfo=datetime.timezone.utc)  # noqa: E731
        items = [
            self._mk("14", "1", ts(46, 14)),
            self._mk("1", "", ts(46, 1)),
            self._mk("2", "", ts(47, 2)),
            self._mk("11", "1", ts(46, 11)),
            self._mk("13", "1", ts(46, 13)),
            self._mk("12", "1", ts(46, 12)),
            self._mk("131", "13", ts(46, 31)),
            self._mk("132", "13", ts(46, 32)),
            self._mk("21", "2", ts(47, 21)),
            self._mk("22", "2", ts(47, 22)),
            self._mk("4", "", ts(47, 22)),
            self._mk("3", "", ts(47, 22)),
            self._mk("5", "", deleted=True),
            self._mk("6", "", deleted=True),
            self._mk("61", "6", deleted=True),
            self._mk("62", "6", deleted=True),
            self._mk("611", "61", deleted=True),
        ]
        nodes, _, _, _ = build_tree(items, "time", 0, "")
        ref = json.loads(fixture.read_text())
        assert self._extract_id_tree(nodes) == self._extract_id_tree(ref["comments"])

    def test_make_empty_subtree_pruning_matches_reference_fixture(self):
        fixture = REMARK42_ROOT / "store/service/testdata/tree_del.json"
        if not fixture.is_file():
            pytest.skip("remark42 reference testdata not present")
        ts = lambda m, s: datetime.datetime(2017, 12, 25, 19, m, s, tzinfo=datetime.timezone.utc)  # noqa: E731
        items = [
            self._mk("1", "", ts(46, 1)),
            self._mk("11", "1", ts(46, 11)),
            self._mk("111", "11", ts(46, 12)),
            self._mk("112", "11", deleted=True),
            self._mk("1121", "112", deleted=True),
            self._mk("1122", "112", deleted=True),
            self._mk("12", "12", deleted=True),
            self._mk("2", "", ts(47, 1)),
            self._mk("21", "2", deleted=True),
            self._mk("211", "21", deleted=True),
            self._mk("212", "21", deleted=True),
            self._mk("22", "2", ts(47, 2)),
            self._mk("221", "22", ts(47, 3)),
            self._mk("222", "22", ts(47, 4)),
            self._mk("223", "22", deleted=True),
            self._mk("224", "22", deleted=True),
            self._mk("2241", "223", ts(47, 5)),
            self._mk("3", "", ts(48, 1), deleted=True),
        ]
        nodes, _, _, _ = build_tree(items, "time", 0, "")
        ref = json.loads(fixture.read_text())
        assert self._extract_id_tree(nodes) == self._extract_id_tree(ref["comments"])

    def test_tree_sort_modes(self):
        ts = lambda m, s, us=0: datetime.datetime(  # noqa: E731
            2017, 12, 25, 19, m, s, us, tzinfo=datetime.timezone.utc
        )
        items = [
            self._mk("14", "1", ts(46, 14)),
            self._mk("132", "13", ts(46, 32)),
            self._mk("1", "", ts(46, 1), score=2, controversy=10),
            self._mk("2", "", ts(47, 2), score=3, controversy=5),
            self._mk("11", "1", ts(46, 11)),
            self._mk("13", "1", ts(46, 13)),
            self._mk("12", "1", ts(46, 14)),
            self._mk("131", "13", ts(50, 31)),
            self._mk("21", "2", ts(47, 21)),
            self._mk("22", "2", ts(47, 22)),
            self._mk("4", "", ts(47, 22), score=-2, controversy=7),
            self._mk(
                "19",
                "4",
                datetime.datetime(2019, 12, 25, 19, 46, 14, tzinfo=datetime.timezone.utc),
                deleted=True,
            ),
            self._mk("3", "", ts(47, 22, 100)),
            self._mk("6", "", ts(47, 22, 200)),
            self._mk("5", "", ts(47, 22, 150), deleted=True),
        ]
        top_ids = lambda sort: [n["comment"]["id"] for n in build_tree(items, sort, 0, "")[0]]  # noqa: E731

        assert top_ids("+active")[0] == "2"
        assert top_ids("-active")[0] == "1"
        assert top_ids("+time")[0] == "1"
        assert top_ids("-time")[0] == "6"
        assert top_ids("score")[:4] == ["4", "3", "6", "1"]
        assert top_ids("+score")[0] == "4"
        assert top_ids("-score")[:4] == ["2", "1", "3", "6"]
        assert top_ids("+controversy")[:5] == ["3", "6", "2", "4", "1"]
        assert top_ids("-controversy")[:4] == ["1", "4", "2", "3"]
        assert top_ids("undefined")[0] == "1"

    @pytest.mark.parametrize(
        ("limit", "offset_id", "want_nodes", "want_left", "want_last"),
        [
            (0, "", ["c1", "c2", "c3", "c4"], 0, ""),
            (3, "", ["c1"], 6, "c1"),
            (2, "", ["c1"], 6, "c1"),
            (4, "", ["c1"], 6, "c1"),
            (5, "", ["c1", "c2"], 4, "c2"),
            (6, "", ["c1", "c2", "c3"], 3, "c3"),
            (9, "", ["c1", "c2", "c3", "c4"], 0, "c4"),
            (100, "", ["c1", "c2", "c3", "c4"], 0, "c4"),
            (0, "c1", ["c2", "c3", "c4"], 0, ""),
            (0, "c4", [], 0, ""),
            (5, "c4", [], 0, ""),
            (0, "missing", ["c1", "c2", "c3", "c4"], 0, ""),
            (2, "c1", ["c2"], 4, "c2"),
            (3, "c2", ["c3"], 3, "c3"),
        ],
    )
    def test_make_tree_limit_and_offset(self, limit, offset_id, want_nodes, want_left, want_last):
        ts = lambda sec: datetime.datetime(2017, 12, 25, 19, 0, sec, tzinfo=datetime.timezone.utc)  # noqa: E731
        items = [
            self._mk("c1", "", ts(1)),
            self._mk("c1a", "c1", ts(11)),
            self._mk("c1b", "c1", ts(12)),
            self._mk("c2", "", ts(2)),
            self._mk("c2a", "c2", ts(21)),
            self._mk("c3", "", ts(3)),
            self._mk("c4", "", ts(4)),
            self._mk("c4a", "c4", ts(41)),
            self._mk("c4a1", "c4a", ts(42)),
        ]
        nodes, left, last, _ = build_tree(items, "+time", limit, offset_id)
        assert [n["comment"]["id"] for n in nodes] == want_nodes
        assert left == want_left
        assert last == want_last


class TestTitleExtractorConformance:
    """Port of store/service/title_test.go."""

    @pytest.mark.parametrize(
        ("html_doc", "expected"),
        [
            ("<html><title>blah 123</title><body> 2222</body></html>", "blah 123"),
            ("<html><title>blah 123 ", "blah 123"),
            ("<html><title>\n\n  blah 123 \n ", "blah 123"),
            ("<html><body> 2222</body></html>", ""),
            ("<html><head><title></title></head><body> 2222</body></html>", ""),
            (
                "<html><title>" + "a" * (MAX_TITLE_LEN + 100) + "</title></html>",
                "a" * MAX_TITLE_LEN,
            ),
            (
                "<html><title>" + "ы" * (MAX_TITLE_LEN + 100) + "</title></html>",
                "ы" * MAX_TITLE_LEN,
            ),
            (
                "<html><title>" + "a" * (MAX_TITLE_LEN - 1) + " bbb</title></html>",
                "a" * (MAX_TITLE_LEN - 1),
            ),
        ],
    )
    def test_extract_html_title(self, html_doc, expected):
        assert extract_html_title(html_doc) == expected

    @pytest.mark.parametrize(
        ("url", "allowed"),
        [
            ("http://example.com/post", True),
            ("http://www.example.com/post", True),
            ("http://a.b.example.com:8080/post", True),
            ("http://EXAMPLE.com/post", True),
            ("http://Www.Example.COM/post", True),
            ("http://NOTexample.com/post", False),
            ("http://RADIO-T.com/post", True),
            ("http://rad\u0130o-t.com/post", False),  # Turkish dotted capital I
            ("http://radio-t.\u212aom/post", False),  # Kelvin sign
            ("http://127.0.0.1:8080/post", True),
            ("http://[2001:db8::1]:8080/post", True),
            ("http://notexample.com/post", False),
            ("http://example.com.evil.org/post", False),
            ("http://10.0.0.1/post", False),
            ("http://[2001:db8::2]/post", False),
            ("http://[2001:db8::2%25.example.com]:9000/post", False),
            ("http://[2001:db8::2%25example.com]/post", False),
            ("http://[2001:db8::2%25.127.0.0.1]/post", False),
            ("http://[2001:db8::1%25.example.com]/post", False),
            ("http://[::ffff:10.0.0.1%25.example.com]/post", False),
        ],
    )
    def test_allowed_domains(self, url, allowed):
        domains = ["example.com", "radio-t.com", "radio-t.kom", "127.0.0.1", "2001:db8::1"]
        assert is_url_domain_allowed(url, domains) is allowed

    def test_fetch_page_title_caching_ssrf_and_redirects(self):
        cache.clear()
        # Private IP blocked even when 127.0.0.1 is in allowed_domains (SSRF guard)
        with pytest.raises(ValueError, match="private address"):
            fetch_page_title("http://127.0.0.1/secret", ["127.0.0.1"])

        # Redirect to disallowed domain rejected without fetching target
        redir_resp = MagicMock(status_code=302, headers={"Location": "https://evil.org/p"})
        with (
            patch("comments.services.title.is_public_host", return_value=True),
            patch("comments.services.title.requests.get", return_value=redir_resp) as mget,
        ):
            with pytest.raises(ValueError, match="not allowed"):
                fetch_page_title("https://example.com/redir", ["example.com"])
            assert mget.call_count == 1

        # Successful fetch is cached and subsequent calls hit cache (1 HTTP request)
        ok_resp = MagicMock(status_code=200, encoding="utf-8", headers={})
        ok_resp.iter_content.return_value = [b"<html><title>\n  Cached Title \n</title></html>"]
        with (
            patch("comments.services.title.is_public_host", return_value=True),
            patch("comments.services.title.requests.get", return_value=ok_resp) as mget,
        ):
            assert fetch_page_title("https://example.com/good", ["example.com"]) == "Cached Title"
            assert fetch_page_title("https://example.com/good", ["example.com"]) == "Cached Title"
            assert mget.call_count == 1

        # Blank title is rejected and failure is cached
        blank_resp = MagicMock(status_code=200, encoding="utf-8", headers={})
        blank_resp.iter_content.return_value = [b"<html><title>  \n  </title></html>"]
        with (
            patch("comments.services.title.is_public_host", return_value=True),
            patch("comments.services.title.requests.get", return_value=blank_resp) as mget,
        ):
            with pytest.raises(ValueError):
                fetch_page_title("https://example.com/blank", ["example.com"])
            with pytest.raises(ValueError):
                fetch_page_title("https://example.com/blank", ["example.com"])
            assert mget.call_count == 1

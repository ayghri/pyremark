"""Conformance tests ported from Remark42 migrator tests using Remark42's real testdata.

Sources:
- remark42/backend/app/migrator/mapper_test.go
- remark42/backend/app/migrator/disqus_test.go
- remark42/backend/app/migrator/wordpress_test.go
- remark42/backend/app/migrator/commento_test.go
"""

from __future__ import annotations

from pathlib import Path

import pytest

from comments.models import PyRemark42Comment
from comments.services.migrator import (
    MigratorError,
    URLMapper,
    import_commento,
    import_disqus,
    import_wordpress,
)
from pages.models import Page

MIGRATOR_TESTDATA = (
    Path(__file__).resolve().parents[2] / "remark42" / "backend" / "app" / "migrator" / "testdata"
)


class TestURLMapperConformance:
    """Port of migrator/mapper_test.go."""

    def test_url_mapping_exact_and_prefix(self):
        rules = """
https://radio-t.com* https://www.radio-t.com*
https://radio-t.com/p/2018/09/22////podcast-616/ https://www.radio-t.com/p/2018/09/22/podcast-616/
https://radio-t.com/p/2018/09/22/podcast-616/?with_query=1 https://www.radio-t.com/p/2018/09/22/podcast-616/
"""
        mapper = URLMapper(rules)
        assert mapper.map_url("https://any.com/post/1/") == "https://any.com/post/1/"
        assert mapper.map_url("https://radio-t.co") == "https://radio-t.co"
        assert (
            mapper.map_url("https://radio-t.com/p/2018/09/22////podcast-616/")
            == "https://www.radio-t.com/p/2018/09/22/podcast-616/"
        )
        assert (
            mapper.map_url("https://radio-t.com/p/2018/09/22/podcast-616/?with_query=1")
            == "https://www.radio-t.com/p/2018/09/22/podcast-616/"
        )
        assert (
            mapper.map_url("https://radio-t.com/p/post/123/")
            == "https://www.radio-t.com/p/post/123/"
        )

    def test_prefers_longest_prefix_and_bare_wildcard(self):
        mapper = URLMapper(
            "https://a.com/* https://x.com/*\nhttps://a.com/blog/* https://y.com/*\n"
        )
        assert mapper.map_url("https://a.com/blog/1") == "https://y.com/1"
        assert mapper.map_url("https://a.com/about") == "https://x.com/about"

        bare = URLMapper("* https://z.com/*")
        assert bare.map_url("https://a.com/1") == "https://z.com/https://a.com/1"

    @pytest.mark.parametrize(
        ("rules", "expect_error"),
        [
            ("https://radio-t.com ", True),
            ("https://radio-t.com https://radio-t.com https://radio-t.com", True),
            ("https://radio-t.com https://radio-t.com\n https://radio-t.com", True),
            ("https://radio-t.com   \n https://radio-t.com https://radio-t.com", True),
            ("https://radio-t.com* https://www.radio-t.com*", False),
            (
                "https://radio-t.com/p/2018/09/22/podcast-616/?with_query=1 "
                "https://www.radio-t.com/p/2018/09/22/podcast-616/",
                False,
            ),
            (
                "https://any.com/p/111 https://any.com/p/222   \n "
                "https://any.com/p/333 https://any.com/p/222   \n",
                False,
            ),
        ],
    )
    def test_url_mapper_validation(self, rules, expect_error):
        if expect_error:
            with pytest.raises(MigratorError):
                URLMapper(rules)
        else:
            assert URLMapper(rules) is not None


def _read_fixture(name: str) -> bytes:
    path = MIGRATOR_TESTDATA / name
    if not path.is_file():
        pytest.skip(f"remark42 reference fixture {name} not present")
    return path.read_bytes()


@pytest.mark.django_db
class TestDisqusMigratorConformance:
    """Port of migrator/disqus_test.go using Remark42's testdata XML exports."""

    def test_disqus_import_fixture(self, comment_site):
        raw = _read_fixture("disqus.xml")
        size = import_disqus(comment_site, raw)
        # 4 normal comments + 1 spam deleted placeholder
        assert size == 5

        active = PyRemark42Comment.objects.filter(page__site=comment_site, is_deleted=False)
        deleted = PyRemark42Comment.objects.filter(page__site=comment_site, is_deleted=True)
        assert active.count() == 4
        assert deleted.count() == 1
        assert deleted.first().author_id == "deleted"

        c0 = PyRemark42Comment.objects.get(page__site=comment_site, external_id="299619020")
        assert c0.comment.startswith("<p>The quick brown fox")
        assert c0.remark_parent_id == ""
        assert c0.page.url == "https://radio-t.com/p/2011/03/05/podcast-229/"
        assert c0.user_name == "Alexander Blah"
        assert c0.author_id == "disqus_328c8b68974aef73785f6b38c3d3fedfdf941434"
        assert c0.imported is True

        assert Page.objects.filter(site=comment_site).count() == 2

    def test_disqus_deleted_thread_fixture(self, comment_site):
        raw = _read_fixture("disqus-deleted-thread.xml")
        import_disqus(comment_site, raw)
        active = PyRemark42Comment.objects.filter(page__site=comment_site, is_deleted=False)
        assert active.count() == 2
        c = PyRemark42Comment.objects.get(page__site=comment_site, external_id="299986072")
        assert c.user_name == "No Username"
        assert c.author_id == "disqus_62e24ea213756cda0339e1074819f15e25214361"

    def test_disqus_deleted_post_fixture(self, comment_site):
        raw = _read_fixture("disqus-deleted-post.xml")
        import_disqus(comment_site, raw)
        active = PyRemark42Comment.objects.filter(page__site=comment_site, is_deleted=False)
        assert active.count() == 3
        c = PyRemark42Comment.objects.get(page__site=comment_site, external_id="299744309")
        assert c.user_name == "mikhail"
        assert c.author_id == "disqus_1b6709749c0cab163db9070cc4edf3322b398d8c"

    @pytest.mark.parametrize(
        "extra_field",
        [
            "<createdAt>2011-03-07 20:46:25</createdAt>",
            "<isClosed>no</isClosed>",
            "<author><isAnonymous>no</isAnonymous></author>",
        ],
    )
    def test_disqus_ignores_malformed_unread_thread_fields(self, comment_site, extra_field):
        xml = f"""<?xml version="1.0" encoding="utf-8"?>
<disqus xmlns="http://disqus.com" xmlns:dsq="http://disqus.com/disqus-internals">
  <thread dsq:id="1">
    <link>https://example.com/1</link><title>post 1</title>{extra_field}<isDeleted>false</isDeleted>
  </thread>
  <post dsq:id="11">
    <message>first</message><createdAt>2011-08-31T15:16:29Z</createdAt>
    <author><name>user</name><username>user</username></author>
    <thread dsq:id="1"/><isDeleted>false</isDeleted><isSpam>false</isSpam>
  </post>
</disqus>""".encode()
        assert import_disqus(comment_site, xml) == 1
        c = PyRemark42Comment.objects.get(page__site=comment_site, external_id="11")
        assert c.post_title == "post 1"


@pytest.mark.django_db
class TestWordPressAndCommentoMigratorConformance:
    """Port of migrator/wordpress_test.go and migrator/commento_test.go."""

    @pytest.mark.parametrize(
        ("comment_type", "expected_count"),
        [
            ("", 1),
            ("comment", 1),
            ("review", 1),
            ("pingback", 0),
            ("trackback", 0),
            ("order_note", 0),
            ("webhook_delivery", 0),
        ],
    )
    def test_wordpress_reader_comment_types(self, comment_site, comment_type, expected_count):
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:wp="http://wordpress.org/export/1.2/">
  <channel><wp:wxr_version>1.2</wp:wxr_version>
    <item><title>Post</title><link>https://example.com/p1</link>
      <wp:comment>
        <wp:comment_id>1</wp:comment_id><wp:comment_author>A</wp:comment_author>
        <wp:comment_date_gmt>2020-01-01 10:00:00</wp:comment_date_gmt>
        <wp:comment_content>text</wp:comment_content>
        <wp:comment_approved>1</wp:comment_approved>
        <wp:comment_type>{comment_type}</wp:comment_type>
        <wp:comment_parent>0</wp:comment_parent>
      </wp:comment>
    </item>
  </channel>
</rss>""".encode()
        assert import_wordpress(comment_site, xml) == expected_count

    def test_wordpress_reply_to_skipped_pingback_becomes_top_level(self, comment_site):
        xml = b"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:wp="http://wordpress.org/export/1.2/">
  <channel><wp:wxr_version>1.2</wp:wxr_version>
    <item><title>Post</title><link>https://example.com/rp</link>
      <wp:comment>
        <wp:comment_id>13</wp:comment_id><wp:comment_author>Ping</wp:comment_author>
        <wp:comment_date_gmt>2010-07-21 14:02:08</wp:comment_date_gmt>
        <wp:comment_content>ping</wp:comment_content>
        <wp:comment_approved>1</wp:comment_approved><wp:comment_type>pingback</wp:comment_type>
        <wp:comment_parent>0</wp:comment_parent>
      </wp:comment>
      <wp:comment>
        <wp:comment_id>14</wp:comment_id><wp:comment_author>SuperUser3</wp:comment_author>
        <wp:comment_date_gmt>2010-08-18 15:19:14</wp:comment_date_gmt>
        <wp:comment_content>Reply to pingback</wp:comment_content>
        <wp:comment_approved>1</wp:comment_approved><wp:comment_type></wp:comment_type>
        <wp:comment_parent>13</wp:comment_parent>
      </wp:comment>
    </item>
  </channel>
</rss>"""
        assert import_wordpress(comment_site, xml) == 1
        c = PyRemark42Comment.objects.get(page__site=comment_site, external_id="14")
        assert c.remark_parent_id == ""
        assert c.author_id == "wordpress_75b2b81081f82495d7af26759e67af6554ffda4a"

    def test_commento_import_fixture(self, comment_site):
        raw = _read_fixture("commento.json")
        assert import_commento(comment_site, raw) == 3

        reply = PyRemark42Comment.objects.get(
            page__site=comment_site,
            external_id="ea5f7bcd6ac9bb7b657f7d0569831104e1bcf9c253d03c1e16bf9654c49a5ce9",
        )
        parent = PyRemark42Comment.objects.get(
            page__site=comment_site,
            external_id="7d77e39fcd813241d6281478cc8f21ab5f807d043c750bc1a936bc23b34fb854",
        )
        assert reply.parent_id == parent.id
        assert reply.user_name == "Saturnin Uf"
        assert reply.author_id == "commento_35369aeb6ac5255de30410a0f86dc71eb9c6d0ca"
        assert reply.page.url == "https://example.com/blog/post/1"

        anon = PyRemark42Comment.objects.get(
            page__site=comment_site,
            external_id="e7069a7dfcfaed43caf62300a9b0edb1c124ad79d0f5887c93649c15d7f69945",
        )
        assert anon.user_name == "Anonymous"
        assert anon.author_id == "commento_0a92fab3230134cca6eadd9898325b9b2ae67998"
        assert anon.page.url == "https://example.com/blog/post/2"
        assert Page.objects.filter(site=comment_site).count() == 2

    @pytest.mark.parametrize(
        ("extra_comment", "extra_commenter"),
        [
            ("", ', "joinDate": "2020-01-30 10:00:00"'),
            ("", ', "isModerator": "no"'),
            (', "score": 1.5', ""),
            (', "direction": "up"', ""),
            (', "html": 1', ""),
        ],
    )
    def test_commento_ignores_malformed_unread_fields(
        self, comment_site, extra_comment, extra_commenter
    ):
        payload = (
            '{"version": 1, "comments": [{"commentHex": "c1", "domain": "example.com", '
            '"url": "/post", "commenterHex": "u1", "markdown": "text", "parentHex": "root", '
            f'"creationDate": "2020-01-30T10:00:00Z"{extra_comment}}}], '
            f'"commenters": [{{"commenterHex": "u1", "name": "user"{extra_commenter}}}]}}'
        ).encode()
        assert import_commento(comment_site, payload) == 1
        assert (
            PyRemark42Comment.objects.get(page__site=comment_site, external_id="c1").user_name
            == "user"
        )

import contextlib
import importlib.util
import io
import json
import re
import urllib.parse
import pathlib
import sys
import unittest

HACK = pathlib.Path(__file__).resolve().parents[1]
SYNC = HACK / "freshrss_sync.py"
OPML_PATH = HACK / "freshrss" / "feeds.opml"

spec = importlib.util.spec_from_file_location("freshrss_sync", SYNC)
mod = importlib.util.module_from_spec(spec)
sys.modules["freshrss_sync"] = mod
spec.loader.exec_module(mod)

RSS = ('<?xml version="1.0"?><rss><channel><title>t</title>'
       '<item><title>a</title><link>https://a.test/post</link></item></channel></rss>')
ARTICLE = ('<html><body><main><article id="the-news" class="_6wrZ7G_content"><div id="content">'
           '<p class="entry-content">the body of the article</p>'
           '</div></article></main>'
           '<div class="woocommerce-product-gallery">photo</div>'
           '<h1 class="elementor-widget-woocommerce-product-title">kit</h1>'
           '<p class="elementor-widget-woocommerce-product-stock">stock</p>'
           '<p class="elementor-widget-woocommerce-product-price">price</p>'
           '<div class="post-content">post</div><pre>mail</pre>'
           '<div class="prose">prose</div><div id="docContent">docs</div>'
           '<div class="_6wrZ7G_details"><img src="hero.png"/></div>'
           '<div class="pga-docbody">notes</div>'
           '</body></html>')
DEAD = '<html><body><div class="unrelated">nothing selected here</div></body></html>'


def serve(page=ARTICLE, fail=()):
    """Answer each OPML URL with a document of its kind, and every article URL with `page`."""
    feeds = {f.url: f for f in mod.parse_opml(OPML_PATH.read_text())}

    def transport(method, url, headers=None, data=None):
        if url in fail:
            return 500, ""
        feed = feeds.get(url)
        if feed is None:
            return 200, page
        if feed.kind == "xpath":
            item = dict(feed.settings).get("xPathItem", "")
            match = re.search(r"@href,\s*'([^']*)'", item)
            if not match:
                return 200, page
            return 200, (f'<html><body><div class="__article-info">'
                         f'<a href="{match.group(1)}article-1">newest</a>'
                         '</div></body></html>')
        return 200, RSS
    return transport


class ParseTests(unittest.TestCase):
    def test_the_shipped_opml_yields_101_feeds_in_six_categories(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        self.assertEqual(len(feeds), 101)
        self.assertEqual({f.category for f in feeds},
                         {"Jeux", "Dev", "IA", "Boutiques", "Veille", "Homelab"})

    def test_a_query_string_survives_parsing(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        rog = next(f for f in feeds if f.title.startswith("Rise of Gunpla"))
        self.assertEqual(rog.url, "https://riseofgunpla.com/feed?post_type=product")

    def test_an_xpath_feed_uses_its_html_url_and_is_marked(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        anth = next(f for f in feeds if f.title == "Anthropic / Claude")
        self.assertEqual(anth.kind, "xpath")
        self.assertEqual(anth.url, "https://www.anthropic.com/news")

    def test_a_duplicate_url_keeps_the_first_category(self):
        text = """<opml><body>
          <outline text="Jeux"><outline type="rss" text="A" xmlUrl="https://a.test/feed/"/></outline>
          <outline text="Dev"><outline type="rss" text="A again" xmlUrl="https://a.test/feed"/></outline>
        </body></opml>"""
        feeds = mod.parse_opml(text)
        self.assertEqual(len(feeds), 1)
        self.assertEqual(feeds[0].category, "Jeux")

    def test_the_xpath_feeds_carry_their_selectors_for_import(self):
        text = OPML_PATH.read_text()
        self.assertEqual(text.count("frss:xPathItem="), 14)
        self.assertIn('xmlns:frss="https://freshrss.org/opml"', text)

    def test_twenty_two_feeds_carry_a_full_content_selector(self):
        text = OPML_PATH.read_text()
        self.assertEqual(text.count("frss:cssFullContent="), 22)

    def test_command_code_filters_to_the_goat_plan_and_litellm_tracks_project_releases(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        cc = next(f for f in feeds if f.title == "Command Code")
        llm = next(f for f in feeds if f.title == "LiteLLM")
        self.assertEqual(cc.kind, "xpath")
        self.assertIn("'GOAT'", dict(cc.settings)["xPathItem"])
        self.assertEqual(llm.url, "https://github.com/BerriAI/litellm/releases.atom")

    def test_topic_filters_travel_in_the_opml_as_auto_read_actions(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        by_title = {f.title: f for f in feeds}
        self.assertIn("Opus", dict(by_title["Anthropic / Claude"].settings)["xPathItem"])
        self.assertIn("Resident Evil", dict(by_title["Resident Evil"].settings)["filtersActionRead"])
        for title in ("OpenAI / ChatGPT", "Google AI"):
            self.assertIn("!intitle:/", dict(by_title[title].settings)["filtersActionRead"])

    def test_the_scraped_titles_read_the_title_element_not_the_whole_card(self):
        """Star Citizen embedded a type label and script text in its title."""
        feeds = mod.parse_opml(OPML_PATH.read_text())
        sc = next(f for f in feeds if f.title == "Star Citizen comm-link")
        self.assertEqual(dict(sc.settings)["xPathItemTitle"],
                         ".//div[contains(@class,'title-holder')]")

    def test_rise_of_gunpla_takes_the_photo_title_stock_and_price(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        rog = next(f for f in feeds if f.title.startswith("Rise of Gunpla"))
        selector = dict(rog.settings)["path_entries"]
        for part in (".woocommerce-product-gallery",
                     ".elementor-widget-woocommerce-product-title",
                     ".elementor-widget-woocommerce-product-price",
                     ".elementor-widget-woocommerce-product-stock"):
            self.assertIn(part, selector)

    def test_a_full_content_selector_reaches_the_feed_as_path_entries(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        docker = next(f for f in feeds if f.title == "Docker blog")
        self.assertEqual(dict(docker.settings), {"path_entries": ".entry-content"})

    def test_an_xpath_feed_carries_its_selectors_as_form_fields(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        anth = next(f for f in feeds if f.title == "Anthropic / Claude")
        self.assertEqual(dict(anth.settings), {
            "path_entries": "article",
            "xPathItem": "//li[@data-listing-row][.//a[contains(@class,'_title-link')][contains(.,'Opus') or contains(.,'Sonnet') or contains(.,'Haiku') or contains(.,'Fable') or contains(.,'Mythos')]]//a[contains(@class,'_title-link')]",
            "xPathItemTitle": "normalize-space(.)",
            "xPathItemUri": "@href",
        })

    def test_a_feed_without_frss_attributes_carries_no_settings(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        steam = next(f for f in feeds if f.title == "Steam")
        self.assertEqual(steam.settings, ())

    def test_normalize_url_strips_one_trailing_slash_and_keeps_the_query(self):
        self.assertEqual(mod.normalize_url("https://a.test/feed/"), "https://a.test/feed")
        self.assertEqual(mod.normalize_url("https://a.test/f?x=1&y=2"), "https://a.test/f?x=1&y=2")

    def test_normalize_url_carries_no_fragment(self):
        """`#force_feed` is an instruction to the parser, not part of the address."""
        self.assertEqual(
            mod.normalize_url("https://mistral.ai/news/rss#force_feed"),
            "https://mistral.ai/news/rss")

    def test_two_opml_entries_differing_only_by_their_fragment_both_survive(self):
        """`#force_feed` changes what the parser does, so it is not a duplicate entry."""
        text = """<opml><body>
          <outline text="IA"><outline type="rss" text="A" xmlUrl="https://a.test/rss"/></outline>
          <outline text="IA"><outline type="rss" text="A force" xmlUrl="https://a.test/rss#force_feed"/></outline>
        </body></opml>"""
        self.assertEqual(len(mod.parse_opml(text)), 2)


class PlanTests(unittest.TestCase):
    def feed(self, url="https://a.test/feed", cat="Dev", title="A"):
        return mod.Feed(category=cat, title=title, url=url)

    def test_an_empty_instance_subscribes_everything_and_prunes_nothing(self):
        p = mod.plan([self.feed()], [])
        self.assertEqual(p.to_subscribe, (self.feed(),))
        self.assertEqual(p.to_prune, ())

    def test_a_matching_instance_is_unchanged(self):
        p = mod.plan([self.feed()], [("https://a.test/feed/", ("Dev",))])
        self.assertEqual(p.to_subscribe, ())
        self.assertEqual(p.unchanged, (self.feed(),))

    def test_a_moved_category_is_resubscribed(self):
        p = mod.plan([self.feed(cat="Jeux")], [("https://a.test/feed", ("Dev",))])
        self.assertEqual(p.to_subscribe, (self.feed(cat="Jeux"),))

    def test_a_feed_with_two_labels_is_not_drift_when_one_of_them_matches(self):
        """A re-subscribe adds a label; the file's label is still there, so it is in place."""
        p = mod.plan([self.feed(cat="Dev")], [("https://a.test/feed", ("Ancien", "Dev"))])
        self.assertEqual(p.to_subscribe, ())
        self.assertEqual(p.unchanged, (self.feed(cat="Dev"),))

    def test_a_feed_whose_every_label_is_foreign_is_resubscribed(self):
        p = mod.plan([self.feed(cat="Dev")], [("https://a.test/feed", ("Jeux", "Boutiques"))])
        self.assertEqual(p.to_subscribe, (self.feed(cat="Dev"),))

    def test_a_remote_feed_absent_from_the_file_is_reported_for_pruning(self):
        p = mod.plan([], [("https://b.test/feed", ("Dev",))])
        self.assertEqual(p.to_prune, (("https://b.test/feed", ("Dev",)),))

    def test_an_internal_feed_is_not_reported_as_drift(self):
        p = mod.plan([self.feed()], [("1", ("Uncategorized",)),
                                     ("https://a.test/feed", ("Dev",))])
        self.assertEqual(p.to_prune, ())

    def test_a_force_feed_subscription_matches_the_address_the_file_lists(self):
        """The instance appends `#force_feed`; it is still the feed the file names."""
        p = mod.plan([self.feed(url="https://a.test/rss")],
                     [("https://a.test/rss#force_feed", ("Dev",))])
        self.assertEqual(p.to_subscribe, ())
        self.assertEqual(p.to_prune, ())

    def test_a_second_row_for_the_same_address_is_reported_for_pruning(self):
        """The instance can hold one feed twice, once with the fragment and once without.

        The file names one address, so the spare row is an extra — and the row kept is the one that
        spells the file's address exactly, because that is the row carrying `#force_feed`.
        """
        p = mod.plan([self.feed(url="https://a.test/rss#force_feed")],
                     [("https://a.test/rss", ("Dev",)),
                      ("https://a.test/rss#force_feed", ("Dev",))])
        self.assertEqual(p.to_prune, (("https://a.test/rss", ("Dev",)),))
        self.assertEqual(p.unchanged, (self.feed(url="https://a.test/rss#force_feed"),))

    def test_a_duplicate_without_an_exact_match_keeps_the_first_row(self):
        p = mod.plan([self.feed(url="https://a.test/rss")],
                     [("https://a.test/rss", ("Dev",)),
                      ("https://a.test/rss#force_feed", ("Dev",))])
        self.assertEqual(p.to_prune, (("https://a.test/rss#force_feed", ("Dev",)),))
        self.assertEqual(p.unchanged, (self.feed(url="https://a.test/rss"),))

    def test_freshrss_own_release_feed_is_not_reported_as_an_extra(self):
        """The instance subscribes itself to its release feed; the file can never list it."""
        p = mod.plan([], [("https://github.com/FreshRSS/FreshRSS/releases.atom",
                           ("Uncategorized",))])
        self.assertEqual(p.to_prune, ())

    def test_a_feed_carrying_a_stale_label_asks_for_one_cleanup(self):
        p = mod.plan([self.feed(cat="Dev")], [("https://a.test/feed", ("Ancien", "Dev"))])
        self.assertEqual(p.to_clean, ((self.feed(cat="Dev"), "https://a.test/feed", ("Ancien",)),))

    def test_a_cleanup_names_the_address_the_instance_reported(self):
        """The instance may spell the address differently from the file; the edit goes to its own."""
        p = mod.plan([self.feed(url="https://a.test/rss")],
                     [("https://a.test/rss#force_feed", ("Dev", "Ancien"))])
        self.assertEqual(p.to_clean, ((self.feed(url="https://a.test/rss"),
                                       "https://a.test/rss#force_feed", ("Ancien",)),))

    def test_a_feed_carrying_two_stale_labels_asks_for_both(self):
        p = mod.plan([self.feed(cat="Dev")],
                     [("https://a.test/feed", ("Ancien", "Autre", "Dev"))])
        self.assertEqual(p.to_clean,
                         ((self.feed(cat="Dev"), "https://a.test/feed", ("Ancien", "Autre")),))

    def test_a_feed_carrying_only_its_label_asks_for_no_cleanup(self):
        p = mod.plan([self.feed()], [("https://a.test/feed", ("Dev",))])
        self.assertEqual(p.to_clean, ())

    def test_the_same_label_reported_twice_asks_for_no_cleanup(self):
        """The count says nothing when both labels are the file's; the labels themselves do."""
        p = mod.plan([self.feed()], [("https://a.test/feed", ("Dev", "Dev"))])
        self.assertEqual(p.to_clean, ())

    def test_a_feed_whose_label_is_missing_is_not_cleaned_up_first(self):
        """A feed to subscribe has no wanted label yet; moving it is the subscribe's job."""
        p = mod.plan([self.feed(cat="Jeux")], [("https://a.test/feed", ("Dev", "Ancien"))])
        self.assertEqual(p.to_clean, ())


class FakeResponse:
    def __init__(self, status_code, body=""):
        self.status_code = status_code
        self._body = body
        self.text = body if isinstance(body, str) else ""

    def json(self):
        if isinstance(self._body, str):
            return json.loads(self._body) if self._body else {}
        return self._body


class FakeSession:
    """A requests-compatible session for the FreshRSS GReader endpoints."""

    def __init__(self, token="TOK", subs=None, login_body="SID=x\nLSID=y\nAuth=AUTH123\n",
                 edit_status=200, refuse=(), stored=None):
        self.calls = []
        self.headers = {}
        self.token, self.subs, self.login_body = token, list(subs or []), login_body
        self.edit_status = edit_status
        self.refuse = set(refuse)
        self.stored = dict(stored or {})
        self.last_stream = ""

    def _call(self, method, url, headers=None, params=None, data=None):
        recorded = data if data is not None else params
        self.calls.append((method, url, headers or {}, recorded or {}))
        if url.endswith("/accounts/ClientLogin"):
            return FakeResponse(200, self.login_body)
        if url.endswith("/reader/api/0/token"):
            return FakeResponse(200, self.token)
        if "/stream/items/ids" in url:
            address = (params or {}).get("s", "").removeprefix("feed/")
            self.last_stream = address
            items = self.stored.get(address, [])
            return FakeResponse(200, json.dumps(
                {"itemRefs": [{"id": str(i)} for i in range(len(items))]}))
        if "/stream/items/contents" in url:
            items = self.stored.get(self.last_stream, [])
            ids = (data or {}).get("i", [])
            if isinstance(ids, str):
                ids = [ids]
            chosen = [items[int(i)] for i in ids if str(i).isdigit() and int(i) < len(items)]
            return FakeResponse(200, json.dumps({"items": chosen}))
        if "/subscription/list" in url:
            subscriptions = []
            for i, (u, t, labels) in enumerate(self.subs):
                if isinstance(labels, str):
                    labels = (labels,)
                subscriptions.append({
                    "id": f"feed/{i + 1}", "url": u, "title": t,
                    "categories": [{"id": f"user/-/label/{label or 'Uncategorized'}",
                                    "label": label} for label in labels]})
            return FakeResponse(200, json.dumps({"subscriptions": subscriptions}))
        if "/subscription/edit" in url:
            form = data or {}
            feed_url = form.get("s", "").removeprefix("feed/")
            label = form.get("a", "user/-/label/Uncategorized").rsplit("/", 1)[-1]
            action = form.get("ac", "")
            if action == "subscribe" and any(s[0] == feed_url for s in self.subs):
                return FakeResponse(500, "")
            if self.edit_status != 200 or feed_url in self.refuse:
                return FakeResponse(500, "")
            if action == "unsubscribe":
                self.subs = [s for s in self.subs if s[0] != feed_url]
            else:
                self.subs = [s for s in self.subs if s[0] != feed_url]
                self.subs.append((feed_url, feed_url, (label,)))
            return FakeResponse(200, "OK")
        return FakeResponse(404, "")

    def get(self, url, headers=None, params=None):
        return self._call("GET", url, headers=headers, params=params)

    def post(self, url, headers=None, data=None, params=None):
        return self._call("POST", url, headers=headers, params=params, data=data)


class ClientTests(unittest.TestCase):
    def test_login_posts_credentials_and_keeps_the_auth_token(self):
        s = FakeSession()
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        self.assertEqual(c.subscriptions(), [])
        login = [call for call in s.calls if call[1].endswith("/accounts/ClientLogin")][0]
        self.assertEqual(login[0], "POST")
        self.assertEqual(login[3], {"Email": "u", "Passwd": "p"})

    def test_a_refused_login_raises_auth_error(self):
        s = FakeSession(login_body="Error=BadAuthentication\n")
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        with self.assertRaises(mod.AuthError):
            c.subscriptions()

    def test_subscriptions_return_url_and_every_label(self):
        s = FakeSession(subs=[("https://a.test/feed", "A", ("Ancien", "Dev")),
                              ("https://b.test/feed", "B", (None,))])
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        self.assertEqual(c.subscriptions(), [("https://a.test/feed", ("Ancien", "Dev")),
                                             ("https://b.test/feed", ("Uncategorized",))])

    def test_subscribe_sends_feed_label_and_write_token(self):
        s = FakeSession()
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        c.subscribe(mod.Feed(category="Boutiques", title="ROG",
                             url="https://riseofgunpla.com/feed?post_type=product"))
        edit = [call for call in s.calls if "/subscription/edit" in call[1]][-1]
        self.assertEqual(edit[3]["ac"], "subscribe")
        self.assertEqual(edit[3]["s"], "feed/https://riseofgunpla.com/feed?post_type=product")
        self.assertEqual(edit[3]["a"], "user/-/label/Boutiques")
        self.assertEqual(edit[3]["T"], "TOK")

    def test_subscribing_a_held_feed_tolerates_the_500_and_moves_a_other_category(self):
        s = FakeSession(subs=[("https://a.test/feed", "A", "Dev")])
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        c.subscribe(mod.Feed(category="Jeux", title="A", url="https://a.test/feed"))
        edits = [call for call in s.calls if "/subscription/edit" in call[1]]
        self.assertEqual(edits[-1][3]["ac"], "edit")
        self.assertEqual(s.subs[0][2], ("Jeux",))

    def test_a_held_feed_already_in_its_category_is_not_edited(self):
        s = FakeSession(subs=[("https://a.test/feed", "A", ("Ancien", "Dev"))])
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        c.subscribe(mod.Feed(category="Dev", title="A", url="https://a.test/feed"))
        self.assertFalse([call for call in s.calls if (call[3] or {}).get("ac") == "edit"])

    def test_a_feed_that_stays_absent_raises_runtime_error(self):
        s = FakeSession(edit_status=500)
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        with self.assertRaises(RuntimeError):
            c.subscribe(mod.Feed(category="Dev", title="B", url="https://b.test/feed"))

    def test_relabel_drops_the_stale_label_and_adds_the_wanted_one(self):
        s = FakeSession(subs=[("https://a.test/feed#force_feed", "A", ("Ancien", "Dev"))])
        c = mod.FreshRSS("https://x.test", "u", "p", session=s)
        c.relabel("https://a.test/feed#force_feed", "Dev", "Ancien")
        edit = [call for call in s.calls if "/subscription/edit" in call[1]][-1]
        self.assertEqual(edit[3]["s"], "feed/https://a.test/feed#force_feed")
        self.assertEqual(edit[3]["a"], "user/-/label/Dev")
        self.assertEqual(edit[3]["r"], "user/-/label/Ancien")
        self.assertEqual(edit[3]["T"], "TOK")

class SelectorTests(unittest.TestCase):
    def test_an_id_selector_picks_the_text_inside_that_element(self):
        self.assertEqual(mod.select_text('<div id="content"><p>hello</p></div>', "#content"), 5)

    def test_a_class_selector_matches_one_of_several_classes(self):
        self.assertEqual(mod.select_text('<div class="a b">hi</div>', ".b"), 2)

    def test_a_comma_list_concatenates_every_match(self):
        self.assertEqual(
            mod.select_text("<main>aa</main><article>bbb</article>", "article, main"), 5)

    def test_a_missing_element_yields_zero(self):
        self.assertEqual(mod.select_text("<div>hi</div>", "#content"), 0)

    def test_a_script_body_is_not_article_text(self):
        self.assertEqual(
            mod.select_text('<div id="content"><script>var x = 1;</script></div>', "#content"), 0)

    def test_every_matching_element_contributes_in_document_order(self):
        page = ('<div><section><span id="content">deep</span></section></div>'
                '<div id="content">later but shallower</div>')
        self.assertEqual(mod.select_text(page, "#content"), 23)

    def test_a_descendant_selector_matches_through_the_document(self):
        self.assertEqual(
            mod.select_text("<main><article>hi</article></main>", "main article"), 2)

    def test_an_attribute_selector_is_supported(self):
        self.assertEqual(
            mod.select_text('<a data-row="1">hello</a>', 'a[data-row="1"]'), 5)

    def test_an_invalid_selector_raises_value_error(self):
        with self.assertRaises(ValueError):
            mod.select_text("<main></main>", "main[")


class StateTests(unittest.TestCase):
    """`state` answers "has a poll landed?" from the instance's own store."""

    ENV = {"FRESHRSS_USER": "u", "FRESHRSS_API_PASSWORD": "p"}
    KBD = "https://kbdfans.com/collections/new-arrival.atom"
    ROG = "https://riseofgunpla.com/feed?post_type=product"

    def test_a_feed_with_a_stored_item_reports_when_it_arrived_and_its_title(self):
        t = FakeSession(subs=[(self.ROG, "ROG", "Boutiques")],
                          stored={self.ROG: [{"crawlTimeMsec": "1795136004000",
                                              "title": "MG 1/100 Gundam Astray"}]})
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Boutiques", title="ROG", url=self.ROG)], c)
        self.assertEqual(rows, [("2026-11-20T00:53Z",
                                 mod.Feed(category="Boutiques", title="ROG", url=self.ROG),
                                 "MG 1/100 Gundam Astray")])

    def test_a_stored_item_with_an_enclosure_still_reports_its_title(self):
        t = FakeSession(subs=[(self.ROG, "ROG", "Boutiques")],
                        stored={self.ROG: [{"crawlTimeMsec": "1795136004000",
                                            "title": "MG 1/100 Gundam Astray",
                                            "enclosure": [{"href": "https://a.test/x.jpg",
                                                           "type": "image/jpeg"}]}]})
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Boutiques", title="ROG", url=self.ROG)], c)
        self.assertEqual(rows[0][2], "MG 1/100 Gundam Astray")

    def test_a_feed_with_no_stored_item_has_never_completed_a_fetch(self):
        t = FakeSession(subs=[(self.KBD, "KBDfans", "Boutiques")])
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Boutiques", title="KBDfans", url=self.KBD)], c)
        self.assertEqual(rows[0][0], "never")

    def test_a_feed_the_instance_does_not_hold_is_not_asked_for_its_items(self):
        t = FakeSession(subs=[])
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Boutiques", title="KBDfans", url=self.KBD)], c)
        self.assertEqual(rows[0][0], "not subscribed")
        self.assertFalse([call for call in t.calls if "/stream/items/ids" in call[1]])

    def test_state_asks_for_items_at_the_address_the_instance_reported(self):
        t = FakeSession(subs=[("https://a.test/rss", "A", "Dev")],
                        stored={"https://a.test/rss": [{"crawlTimeMsec": "1795136004000",
                                                        "title": "new"}]})
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Dev", title="A",
                                   url="https://a.test/rss#force_feed")], c)
        self.assertEqual(rows[0][0], "2026-11-20T00:53Z")

    def test_state_reads_the_instance_and_never_the_publisher(self):
        t = FakeSession(subs=[(self.KBD, "KBDfans", "Boutiques")])
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        mod.state([mod.Feed(category="Boutiques", title="KBDfans", url=self.KBD)], c)
        self.assertEqual({call[1].split("/", 3)[2] for call in t.calls}, {"x.test"})

    def test_the_newest_item_wins_when_the_instance_answers_more_than_one(self):
        t = FakeSession(subs=[(self.ROG, "ROG", "Boutiques")],
                          stored={self.ROG: [{"crawlTimeMsec": "1795136004000", "title": "old"},
                                             {"crawlTimeMsec": "1795136504000", "title": "new"}]})
        c = mod.FreshRSS("https://x.test", "u", "p", session=t)
        rows = mod.state([mod.Feed(category="Boutiques", title="ROG", url=self.ROG)], c)
        self.assertEqual(rows[0][0], "2026-11-20T01:01Z")

    def test_state_exits_zero_even_when_a_feed_holds_nothing(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = mod.main(["state"], session=t, env=self.ENV)
        self.assertEqual(code, 0)
        self.assertIn("never", out.getvalue())


class CliTests(unittest.TestCase):
    ENV = {"FRESHRSS_USER": "u", "FRESHRSS_API_PASSWORD": "p"}

    def test_check_exits_one_when_the_instance_is_missing_a_feed(self):
        t = FakeSession(subs=[])
        code = mod.main(["check"], session=t, env=self.ENV)
        self.assertEqual(code, 1)

    def test_check_exits_zero_when_every_feed_matches(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds])
        code = mod.main(["check"], session=t, env=self.ENV)
        self.assertEqual(code, 0)

    def test_apply_without_prune_never_unsubscribes(self):
        t = FakeSession(subs=[("https://hand-added.test/feed", "Hand", "Dev")])
        mod.main(["apply"], session=t, env=self.ENV)
        self.assertFalse([c for c in t.calls if (c[3] or {}).get("ac") == "unsubscribe"])

    def test_apply_with_prune_unsubscribes_the_extra_feed(self):
        t = FakeSession(subs=[("https://hand-added.test/feed", "Hand", "Dev")])
        mod.main(["apply", "--prune"], session=t, env=self.ENV)
        self.assertTrue([c for c in t.calls if (c[3] or {}).get("ac") == "unsubscribe"])

    def test_apply_reports_a_refused_prune_and_still_prunes_the_rest(self):
        t = FakeSession(subs=[("https://bad.test/feed", "Bad", "Dev"),
                                ("https://good.test/feed", "Good", "Dev")],
                          refuse=("https://bad.test/feed",))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            code = mod.main(["apply", "--prune"], session=t, env=self.ENV)
        self.assertEqual(code, 1)
        self.assertIn("bad.test", errors.getvalue())
        self.assertNotIn("https://good.test/feed", [s[0] for s in t.subs])

    def test_drop_unsubscribes_every_row_the_address_answers_to(self):
        """A per-feed setting applies at creation, so the row has to go before an import."""
        t = FakeSession(subs=[("https://a.test/rss", "A", "Dev"),
                                ("https://a.test/rss#force_feed", "A again", "Dev"),
                                ("https://b.test/feed", "B", "Dev")])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = mod.main(["drop", "https://a.test/rss"], session=t, env=self.ENV)
        self.assertEqual(code, 0)
        self.assertEqual([s[0] for s in t.subs], ["https://b.test/feed"])
        self.assertIn("dropped 2", out.getvalue())

    def test_drop_without_an_address_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()):
            code = mod.main(["drop"], session=FakeSession(), env=self.ENV)
        self.assertEqual(code, 2)

    def test_apply_cleans_the_stale_label_a_moved_feed_keeps(self):
        """A feed can report a label besides its category; apply takes it back off."""
        feeds = mod.parse_opml(OPML_PATH.read_text())
        first = feeds[0]
        stale = "Ancienne" if first.category != "Ancienne" else "Autre"
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds[1:]]
                          + [(first.url, first.title, (first.category, stale))])
        mod.main(["apply"], session=t, env=self.ENV)
        edits = [c for c in t.calls if (c[3] or {}).get("ac") == "edit"]
        self.assertEqual(len(edits), 1)
        self.assertEqual(edits[0][3].get("r"), f"user/-/label/{stale}")
        self.assertEqual(edits[0][3].get("a"), f"user/-/label/{first.category}")
        held = next(s for s in t.subs if s[0] == first.url)
        self.assertEqual(held[2], (first.category,))

    def test_apply_takes_off_every_stale_label_a_feed_carries(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        first = feeds[0]
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds[1:]]
                          + [(first.url, first.title, ("Ancienne", "Autre", first.category))])
        mod.main(["apply"], session=t, env=self.ENV)
        edits = [c for c in t.calls if (c[3] or {}).get("ac") == "edit"]
        self.assertEqual(len(edits), 2)
        for stale, edit in zip(("Ancienne", "Autre"), edits):
            self.assertEqual(edit[3].get("a"), f"user/-/label/{first.category}")
            self.assertEqual(edit[3].get("r"), f"user/-/label/{stale}")

    def test_apply_reports_a_refused_cleanup_and_still_cleans_the_rest(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        first, second = feeds[0], feeds[1]
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds[2:]]
                          + [(first.url, first.title, (first.category, "Ancienne")),
                             (second.url, second.title, (second.category, "Autre"))],
                          refuse=(first.url,))
        with contextlib.redirect_stderr(io.StringIO()) as errors:
            code = mod.main(["apply"], session=t, env=self.ENV)
        self.assertEqual(code, 1)
        self.assertIn(first.title, errors.getvalue())
        held = next(s for s in t.subs if s[0] == second.url)
        self.assertEqual(held[2], (second.category,))

    def test_apply_leaves_a_hand_added_feed_s_own_labels_alone(self):
        """Only feeds the file lists are relabelled; this one is not in the file."""
        feeds = mod.parse_opml(OPML_PATH.read_text())
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds]
                          + [("https://hand-added.test/feed", "Hand", ("Dev", "Perso"))])
        mod.main(["apply"], session=t, env=self.ENV)
        self.assertFalse([c for c in t.calls if (c[3] or {}).get("ac") == "edit"])
        held = next(s for s in t.subs if s[0] == "https://hand-added.test/feed")
        self.assertEqual(held[2], ("Dev", "Perso"))

    def test_a_dry_run_prints_a_stale_label_without_removing_it(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        first = feeds[0]
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds[1:]]
                          + [(first.url, first.title, (first.category, "Ancienne"))])
        with contextlib.redirect_stdout(io.StringIO()) as out:
            mod.main(["apply", "--dry-run"], session=t, env=self.ENV)
        self.assertIn("Ancienne would be removed", out.getvalue())
        self.assertFalse([c for c in t.calls if (c[3] or {}).get("ac") == "edit"])

    def test_missing_credentials_exit_two(self):
        self.assertEqual(mod.main(["check"], session=FakeSession(), env={}), 2)

    def test_check_never_asks_for_a_web_password(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        s = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds])
        env = {"FRESHRSS_USER": "u", "FRESHRSS_API_PASSWORD": "p"}
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = mod.main(["check"], session=s, env=env)
        self.assertEqual(code, 0)
        self.assertNotIn("FRESHRSS_WEB_PASSWORD", out.getvalue())
        self.assertNotIn("settings:", out.getvalue())

    def test_usage_lists_no_web_password(self):
        self.assertNotIn("FRESHRSS_WEB_PASSWORD", mod.USAGE)
        self.assertIn("verify", mod.USAGE)

    def test_check_exits_zero_when_the_instance_only_has_extra_feeds(self):
        """A feed added by hand is not drift: apply never removes it, so check must not fail on it."""
        feeds = mod.parse_opml(OPML_PATH.read_text())
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds]
                          + [("https://hand-added.test/feed", "Hand", "Dev")])
        self.assertEqual(mod.main(["check"], session=t, env=self.ENV), 0)

    def test_apply_skips_xpath_feeds_because_the_api_cannot_create_them(self):
        t = FakeSession(subs=[])
        mod.main(["apply"], session=t, env=self.ENV)
        bodies = " ".join(str(c[3].get("s", "")) for c in t.calls if (c[3] or {}).get("ac") == "subscribe")
        self.assertNotIn("anthropic.com", bodies)
        self.assertNotIn("comm-link", bodies)

    def test_apply_twice_sends_no_second_subscribe(self):
        feeds = mod.parse_opml(OPML_PATH.read_text())
        t = FakeSession(subs=[(f.url, f.title, f.category) for f in feeds])
        mod.main(["apply"], session=t, env=self.ENV)
        before = len(t.calls)
        mod.main(["apply"], session=t, env=self.ENV)
        self.assertFalse([c for c in t.calls[before:] if (c[3] or {}).get("ac") == "subscribe"])

    def test_verify_reports_a_rate_limited_feed_without_raising(self):
        def transport(method, url, headers=None, data=None):
            return 429, ""
        rows = mod.verify([mod.Feed(category="Boutiques", title="KBDfans",
                                    url="https://kbdfans.test/x.atom")], transport)
        self.assertEqual(rows, [("HTTP429", "KBDfans", 0, "", "", True)])

    def test_apply_reports_a_refused_feed_and_still_subscribes_the_rest(self):
        t = FakeSession(subs=[], refuse=("https://mistral.ai/news/rss#force_feed",))
        code = mod.main(["apply"], session=t, env=self.ENV)
        self.assertEqual(code, 1)
        bodies = " ".join(str(c[3].get("s", "")) for c in t.calls if (c[3] or {}).get("ac") == "subscribe")
        self.assertIn("selfh.st", bodies)

    def test_verify_reads_the_items_of_an_rss_1_0_feed(self):
        """Steam serves RSS 1.0, whose items sit in a namespace rather than bare."""
        rdf = ('<?xml version="1.0"?>'
               '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"'
               ' xmlns="http://purl.org/rss/1.0/">'
               '<channel><title>t</title></channel>'
               '<item><title>a</title><link>https://a.test/1</link></item>'
               '<item><title>b</title><link>https://a.test/2</link></item></rdf:RDF>')

        def transport(method, url, headers=None, data=None):
            return 200, rdf
        rows = mod.verify([mod.Feed(category="Jeux", title="Steam",
                                    url="https://a.test/rdf")], transport)
        self.assertEqual(rows, [("OK", "Steam", 2, "", "", False)])

    def test_verify_reports_the_text_a_selector_extracts_from_the_newest_article(self):
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", ".entry-content"),))
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, RSS) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/post"])
        self.assertEqual(rows, [("OK", "Docker", 1, "", "sel .entry-content 23 chars", False)])

    def test_verify_reports_a_dead_selector_as_an_empty_extraction(self):
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", ".entry-content"),))

        def transport(method, url, headers=None, data=None):
            return (200, RSS) if url == feed.url else (200, DEAD)
        rows = mod.verify([feed], transport)
        self.assertEqual(rows[0].note, "sel .entry-content empty (/post)")
        self.assertTrue(rows[0].bad)

    def test_an_invalid_xpath_expression_is_reported_unchecked_not_raised(self):
        feed = mod.Feed(category="Jeux", title="Bad", url="https://a.test/news",
                        kind="xpath", settings=(("path_entries", "#content"),
                                               ("xPathItem", "//a["),
                                               ("xPathItemUri", "@href")))

        def transport(method, url, headers=None, data=None):
            return 200, DEAD
        rows = mod.verify([feed], transport)
        self.assertEqual(rows, [("OK", "Bad", 0, "", "sel #content unchecked", False)])

    def test_verify_fails_when_the_newest_article_page_answers_badly(self):
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", "article"),))

        def transport(method, url, headers=None, data=None):
            return (200, RSS) if url == feed.url else (404, "")
        rows = mod.verify([feed], transport)
        self.assertEqual(rows, [("OK", "Docker", 1, "", "sel article page HTTP404", True)])

    def test_verify_checks_the_newest_dated_entry_that_has_a_link(self):
        rss = ('<?xml version="1.0"?><rss><channel><title>t</title>'
               '<item><title>old</title><link>https://a.test/old</link>'
               '<pubDate>Mon, 02 Jan 2023 10:00:00 +0000</pubDate></item>'
               '<item><title>new but linkless</title>'
               '<pubDate>Wed, 18 Nov 2026 10:00:00 +0000</pubDate></item>'
               '</channel></rss>')
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", "article"),))
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, rss) if url == feed.url else (200, ARTICLE)
        mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/old"])

    def test_verify_reports_a_selector_it_cannot_evaluate(self):
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", "main["),))

        def transport(method, url, headers=None, data=None):
            return (200, RSS) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(rows[0].note, "sel main[ unsupported")
        self.assertTrue(rows[0].bad)

    def test_verify_reports_malformed_xml_as_not_xml(self):
        def transport(method, url, headers=None, data=None):
            return 200, "not xml at all"
        rows = mod.verify([mod.Feed(category="Dev", title="Broken",
                                    url="https://a.test/feed")], transport)
        self.assertEqual(rows, [("NOT-XML", "Broken", 0, "", "", True)])

    def test_verify_reports_a_valid_feed_with_no_items_as_empty(self):
        empty = '<?xml version="1.0"?><rss><channel><title>t</title></channel></rss>'

        def transport(method, url, headers=None, data=None):
            return 200, empty
        rows = mod.verify([mod.Feed(category="Dev", title="Empty",
                                    url="https://a.test/feed")], transport)
        self.assertEqual(rows, [("EMPTY", "Empty", 0, "", "", True)])

    def test_verify_uses_the_first_linked_entry_when_no_entry_has_a_date(self):
        rss = ('<?xml version="1.0"?><rss><channel><title>t</title>'
               '<item><title>a</title><link>https://a.test/one</link></item>'
               '<item><title>b</title><link>https://a.test/two</link></item></channel></rss>')
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", "article"),))
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, rss) if url == feed.url else (200, ARTICLE)
        mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/one"])

    def test_verify_reads_an_xpath_feed_selector_on_the_article_its_listing_links_to(self):
        feed = mod.Feed(category="Jeux", title="Final Fantasy XIV", url="https://a.test/news/",
                        kind="xpath", settings=(
                            ("path_entries", "article"),
                            ("xPathItem", "//a[contains(@href,'/news/detail/')]"),
                            ("xPathItemUri", "@href")))
        listing = ('<html><body><a href="/news/other">skip</a>'
                   '<a href="/news/detail/42">newest</a></body></html>')
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, listing) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/news/detail/42"])
        self.assertEqual(rows, [("OK", "Final Fantasy XIV", 0, "",
                                 "sel article 23 chars", False)])

    def test_the_linked_article_is_the_first_link_in_document_order(self):
        feed = mod.Feed(category="Jeux", title="Elite Dangerous", url="https://a.test/news",
                        kind="xpath", settings=(
                            ("xPathItem", "//a[starts-with(@href,'/news/')]"),
                            ("xPathItemUri", "@href")))
        listing = ('<div><ul><li><a href="/news/newest">a</a></li></ul></div>'
                   '<a href="/news/older">b</a>')
        self.assertEqual(mod._linked_article(listing, feed), "https://a.test/news/newest")

    def test_the_linked_article_honours_a_container_and_an_exclusion(self):
        """The Elite Dangerous shape: only links inside the card block, and never the patch notes."""
        feed = mod.Feed(category="Jeux", title="Elite Dangerous",
                        url="https://www.elitedangerous.com/news", kind="xpath", settings=(
                            ("xPathItem",
                             "//*[contains(@class,'__article-info')]"
                             "//a[starts-with(@href,'/news/')"
                             " and not(contains(@href,'/news/updates/'))]"),
                            ("xPathItemUri", "@href")))
        listing = ('<a href="/news/ticker">ticker</a>'
                   '<div class="news-card__article-info">'
                   '<a href="/news/updates/patch">patch note</a>'
                   '<a href="/news/thargoids">Thargoids</a>'
                   '</div>'
                   '<a href="/news/read-more">read more</a>')
        self.assertEqual(mod._linked_article(listing, feed),
                         "https://www.elitedangerous.com/news/thargoids")

    def test_verify_reads_the_shipped_elite_dangerous_expression(self):
        feed = next(f for f in mod.parse_opml(OPML_PATH.read_text())
                    if f.title == "Elite Dangerous")
        listing = ('<div class="__article-info"><a href="/news/thargoids">Thargoids</a></div>')

        def transport(method, url, headers=None, data=None):
            return (200, listing) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(rows, [("OK", "Elite Dangerous", 0, "",
                                 "sel main 23 chars", False)])

    def test_an_item_expression_with_an_attribute_predicate_is_read(self):
        feed = mod.Feed(category="IA", title="Anthropic / Claude",
                        url="https://www.anthropic.com/news", kind="xpath", settings=(
                            ("xPathItem",
                             "//li[@data-listing-row]//a[contains(@class,'_title-link')]"),
                            ("xPathItemUri", "@href")))
        listing = '<li data-listing-row><a class="_title-link" href="/news/real">t</a></li>'
        self.assertEqual(mod._linked_article(listing, feed),
                         "https://www.anthropic.com/news/real")

    def test_verify_says_an_xpath_selector_was_not_checked_when_no_item_links(self):
        feed = mod.Feed(category="Jeux", title="Elite Dangerous", url="https://a.test/news",
                        kind="xpath", settings=(
                            ("path_entries", "#content"),
                            ("xPathItem", "//a[starts-with(@href,'/news/')]"),
                            ("xPathItemUri", "@href")))

        def transport(method, url, headers=None, data=None):
            return 200, DEAD
        rows = mod.verify([feed], transport)
        self.assertEqual(rows, [("OK", "Elite Dangerous", 0, "", "sel #content unchecked", False)])

    def test_verify_checks_the_article_with_the_newest_date_not_the_first_in_the_file(self):
        """A feed that publishes oldest-first would otherwise have an old article checked."""
        rss = ('<?xml version="1.0"?><rss><channel><title>t</title>'
               '<item><title>old</title><link>https://a.test/old</link>'
               '<pubDate>Mon, 02 Jan 2023 10:00:00 +0000</pubDate></item>'
               '<item><title>new</title><link>https://a.test/new</link>'
               '<pubDate>Wed, 18 Nov 2026 10:00:00 +0000</pubDate></item>'
               '</channel></rss>')
        feed = mod.Feed(category="Dev", title="Docker", url="https://a.test/feed",
                        settings=(("path_entries", "article"),))
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, rss) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/new"])
        self.assertEqual(rows[0].items, 2)
        self.assertEqual(rows[0].last, "2026-11-18")

    def test_verify_reads_an_atom_feed_and_follows_its_entry_link(self):
        atom = ('<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">'
                '<title>t</title><entry><title>a</title>'
                '<link rel="alternate" href="https://a.test/post"/>'
                '<updated>2026-11-18T10:00:00Z</updated></entry></feed>')
        feed = mod.Feed(category="Veille", title="Simon Willison",
                        url="https://a.test/atom", settings=(("path_entries", "article"),))
        fetched = []

        def transport(method, url, headers=None, data=None):
            fetched.append(url)
            return (200, atom) if url == feed.url else (200, ARTICLE)
        rows = mod.verify([feed], transport)
        self.assertEqual(fetched, [feed.url, "https://a.test/post"])
        self.assertEqual(rows, [("OK", "Simon Willison", 1, "2026-11-18",
                                 "sel article 23 chars", False)])

    def test_verify_fails_when_an_xpath_listing_does_not_answer(self):
        """Without the listing the feed produces nothing, so a dead one is a failure."""
        feed = mod.Feed(category="IA", title="Anthropic / Claude", url="https://a.test/news",
                        kind="xpath", settings=(
                            ("path_entries", "article"),
                            ("xPathItem", "//a[starts-with(@href,'/news/')]"),
                            ("xPathItemUri", "@href")))

        def transport(method, url, headers=None, data=None):
            return 403, ""
        rows = mod.verify([feed], transport)
        self.assertEqual(rows, [("HTTP403", "Anthropic / Claude", 0, "",
                                 "sel article unchecked", True)])

    def test_verify_exits_one_when_a_feed_answers_badly(self):
        transport = serve(fail=("https://www.guildwars2.com/en/feed/",))
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main(["verify"], transport=transport, env={}), 1)

    def test_verify_exits_one_when_a_full_content_selector_is_dead(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main(["verify"], transport=serve(page=DEAD), env={}), 1)

    def test_verify_exits_zero_when_every_fetch_answers(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(mod.main(["verify"], transport=serve(), env={}), 0)

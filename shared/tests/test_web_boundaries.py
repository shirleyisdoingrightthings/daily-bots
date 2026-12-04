import json
import os
import socket
import sys
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests

from _bot_core import network
from _bot_core.feishu import html_to_lark_md, sanitize_html
from _bot_core.runtime import make_logger
from _notion.client import NotionClient
from _notion.rich_text import rich_text


class TestCredentials(unittest.TestCase):
    def test_curl_stdin_escapes_config_values(self):
        url = "https://api.notion.com/v1/pages"
        px = 'http://reader:p\\w@"host'
        with NotionClient("fixture", resolved_proxy=px) as client, patch(
            "subprocess.run", return_value=MagicMock(returncode=0, stdout="正文\n200")
        ) as run:
            self.assertEqual(client._curl_request("GET", url).text, "正文")
        args, kwargs = run.call_args
        self.assertEqual(args[0][-2:], ["--", url])
        self.assertNotIn(px, args[0])
        self.assertIn(r'proxy = "http://reader:p\\w@\"host"', kwargs["input"])
        self.assertEqual(kwargs["encoding"], "utf-8")

    def test_pagination_encodes_cursor_and_block_id(self):
        pages = [
            {"results": [], "has_more": True, "next_cursor": "a+/&b"},
            {"results": [], "has_more": False},
        ]
        with NotionClient("fixture") as client, patch.object(
            client, "request_with_retry", side_effect=[
                (MagicMock(status_code=200, **{"json.return_value": page}), "") for page in pages
            ],
        ) as request, patch("time.sleep"):
            self.assertTrue(client._list_block_ids("block/id", "page")[0])
        location = urlsplit(request.call_args.args[1])
        self.assertIn("block%2Fid", location.path)
        self.assertEqual(parse_qs(location.query), {"page_size": ["100"], "start_cursor": ["a+/&b"]})

    def test_structured_logs_keep_metrics_and_remove_credentials(self):
        proxy = "socks5h://reader:private@test.invalid:1080/"
        with tempfile.TemporaryDirectory() as tmp:
            log, metrics = (Path(tmp) / name for name in ("log", "metrics"))
            make_logger(log, metrics)(
                "WARN", f"x-api-key: private {proxy}",
                {"n": 0, "ok": False, "details": [{"notion_err": "ntn_fixture secret_fixture", "X-API-Key": "private"}]},
            )
            record = json.loads(metrics.read_text(encoding="utf-8"))
            for path in (log, metrics):
                saved = path.read_text(encoding="utf-8")
                for value in ("private", "reader", "ntn_fixture", "secret_fixture"):
                    self.assertNotIn(value, saved)
            self.assertIs(record["ok"], False)
            self.assertEqual(record["n"], 0)
            self.assertEqual(record["details"][0]["X-API-Key"], "***")


class TestReportLinks(unittest.TestCase):
    def test_safe_links_survive_both_renderers_without_extra_attributes(self):
        doc = sanitize_html('<B class="k">ok</B> <a title="ignore" href="https://example.org/?a=1&amp;b=2">news</a>')
        self.assertEqual(doc, '<b>ok</b> <a href="https://example.org/?a=1&amp;b=2">news</a>')
        self.assertIn("[news](https://example.org/?a=1&b=2)", "\n".join(html_to_lark_md(doc)))
        self.assertIn({"url": "https://example.org/?a=1&b=2"}, [span["text"].get("link") for span in rich_text(doc)])

    def test_unsupported_links_keep_visible_text(self):
        for href in ("data:", "javascript:", "//example.org", "https://", "ftp://example.org"):
            with self.subTest(href=href):
                self.assertEqual(sanitize_html(f'<a href="{href}"><b>news</b></a>'), "<b>news</b>")


def _addr(ip):
    return (socket.AF_INET, socket.SOCK_STREAM, 0, "", (ip, 443))


def _response(code, headers, content=b""):
    resp = requests.Response()
    resp.status_code = code
    resp.headers.update(headers)
    resp._content = content
    resp._content_consumed = True
    return resp


class TestPublicArticleTransport(unittest.TestCase):
    def test_revalidates_redirects_and_pins_destination_while_preserving_tls(self):
        resolved = [[_addr("8.8.8.8")], [_addr("1.1.1.1")]]
        received = []

        def send(adapter, request, **settings):
            received.append((request.url, request.headers["Host"], adapter.tls_options))
            if len(received) == 1:
                return _response(301, {"Location": "https://news.example.org/article"})
            return _response(200, {"Content-Type": "text/plain; charset=utf-8"}, b"  article\ntext ")

        with patch.dict(os.environ, {}, clear=True), patch.object(
            network.socket, "getaddrinfo", side_effect=resolved,
        ) as dns, patch.object(network._ArticleAdapter, "send", send):
            text = network.fetch_article_text("https://source.example.org", min_chars=5)
        self.assertEqual(text, "article text")
        self.assertEqual(dns.call_count, 2)
        self.assertEqual([r[0] for r in received], ["https://8.8.8.8:443/", "https://1.1.1.1:443/article"])
        for _, host, options in received:
            self.assertEqual(options, {"server_hostname": host, "assert_hostname": host})

    def test_ineligible_resolution_stops_before_transport_on_every_hop(self):
        public, private = _addr("1.1.1.1"), _addr("127.0.0.1")
        for addrsets, calls in (([[public, private]], 0), ([[public], [private]], 1)):
            with self.subTest(addrsets=addrsets), patch.object(
                network.socket, "getaddrinfo", side_effect=addrsets,
            ), patch.object(network._ArticleAdapter, "send", return_value=_response(
                302, {"Location": "/next"},
            )) as send:
                self.assertEqual(network.fetch_article_text("https://source.example.org"), "")
                self.assertEqual(send.call_count, calls)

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

import bot_utils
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


class TestSecurityRedactionAndParallelBudget(unittest.TestCase):
    def test_proxy_credentials_redacted_across_bots_and_exa(self):
        import importlib.util
        import io
        from contextlib import redirect_stderr, redirect_stdout

        from _bot_core import exa

        repo_root = Path(__file__).resolve().parents[2]
        raw_proxy = "http://user1:s3cr3tPass@127.0.0.1:7890"

        def _load(name: str, bot_dir: Path, fname: str):
            added = False
            if str(bot_dir) not in sys.path:
                sys.path.insert(0, str(bot_dir))
                added = True
            try:
                spec = importlib.util.spec_from_file_location(name, str(bot_dir / fname))
                mod = importlib.util.module_from_spec(spec)
                sys.modules[name] = mod
                spec.loader.exec_module(mod)
                return mod
            finally:
                if added and str(bot_dir) in sys.path:
                    sys.path.remove(str(bot_dir))

        daily_mod = _load("test_wb_daily_report", repo_root / "AI Daily News Bot", "daily_report.py")
        out_daily = io.StringIO()
        with patch.object(daily_mod, "_PROXY", raw_proxy), \
             patch.object(daily_mod, "_proxy_ok", return_value=False), \
             patch.object(daily_mod, "already_ran_today", return_value=False), \
             patch.dict(os.environ, {"FORCE_RUN": ""}, clear=False), \
             redirect_stdout(out_daily):
            rc_daily = daily_mod.run_fetch()
        self.assertEqual(rc_daily, 0)
        self.assertIn("=== SKIP_PROXY ===", out_daily.getvalue())
        self.assertIn("***:***@127.0.0.1:7890", out_daily.getvalue())
        self.assertNotIn("s3cr3tPass", out_daily.getvalue())

        builder_mod = _load("test_wb_builder_report", repo_root / "ai-builder-bot", "builder_report.py")
        err_builder = io.StringIO()
        with patch.object(builder_mod, "_load_plist_env_if_needed"), \
             patch.object(builder_mod, "_PROXY", raw_proxy), \
             patch.object(builder_mod, "_proxy_ok", return_value=False), \
             patch.dict(os.environ, {"X_LIST_ID": "123456"}, clear=False), \
             redirect_stderr(err_builder):
            rc_builder = builder_mod.run_test_list()
        self.assertEqual(rc_builder, 2)
        self.assertIn("***:***@127.0.0.1:7890", err_builder.getvalue())
        self.assertNotIn("s3cr3tPass", err_builder.getvalue())

        fake_sess = MagicMock()
        fake_sess.request.side_effect = requests.exceptions.SSLError(f"handshake failed via {raw_proxy}")
        err_exa = io.StringIO()
        with patch.object(exa, "_resolve_exa_proxy_candidates", return_value=[raw_proxy, None]), \
             patch.object(exa, "_get_thread_session", return_value=fake_sess), \
             patch("time.sleep"), \
             redirect_stderr(err_exa):
            res = exa._exa_request(
                "POST",
                "https://api.exa.ai/search",
                headers={"x-api-key": "k"},
                json_body={"query": "test"},
                retries=1,
                connect_retries=1,
                op_name="Exa测试",
            )
        self.assertIsNone(res)
        self.assertIn("***:***@127.0.0.1:7890", err_exa.getvalue())
        self.assertNotIn("s3cr3tPass", err_exa.getvalue())

    def test_nested_parallel_map_reserves_outer_deadline_buffer(self):
        inner_budgets = network.parallel_map(
            lambda _: network.parallel_map(
                lambda __: network.remaining_timeout(10.0),
                [1],
                max_workers=1,
                total_timeout=10.0,
                default=None,
            )[0],
            [1],
            max_workers=1,
            total_timeout=4.0,
            default=None,
        )
        self.assertEqual(len(inner_budgets), 1)
        self.assertIsNotNone(inner_budgets[0])
        self.assertLess(inner_budgets[0], 3.9)

    def test_fetch_rss_enforces_max_bytes_and_redacts_url_credentials(self):
        import io
        from contextlib import redirect_stderr

        sess = MagicMock()
        cl_resp = MagicMock(headers={"Content-Length": "4096"}, status_code=200, content=b"<rss/>")
        cl_resp.raise_for_status.return_value = None
        stream_overflow = MagicMock(headers={}, status_code=200)
        stream_overflow.iter_content.return_value = [b"x" * 700, b"y" * 700]
        stream_overflow.raise_for_status.return_value = None

        err_buf = io.StringIO()
        sess.get.side_effect = [cl_resp, stream_overflow]
        with patch.object(bot_utils, "get_thread_session", return_value=sess), \
             patch.object(network, "get_thread_session", return_value=sess), \
             redirect_stderr(err_buf):
            out_cl = network.fetch_rss("https://user:topsecret@feed.example/rss", retries=0, max_bytes=1024)
            out_chunk = network.fetch_rss("https://user:topsecret@feed.example/rss2", retries=0, max_bytes=1024)
        self.assertEqual(out_cl, [])
        self.assertEqual(out_chunk, [])
        self.assertEqual(sess.get.call_count, 2)
        self.assertTrue(sess.get.call_args.kwargs.get("stream"))
        cl_resp.close.assert_called_once()
        stream_overflow.close.assert_called_once()
        err_text = err_buf.getvalue()
        self.assertIn("超过 1024 字节上限", err_text)
        self.assertIn("***:***@feed.example", err_text)
        self.assertNotIn("topsecret", err_text)

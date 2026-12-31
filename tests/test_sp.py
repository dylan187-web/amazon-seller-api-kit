# -*- coding: utf-8 -*-
"""离线测试：假钥匙、假网络，不连亚马逊。钥匙串只用 sptest- 开头的临时条目，测完就删。
跑法：python3 tests/test_sp.py"""
import contextlib, getpass, gzip, importlib.util, io, json, secrets, subprocess, tempfile, unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
import os
os.environ["SELLER_KIT_CONFIG"] = str(Path(__file__).resolve().parent / "stores.test.json")


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m


sp, ck = load("sp"), load("save_keys")
ck.sp = sp
SECRETS = {"-sp-id-": "amzn1.application-oa2-client.abc", "-sp-secret-": "amzn1.oa2-cs.v1.SECRETV", "-sp-token-": "Atzr|TOKENV"}
J = lambda o, c=200: (c, {}, json.dumps(o).encode())
TOKEN = J({"access_token": "Atza|ACCESSV"})
DENY = J({"errors": [{"code": "Unauthorized", "message": "no"}]}, 403)
SITES = lambda *c, off=(): J({"payload": [{"marketplace": {"id": sp.SITES[x][1]}, "storeName": "S", "participation": {"isParticipating": x not in off}} for x in (*c, *off)]})


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); t = Path(self.tmp.name)
        self.old = (sp.DATA, sp.LOG, sp.keychain, sp.send, sp.time.sleep, sp.INDEX)
        sp.DATA, sp.LOG, sp.INDEX = t / "d", t / "r" / "l.jsonl", t / "i.json"
        sp.INDEX.write_text(json.dumps({"shop1": {"JP": "shop1-sp-token-jp-api-key"}}))
        sp.keychain = lambda n, read: next((v if read else True for k, v in SECRETS.items() if k in n and n.startswith("shop1")), None)
        self.sent, self.replies = [], []
        def send(req, secrets=()):
            self.sent.append(req); return self.replies.pop(0)
        sp.send = send; self.slept = []; sp.time.sleep = self.slept.append

    def tearDown(self):
        sp.DATA, sp.LOG, sp.keychain, sp.send, sp.time.sleep, sp.INDEX = self.old; self.tmp.cleanup()

    def run_cli(self, *argv, replies=()):
        self.replies = list(replies); b = io.StringIO()
        with contextlib.redirect_stdout(b):
            rc = sp.main(list(argv))
        out = b.getvalue() + (sp.LOG.read_text() if sp.LOG.exists() else "")
        for s in ("SECRETV", "TOKENV", "ACCESSV"):
            self.assertNotIn(s, out)
        return rc, out


class Tests(Base):
    def test_health(self):
        rc, out = self.run_cli("体检", replies=[TOKEN, SITES("JP")])
        self.assertEqual(rc, 0); self.assertIn("1 串授权，1 个站点能用", out); self.assertTrue(self.sent[1].full_url.startswith("https://sellingpartnerapi-fe.amazon.com/sellers/"))

    def test_stock_pages(self):
        page = lambda sku, q, nxt: J({"payload": {"inventorySummaries": [{"sellerSku": sku, "asin": "B0", "inventoryDetails": {"fulfillableQuantity": q}}]}, "pagination": {"nextToken": nxt} if nxt else {}})
        rc, out = self.run_cli("库存", replies=[TOKEN, page("a", 3, "N"), page("b", 4, None)])
        self.assertEqual(rc, 0); self.assertIn("2 个 SKU，可售合计 7 件", out); self.assertIn("nextToken=N", self.sent[2].full_url)

    def test_sales(self):
        rc, out = self.run_cli("销量", "--天", "7", "--按", "总", "--asin", "B0XXXXXXXX", replies=[TOKEN, J({"payload": [{"interval": "2026-12-23T00:00+09:00--2026-12-30T00:00+09:00", "unitCount": 5, "orderCount": 4, "totalSales": {"amount": "99.5", "currencyCode": "JPY"}}]})])
        self.assertEqual(rc, 0); self.assertIn("合计 5 件，销售额 99.50", out); self.assertIn("granularity=Total", self.sent[1].full_url); self.assertIn("asin=B0XXXXXXXX", self.sent[1].full_url)

    def test_sales_by_week_from_days(self):
        """按周要按天取再归周，不能用亚马逊凑成整周的数。"""
        day = lambda d, n: {"interval": f"2026-12-{d:02d}T00:00+09:00--x", "unitCount": n, "orderCount": n, "totalSales": {"amount": str(n), "currencyCode": "JPY"}}
        rc, out = self.run_cli("销量", "--天", "28", "--按", "周", replies=[TOKEN, J({"payload": [day(5, 1), day(6, 2), day(7, 4), day(13, 8), day(14, 16)]})])
        self.assertEqual(rc, 0); self.assertIn("granularity=Day", self.sent[1].full_url)
        self.assertIn("合计 31 件", out); self.assertIn("2026-12-05 | 2026-12-06 | 3 | 3", out); self.assertIn("2026-12-07 | 2026-12-13 | 12 | 12", out)

    def test_report_drops_buyer_columns(self):
        tsv = "sku\tship-city\tbuyer-email\tquantity\nA\tOsaka\tx@y.z\t2\n".encode()
        rc, out = self.run_cli("报表", "GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL", "--天", "3", replies=[TOKEN, J({"reportId": "1"}, 202), J({"processingStatus": "IN_QUEUE"}), J({"processingStatus": "DONE", "reportDocumentId": "d"}), J({"url": "https://x.s3.amazonaws.com/f", "compressionAlgorithm": "GZIP"}), (200, {}, gzip.compress(tsv))])
        self.assertEqual(rc, 0, out); f = next(sp.DATA.glob("*.csv")).read_text(encoding="utf-8-sig")
        self.assertIn("quantity", f)
        for bad in ("Osaka", "x@y.z"): self.assertNotIn(bad, f + out)
        self.assertIsNone(self.sent[-1].get_header("X-amz-access-token"))

    def test_traffic_report_dates(self):
        self.run_cli("报表", "GET_SALES_AND_TRAFFIC_REPORT", "--天", "7", replies=[TOKEN, J({"reportId": "1"}, 202), J({"processingStatus": "CANCELLED"})])
        b = json.loads(self.sent[1].data); start, end = sp.site_days(sp.Client("shop1", "JP"), 7)
        self.assertEqual(b["dataStartTime"], f"{start:%Y-%m-%d}T00:00:00Z")
        self.assertEqual(b["dataEndTime"], f"{end - sp.dt.timedelta(days=1):%Y-%m-%d}T23:59:59Z")

    def test_queries_whole_week(self):
        doc = json.dumps({"dataByAsin": [{"searchQueryData": {"searchQuery": "yoga mat", "searchQueryVolume": 9}, "impressionData": {"asinImpressionCount": 3}, "clickData": {}, "purchaseData": {}}]}).encode()
        rc, out = self.run_cli("搜索词", "--asin", "B0XXXXXXXX", replies=[TOKEN, J({"reportId": "1"}, 202), J({"processingStatus": "DONE", "reportDocumentId": "d"}), J({"url": "https://x.s3.amazonaws.com/f"}), (200, {}, doc)])
        self.assertEqual(rc, 0, out); self.assertIn("yoga mat | 9 | 3", out)
        b = json.loads(self.sent[1].data); x, y = (sp.dt.date.fromisoformat(b[k][:10]) for k in ("dataStartTime", "dataEndTime"))
        self.assertEqual((x.weekday(), y.weekday(), (y - x).days), (6, 5, 6)); self.assertLess(y, sp.dt.date.today() + sp.dt.timedelta(days=1))

    def test_retry_429(self):
        rc, _ = self.run_cli("查", "/sellers/v1/account", replies=[TOKEN, J({}, 429), J({"payload": {}})])
        self.assertEqual((rc, self.slept), (0, [2]))

    def test_read_only(self):
        for m, p in (("PUT", "/listings/2021-08-01/items/A/B"), ("PATCH", "/listings/2021-08-01/items/A/B"), ("DELETE", "/x/y"), ("POST", "/feeds/2021-06-30/feeds"), ("POST", REP + "/1")):
            with self.assertRaises(sp.Stop): sp.guard(m, p)
        sp.guard("POST", REP, body={"reportType": "GET_SALES_AND_TRAFFIC_REPORT"})

    def test_no_buyer_data(self):
        for p, q in (("/orders/v0/orders/1/buyerInfo", None), ("/orders/v0/orders/1/address", None), ("/orders/2026-01-01/orders", {"includedData": "BUYER"}), ("https://evil.example/x", None)):
            with self.assertRaises(sp.Stop): sp.guard("GET", p, q)
        with self.assertRaises(sp.Stop): sp.guard("POST", REP, body={"reportType": "GET_FLAT_FILE_ORDER_REPORT_DATA_SHIPPING"})
        self.assertEqual(sp.scrub({"a": 1, "BuyerInfo": {}, "x": [{"shippingAddress": 1, "phone_model": 2}]}), {"a": 1, "x": [{"phone_model": 2}]})

    def test_no_way_around_buyer_check(self):
        """买家信息的检查，不能靠把参数写进路径、转义、换大小写绕过去。"""
        for p, q in (("/orders/x?includedData=BUYER", None), ("/orders/x%3FincludedData=BUYER", None), ("/orders/1/%62uyerInfo", None),
                     ("/orders/1/%25252562uyerInfo", None), ("/orders/x", {"IncludedData": "BUYER"}), ("/a/%2e%2e/b", None)):
            with self.assertRaises(sp.Stop, msg=p): sp.guard("GET", p, q)

    def test_never_follow_redirect_or_http(self):
        self.assertIsNone(sp._NoRedirect().redirect_request(None, None, 302, "", {}, "https://evil.example/"))
        with self.assertRaises(sp.Stop): self.old[3](sp.urllib.request.Request("http://api.amazon.com/x"))

    def test_download_link_stays_private(self):
        rc, out = self.run_cli("查", "/reports/2021-06-30/documents/abc")
        self.assertEqual((rc, self.sent), (1, [])); self.assertIn("取报表", out)
        self.assertTrue(sp.check_download("https://x.s3.amazonaws.com/f"))
        for u in ("http://x.s3.amazonaws.com/f", "https://amazonaws.com.evil.example/f", "https://evil.example/f"):
            with self.assertRaises(sp.Stop): sp.check_download(u)

    def test_log_has_no_values(self):
        self.run_cli("查", "/sellers/v1/account", "Atzr|LEAKV"); self.assertFalse(sp.LOG.exists())  # 贴错的：不执行，也不记
        self.assertEqual(self.run_cli("查", "/sellers/v1/account", "nextToken=PAGEV", replies=[TOKEN, J({})])[0], 0)
        t = sp.LOG.read_text(); self.assertNotIn("PAGEV", t); self.assertIn("sellers v1 nextToken=", t)

    def test_mask_and_error_code(self):
        t = sp.mask("amzn1.application-oa2-client.LEAKV Atza|LEAKV https://x/?code=LEAKV&state=LEAKV X-Amz-Signature=LEAKV")
        self.assertNotIn("LEAKV", t)
        self.assertEqual(sp.error_code({"error": "invalid_grant"}), "invalid_grant")
        self.assertNotIn("Atzr", sp.error_code({"error": "Atzr|LEAKV"}))

    def test_index_cannot_point_elsewhere(self):
        sp.INDEX.write_text(json.dumps({"shop1": {"JP": "some-other-secret"}}))
        rc, out = self.run_cli("库存")
        self.assertEqual((rc, self.sent), (1, [])); self.assertIn("授权清单里的钥匙名不对", out)

    def test_mistyped_key_is_never_echoed(self):
        """把钥匙误当参数贴进来：终端、流水、报错都不能再打印一遍。"""
        for bad in ("Atzr|LEAKV", "amzn1.oa2-cs.v1.LEAKV", "Atza%257CLEAKV", "code%3DLEAKV", "ZZLEAKV9x8y7z6w5v4u3t2", "LEAKV 带空格"):
            for argv in (["查", bad], ["查", "/x/y", bad], ["查", "/x/" + bad], ["查", "/x/y", "a=" + bad], ["报表", bad], ["报表", "GET_X", "--选项", bad], ["报表", "GET_X", "--选项", "a=" + bad],
                         ["取报表", bad], ["体检", bad], ["销量", "--asin", bad], ["销量", "--谁", bad], *([["销量", "--sku", bad]] if sp.has_key_mark(bad) else [])):
                if argv[-1] == "a=LEAKV 带空格" and argv[0] == "查": continue  # 搜索词可以带空格
                rc, out = self.run_cli(*argv); self.assertEqual((rc, self.sent), (1, []), argv); self.assertNotIn("LEAKV", out, argv)
            for argv in ([bad], ["销量", "--天", bad], ["销量", "--站点", bad], ["销量", "--店", bad], ["销量", "--没有这个", bad]):
                e = io.StringIO()
                with contextlib.redirect_stderr(e), contextlib.redirect_stdout(e):
                    try: rc = sp.main(argv)
                    except SystemExit as x: rc = x.code
                self.assertNotEqual(rc, 0, argv); self.assertEqual(self.sent, []); self.assertNotIn("LEAKV", e.getvalue(), argv)
        self.assertFalse(sp.LOG.exists())
        for x in ("nextToken=https://amazon.com/?code=LEAKV", "pageToken=Atzr|LEAKV", "nextToken=https://x/f?X-Amz-Signature=LEAKV"):
            rc, out = self.run_cli("查", "/x/y", x); self.assertEqual((rc, self.sent), (1, [])); self.assertNotIn("LEAKV", out)
        rc, out = self.run_cli("销量", "--sku", "Atzr|LEAKV", "--sku", "ok"); self.assertEqual((rc, self.sent), (1, [])); self.assertNotIn("LEAKV", out)

    def test_path_never_shown(self):
        """路径里就算混进了认不出的授权码，报错、流水、文件名都不带。"""
        path = "/catalog/2022-04-01/items/LEAKV-kLmN34PQrs78"
        for reply in (J({"errors": [{"code": "InvalidInput", "message": "bad"}]}, 400), J({"ok": 1})):
            rc, out = self.run_cli("查", path, replies=[TOKEN, reply]); self.assertNotIn("LEAKV", out); self.assertIn("catalog", out)
        self.assertFalse([f for f in sp.DATA.iterdir() if "LEAKV" in f.name])

    def test_bad_index_says_no_content(self):
        for c in ('{"shop1": ["Atzr|LEAKV"]}', '{"shop1": {"LEAKV": "x"}}', '{"shop1": {"JP": "Atzr|LEAKV"}}', 'LEAKV'):
            sp.INDEX.write_text(c)
            for cmd in ("库存", "体检"):
                rc, out = self.run_cli(cmd); self.assertEqual((rc, self.sent), (1, []), c); self.assertNotIn("LEAKV", out)

    def test_normal_input_still_works(self):
        for s in ("/catalog/2022-04-01/items/B0ABCDEFGH", "Yoga-Mat_Blue-2Pack-2026", "GET_FBA_ESTIMATED_FBA_FEES_TXT_DATA", "postedAfter=2026-12-01T00:00:00Z", "includedData=summaries,salesRanks,attributes"):
            self.assertFalse(sp.looks_like_key(s), s)
        self.assertEqual(self.run_cli("查", "/catalog/2022-04-01/items", "marketplaceIds=@", "keywords=yoga mat", "nextToken=aB3dE5fG7hJ9kL1mN3pQ==", replies=[TOKEN, J({})])[0], 0)
        self.assertIn("keywords=yoga+mat", self.sent[-1].full_url)

    def test_unexpected_error_says_no_content(self):
        def boom(req, secrets=()): raise KeyError("LEAKV")
        sp.send = boom; rc, out = self.run_cli("库存"); self.assertEqual(rc, 1); self.assertNotIn("LEAKV", out); self.assertIn("KeyError", out)

    def test_bad_config_says_no_content(self):
        import os, sys
        for c in ('{"default_site":"US","stores":{"Atzr|LEAKV":{}}}', '{"default_site":"LEAKV","stores":{"a":{}}}', '{"default_site":"US","stores":{"a":{"sites":["LEAKV"]}}}', '{"stores": LEAKV}', '{"default_site":"US","stores":{"LEAKV":{}}}', '{"default_site":["LEAKV"],"stores":{"a":{}}}',
                  '{"default_site":"US","stores":{"a":{"sites":[{"x":"LEAKV"}]}}}', r'{"default_site":"US","stores":{"a":{"name":"Atzr\u007cLEAKV"}}}', r'{"default_site":"US","user_agent":"Atzr\u007cLEAKV","stores":{"a":{}}}'):
            f = Path(self.tmp.name) / "c.json"; f.write_text(c)
            r = subprocess.run([sys.executable, str(HERE / "sp.py"), "体检"], env={**os.environ, "SELLER_KIT_CONFIG": str(f)}, capture_output=True, text=True)
            self.assertEqual(r.returncode, 1, r.stderr); self.assertNotIn("LEAKV", r.stdout + r.stderr); self.assertNotIn(self.tmp.name, r.stdout + r.stderr)

    def test_upper_case_signed_link_hidden(self):
        for u in ("https://x/f?X-AMZ-SECURITY-TOKEN=LEAKV&X-AMZ-SIGNATURE=LEAKV", "HTTPS://x/f?Signature=LEAKV", "https%3A%2F%2Fx%3FX-Amz-Signature%3DLEAKV"):
            self.assertNotIn("LEAKV", json.dumps(sp.hide_links({"a": [u]})), u)
        self.assertEqual(sp.hide_links({"a": "100% cotton", "b": "https://m.media-amazon.com/1.jpg"}), {"a": "100% cotton", "b": "https://m.media-amazon.com/1.jpg"})

    def test_same_second_keeps_both(self):
        old, sp.stamp = sp.stamp, lambda: "20260101_120000"
        try:
            for x in ("B0AAAAAAAA", "B0BBBBBBBB"): self.run_cli("查", f"/catalog/2022-04-01/items/{x}", replies=[TOKEN, J({"asin": x})])
        finally: sp.stamp = old
        self.assertEqual(sorted(json.loads(f.read_text())["asin"] for f in sp.DATA.glob("*.json")), ["B0AAAAAAAA", "B0BBBBBBBB"])

    def test_amazon_error_repeats_nothing(self):
        """亚马逊把用户填的内容、签名网址写进报错里，也不能显示、不能进流水。"""
        for sent, back in (("ZZLEAKV9x8y7z6w5v4u3t2", "Invalid sku ZZLEAKV9x8y7z6w5v4u3t2"), ("ok-sku", "see https://x/f?SIGNATURE=LEAKV"), ("ok-sku", "see https%3A%2F%2Fx%2Ff%3FX-AMZ-SIGNATURE%3DLEAKV")):
            rc, out = self.run_cli("销量", "--sku", sent, replies=[TOKEN, J({"errors": [{"code": "InvalidInput", "message": back}]}, 400)])
            self.assertEqual(rc, 1); self.assertNotIn("LEAKV", out, back); self.assertIn("HTTP 400", out)

    def test_mixed_case_sku_is_fine(self):
        rc, out = self.run_cli("销量", "--天", "7", "--sku", "BlueYogaMatSetOfTwo", replies=[TOKEN, J({"payload": []})]); self.assertEqual(rc, 0, out); self.assertIn("sku=BlueYogaMatSetOfTwo", self.sent[1].full_url)

    def test_signed_links_hidden(self):
        rc, out = self.run_cli("查", "/x/y", replies=[TOKEN, J({"a": [{"url": "https://x.s3.amazonaws.com/f?X-Amz-Signature=LEAKV"}], "img": "https://m.media-amazon.com/1.jpg"})])
        saved = next(sp.DATA.glob("*.json")).read_text()
        for t in (out, saved): self.assertNotIn("LEAKV", t); self.assertIn("1.jpg", t)
        self.assertEqual(self.run_cli("查", "/reports/2021-06-30/%64ocuments/abc")[0], 1)

    def test_more_buyer_columns(self):
        for k in ("billing-address-1", "customerPhone", "ship-to-name", "Address.Name", "Address", "customer-first-name", "address1", "mobile-phone", "收件人", "refresh_token"): self.assertEqual(sp.scrub({k: 1}), {}, k)
        for k in ("customer-comments", "sku", "marketplaceId", "fulfillment-center-id"): self.assertEqual(sp.scrub({k: 1}), {k: 1})
        t = sp.scrub({"customer-comments": "too small, call +1 555-010-9999 or a.b@x.com, bought 2"})["customer-comments"]
        self.assertIn("too small", t); self.assertIn("bought 2", t); self.assertNotIn("9999", t); self.assertNotIn("@", t)
        for x in ("202.555.0147", "202‑555‑0147", "alex＠example.com", "alex @ example.com"): self.assertNotIn(x[-5:], sp.tidy("customer-comments", "hi " + x))
        for t in ('{"nextToken": "LEAKV"}', "Atzr%7CLEAKV"): self.assertNotIn("LEAKV", sp.mask(t))

    def test_folder_already_there(self):
        """文件夹已经在了，就不要再去建。"""
        sp.ensure_dir(sp.DATA); self.assertTrue(sp.DATA.is_dir()); old = Path.mkdir
        def boom(*a, **k): raise FileExistsError("沙箱误报")
        Path.mkdir = boom
        try: sp.ensure_dir(sp.DATA)
        finally: Path.mkdir = old

    def test_errors_explained(self):
        self.assertIn("重新点一次授权", self.run_cli("体检", replies=[J({"error": "invalid_grant"}, 400)])[1])
        self.assertIn("美国 US还没存授权", self.run_cli("库存", "--站点", "US")[1])

    def test_recognise(self):
        got = {"client_id": None, "client_secret": None, "refresh_token": []}
        n = ck.recognise("ID：amzn1.application-oa2-client.0a1b\nSecret: amzn1.oa2-cs.v1.ff00\ntoken Atzr|IwEB-x_y/z=\n别的字", got)
        self.assertEqual((n, got), (3, {"client_id": "amzn1.application-oa2-client.0a1b", "client_secret": "amzn1.oa2-cs.v1.ff00", "refresh_token": ["Atzr|IwEB-x_y/z="]}))
        with self.assertRaises(ValueError): ck.recognise("amzn1.oa2-cs.v1.aa amzn1.oa2-cs.v1.bb", got)

    def test_many_tokens(self):
        """欧洲、沙特、阿联酋同在一个大区，但各有一串，不能互相覆盖；换新的要替换旧的。"""
        kept, sp_send = {}, sp.send
        ck.store_key, old = (lambda n, v, note: kept.__setitem__(n, v)), ck.store_key
        app = {"client_id": "i", "client_secret": "s"}
        try:
            for tok, rep, want in (
                    ("T1", [TOKEN, SITES("JP", off=("SG",))], ["JP"]),
                    ("T2", [TOKEN, DENY, SITES("US", "CA", "MX")], ["US", "CA", "MX"]),
                    ("T3", [TOKEN, DENY, DENY, SITES("UK", "DE", "FR")], ["UK", "DE", "FR"]),
                    ("T4", [TOKEN, DENY, DENY, SITES("SA")], ["SA"]),
                    ("T5", [TOKEN, DENY, DENY, SITES("AE")], ["AE"]),
                    ("T6", [TOKEN, SITES("AU")], ["AU"]),
                    ("T7", [TOKEN, DENY, DENY, SITES("ES", "IT")], ["ES", "IT"]),
                    ("T8", [TOKEN, DENY, DENY, SITES("UK", "DE")], ["UK", "DE"])):
                self.replies = rep
                self.assertEqual(ck.save_token("shop2", app, tok), want)
            m = sp.read_index()["shop2"]
            self.assertEqual({x: kept[m[x]] for x in m}, {"JP": "T1", "US": "T2", "CA": "T2", "MX": "T2", "UK": "T8", "DE": "T8", "SA": "T4", "AE": "T5", "AU": "T6", "ES": "T7", "IT": "T7"})
            self.assertEqual(sp.read_index()["shop1"], {"JP": "shop1-sp-token-jp-api-key"})
            self.replies = [TOKEN, DENY, DENY, DENY]
            with self.assertRaises(sp.Stop): ck.save_token("shop2", app, "T9")
        finally:
            ck.store_key = old

    def test_window_flow(self):
        """整个窗口走一遍：先粘授权，再粘 ID 和密钥，再连粘两串，最后粘错一次。"""
        kept = {}; sp.keychain = lambda n, read: kept.get(n)
        now = {"clip": ""}
        clips = ["Atzr|AAA", "amzn1.application-oa2-client.1 amzn1.oa2-cs.v1.2", "Atzr|SSS", "Atzr|SSS", "随便什么"]
        shown, n = [], len(clips)
        saved = (ck.store_key, ck.dialog, ck.choose_store, ck.clipboard, ck.clear_clipboard)
        ck.store_key = lambda k, v, note: kept.__setitem__(k, v)
        ck.dialog = lambda text, b, d: (shown.append(text), now.update(clip=clips.pop(0) if clips else ""), "读取剪贴板" if len(shown) <= n else "粘完了")[2]
        ck.choose_store, ck.clipboard, ck.clear_clipboard = (lambda: "shop2"), (lambda: now["clip"]), (lambda: now.update(clip=""))
        self.replies = [TOKEN, SITES("JP"), TOKEN, DENY, DENY, SITES("SA")]
        b = io.StringIO()
        try:
            with contextlib.redirect_stdout(b): rc = ck.main()
        finally:
            ck.store_key, ck.dialog, ck.choose_store, ck.clipboard, ck.clear_clipboard = saved
        self.assertEqual(rc, 0); self.assertIn("日本 JP、沙特 SA", b.getvalue())
        self.assertIn("还要 Client ID", shown[1]); self.assertIn("这一串管：日本 JP", shown[2]); self.assertIn("沙特 SA", shown[3])
        self.assertIn("刚才存过", shown[4]); self.assertIn("没认出钥匙", shown[5])
        for t in (*shown, b.getvalue()):
            for bad in ("Atzr|AAA", "Atzr|SSS", "oa2-cs.v1.2"): self.assertNotIn(bad, t)

    def test_real_keychain_roundtrip(self):
        name, real = f"sptest-{secrets.token_hex(8)}-api-key", self.old[2]
        ck.sp.keychain = real
        try:
            for v in ("Atzr|" + "Ab9_-/=" * 60, "Atzr|second"):
                ck.store_key(name, v, "测试，可删"); self.assertEqual(real(name, True), v)
        finally:
            subprocess.run(["security", "delete-generic-password", "-a", getpass.getuser(), "-s", name], capture_output=True)
        self.assertIsNone(real(name, False))


REP = sp.REPORTS_PATH
if __name__ == "__main__":
    unittest.main(verbosity=1)

# -*- coding: utf-8 -*-
"""离线测试：假钥匙、假网络、假窗口，不连亚马逊，不碰真的钥匙串和剪贴板。
跑法：python3 tests/test_connect_ads.py"""
import contextlib, datetime as dt, importlib.util, io, json, re, tempfile, unittest, urllib.parse
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
import os
os.environ["SELLER_KIT_CONFIG"] = str(Path(__file__).resolve().parent / "stores.test.json")
spec = importlib.util.spec_from_file_location("connect_ads", HERE / "connect_ads.py")
ads = importlib.util.module_from_spec(spec); spec.loader.exec_module(ads)
sp, ck = ads.sp, ads.ck

ID, SEC = "amzn1.application-oa2-client.oneads", "amzn1.oa2-cs.v1.SECRETV"
J = lambda o, c=200: (c, {}, json.dumps(o).encode())
TOK = J({"access_token": "Atza|ACCESSV", "refresh_token": "Atzr|REFRESHV"})
P = lambda site, pid, shop="ShopOne", acc="A1ONE": {"profileId": pid, "countryCode": site, "currencyCode": "X", "timezone": "T",
                                                     "accountInfo": {"id": acc, "type": "seller", "name": shop}}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (ads.INDEX, sp.keychain, sp.send, ck.store_key, ck.clipboard, ck.clear_clipboard, ck.jxa, ads.copy)
        ads.INDEX = Path(self.tmp.name) / "i.json"
        self.kc = {"shop1-sp-id-api-key": "amzn1.application-oa2-client.onesp", "shop2-ads-id-api-key": "amzn1.application-oa2-client.twoads"}
        sp.keychain = lambda n, read: (self.kc.get(n) if read else (n in self.kc) or None)
        ck.store_key = lambda n, v, note: self.kc.__setitem__(n, v)
        self.clip, self.sent, self.replies, self.shown = "", [], [], []
        ck.clipboard = lambda: self.clip
        ck.clear_clipboard = lambda: setattr(self, "clip", "")
        ads.copy = lambda t: setattr(self, "clip", t)
        def send(req, secrets=()):
            self.sent.append(req); return self.replies.pop(0)
        sp.send = send

    def tearDown(self):
        (ads.INDEX, sp.keychain, sp.send, ck.store_key, ck.clipboard, ck.clear_clipboard, ck.jxa, ads.copy) = self.old
        self.tmp.cleanup()

    def run_window(self, store, steps, argv=()):
        """steps：每弹一次窗，先跑一个动作（改剪贴板），再返回按下的按钮。"""
        steps = iter([lambda: sp.STORES[store], *steps])
        def jxa(body):
            self.shown.append(re.sub(r"\\u([0-9a-f]{4})", lambda m: chr(int(m[1], 16)), body)); return next(steps)()
        ck.jxa = jxa
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            rc = ads.main(list(argv))
        blob = b.getvalue() + "".join(self.shown) + (ads.INDEX.read_text() if ads.INDEX.exists() else "")
        for s in ("SECRETV", "ACCESSV", "REFRESHV", "CODEV"):
            self.assertNotIn(s, blob)
        self.assertEqual(self.replies, []); self.assertIsNone(next(steps, None))
        return rc, blob

    def paste(self, text):
        return lambda: (setattr(self, "clip", text), "读取剪贴板")[1]

    def allow(self, **change):
        """假装浏览器：打开剪贴板里的授权链接，点允许，复制跳转后的地址。"""
        def go():
            u = urllib.parse.urlsplit(self.clip); q = dict(urllib.parse.parse_qsl(u.query)); self.opened = (u.netloc, q)
            self.clip = "https://www.amazon.com/?" + urllib.parse.urlencode({"code": "CODEV", "scope": q["scope"], "state": q["state"], **change})
            return "读取剪贴板"
        return go


class Tests(Base):
    def test_whole_path_two_regions(self):
        """钥匙 → 美国入口只看到美加墨 → 远东入口补上日本 → 全齐。"""
        self.replies = [TOK, J([]), J([P("US", 2), P("CA", 3), P("MX", 4)]), J([]), TOK, J([P("JP", 1)]), J([]), J([])]
        rc, out = self.run_window("shop1", [self.paste(ID), self.paste(SEC), self.allow(), lambda: "对，存下来",
                                              self.allow(), lambda: "对，存下来", lambda: "好"])
        self.assertEqual(rc, 0); self.assertIn("还没接通：无", out); self.assertEqual(self.clip, "")
        self.assertEqual(self.opened[0], "apac.account.amazon.com"); self.assertEqual(self.opened[1]["redirect_uri"], "https://amazon.com")
        self.assertEqual(self.opened[1]["scope"], "advertising::campaign_management")
        self.assertEqual(self.kc["shop1-ads-token-fe-api-key"], "Atzr|REFRESHV"); self.assertEqual(self.kc["shop1-ads-secret-api-key"], SEC)
        body = dict(urllib.parse.parse_qsl(self.sent[0].data.decode()))
        self.assertEqual((body["grant_type"], body["code"], body["redirect_uri"]), ("authorization_code", "CODEV", "https://amazon.com"))
        self.assertEqual(self.sent[1].full_url, "https://advertising-api-fe.amazon.com/v2/profiles")
        self.assertTrue(all(r.get_method() == "GET" for r in self.sent[1:4]))

    def test_one_grant_covers_all(self):
        """一次授权就看到全部站点：不再要求去北美点第二次。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        self.replies = [TOK, J([P("JP", 1)]), J([P("US", 2), P("CA", 3), P("MX", 4)]), J([])]
        rc, out = self.run_window("shop1", [self.allow(), lambda: "对，存下来", lambda: "好"])
        self.assertEqual(rc, 0); self.assertEqual(self.opened[0], "www.amazon.com"); self.assertNotIn("shop1-ads-token-fe-api-key", self.kc)

    def test_wrong_app_and_wrong_store_keys(self):
        rc, out = self.run_window("shop1", [self.paste(self.kc["shop1-sp-id-api-key"]), self.paste(self.kc["shop2-ads-id-api-key"]), lambda: "没做完，先关掉"])
        self.assertIn("店铺接口那个应用", out); self.assertIn("是 二号店 的广告接口", out); self.assertNotIn("shop1-ads-id-api-key", self.kc)

    def test_bad_addresses(self):
        """没打开链接、没有授权码、别的链接跳出来的、点了拒绝：都不联网、不存。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        rc, out = self.run_window("shop1", [lambda: "读取剪贴板", self.paste("https://www.amazon.com/"),
                                              self.paste("https://www.amazon.com/?code=CODEV&state=old"),
                                              self.paste("https://www.amazon.com/?error=access_denied"), lambda: "没做完，先关掉"])
        self.assertEqual(self.sent, [])
        for x in ("剪贴板里还是授权链接", "没有授权码", "不是刚才那条链接", "access_denied"):
            self.assertIn(x, out)

    def test_foreign_address_and_error_text(self):
        """别的网站的地址不收；地址里带的说明文字不显示。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        rc, out = self.run_window("shop1", [self.paste("https://amazon.com.evil.example/?code=CODEV&state=x"), self.paste("http://www.amazon.com/?code=CODEV&state=x"),
                                              self.paste("https://www.amazon.com/?error=access_denied&error_description=REFRESHV"), lambda: "没做完，先关掉"])
        self.assertEqual(self.sent, []); self.assertIn("不是亚马逊的网址", out)

    def test_wrong_paste_never_left_for_browser(self):
        """第二段误复制了钥匙：下一个弹窗说“链接已经放进剪贴板”时，剪贴板里必须真的是链接。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC}); seen = []
        def look(): seen.append(self.clip); return "没做完，先关掉"
        self.run_window("shop1", [self.paste("Atzr|REFRESHV"), look])
        self.assertTrue(seen[0].startswith("https://www.amazon.com/ap/oa?")); self.assertNotIn("REFRESHV", seen[0])

    def test_link_not_copied_is_told(self):
        """链接没放进剪贴板，就不能叫人去粘贴。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC}); ads.copy = lambda t: None
        rc, out = self.run_window("shop1", [lambda: "再试一次", lambda: "没做完，先关掉"])
        self.assertIn("没能放进剪贴板", out); self.assertNotIn("授权链接已经放进剪贴板了", out)

    def test_only_real_amazon_hosts(self):
        for u in ("https://amazon.test/?code=C&state=s", "https://amazon.com.xx/?code=C&state=s", "https://x.amazon.com.evil/?code=C&state=s", "https://a:b@www.amazon.com/?code=C&state=s", "https://www.amazon.com:8443/?code=C&state=s", "https://www.amazon.com/?code=C&code=D&state=s"):
            with self.assertRaises(sp.Stop): ads.code_from(u, "s")
        self.assertEqual(ads.code_from("https://www.amazon.com/?code=C&state=s", "s"), "C"); self.assertEqual(ads.code_from("https://amazon.com/?code=C&state=s", "s"), "C")

    def test_clipboard_not_cleared_is_told(self):
        """清不掉剪贴板，要明说，不能报“已清空”。"""
        self.clip = "Atza|ACCESSV"; ck.clear_clipboard = lambda: None; told = []; ck.jxa = lambda b: told.append(b) or ""
        self.assertEqual(ck.clear_note(), ck.NOT_CLEARED)
        with contextlib.redirect_stdout(io.StringIO()) as o: ck.wipe_leftover()
        self.assertIn("没清掉", o.getvalue()); self.assertEqual(len(told), 1)
        def broken(): raise RuntimeError
        ck.clipboard = broken; self.assertEqual(ck.clear_note(), ck.NOT_CLEARED)

    def test_plain_code_wiped_and_normal_text_kept(self):
        """授权码没有固定开头，也要清；平常复制的话和网址不动。"""
        for x, want in (("ZZkAbcdeFgHiJkLmNoPq", ""), ("abcdefghijklmnopqrstuv", ""), ("今天下午三点开会", "今天下午三点开会"), ("https://example.com/a", "https://example.com/a")):
            self.clip = x; ck.wipe_leftover(); self.assertEqual(self.clip, want)
        for x, want in (("GET_SALES_AND_TRAFFIC_REPORT",) * 2, ("QuarterlyReport2026.xlsx",) * 2, ("Atzr|REFRESHV", "")):  # 打开前就有的：普通文字留着，钥匙照样清
            self.clip = x; self.run_window("shop1", [lambda: "没做完，先关掉"]); self.assertEqual(self.clip, want)

    def test_bad_index_and_odd_address(self):
        ads.INDEX.write_text('{"shop1": {"授权": {"Atzr|REFRESHV": {"授权日": "2026-12-31", "到期": "2027-12-31"}}, "账户": []}}')
        b = io.StringIO()
        with contextlib.redirect_stdout(b): self.assertEqual(ads.main(["体检", "--店", "shop1"]), 1)
        self.assertNotIn("REFRESHV", b.getvalue())
        for u in ("https://[Atzr|REFRESHV]/?code=C", "https://amazon.com/?code=C&code=&state=s", "https://amazon.com/?code=%20&state=s"):
            with self.assertRaises(sp.Stop) as e: ads.code_from(u, "s")
            self.assertNotIn("REFRESHV", str(e.exception))

    def test_clipboard_wiped_on_close(self):
        """复制了钥匙没读就关掉，也要清空。"""
        self.run_window("shop1", [lambda: (setattr(self, "clip", SEC), "没做完，先关掉")[1]]); self.assertEqual(self.clip, "")

    def test_other_store_is_refused(self):
        """登着 二号店 的号给 shop1 授权：拒绝。"""
        ads.INDEX.write_text(json.dumps({"shop2": {"授权": {}, "账户": [{"站点": "JP", "profileId": "9", "账号编号": "A1TWO", "用哪串": "x"}]}}))
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        self.replies = [TOK, J([P("JP", 9, "ShopTwo", "A1TWO")]), J([]), J([])]
        rc, out = self.run_window("shop1", [self.allow(), lambda: "没做完，先关掉"])
        self.assertIn("看到的是 二号店 的广告账户", out); self.assertFalse([k for k in self.kc if "ads-token" in k])

    def test_user_says_not_mine_and_empty_and_expired(self):
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        self.replies = [TOK, J([P("JP", 1)]), J([]), J([]), TOK, J([]), J({"message": "no"}, 403), J([]), J({"error": "invalid_grant"}, 400)]
        rc, out = self.run_window("shop1", [self.allow(), lambda: "不是，别存", self.allow(), self.allow(), lambda: "没做完，先关掉"])
        self.assertFalse([k for k in self.kc if "ads-token" in k])
        self.assertIn("没看到任何广告账户", out); self.assertIn("只有 5 分钟", out); self.assertFalse(ads.INDEX.exists())

    def test_replace_secret_midway(self):
        """密钥贴错了，在授权那一段也能换。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": "amzn1.oa2-cs.v1.WRONG"})
        self.replies = [J({"error": "invalid_client"}, 401), TOK, J([P("JP", 1)]), J([P("US", 2), P("CA", 3), P("MX", 4)]), J([])]
        rc, out = self.run_window("shop1", [self.allow(), self.paste(SEC), self.allow(), lambda: "对，存下来", lambda: "好"])
        self.assertIn("Client Secret 不对", out); self.assertEqual(self.kc["shop1-ads-secret-api-key"], SEC)

    def test_choose_entry(self):
        """可以指定先走哪个入口。"""
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC})
        self.replies = [TOK, J([P("JP", 1)]), J([P("US", 2), P("CA", 3), P("MX", 4)]), J([])]
        self.run_window("shop1", [self.allow(), lambda: "对，存下来", lambda: "好"], ["--先", "fe"])
        self.assertEqual(self.opened[0], "apac.account.amazon.com"); self.assertIn("shop1-ads-token-fe-api-key", self.kc)

    def test_shop2_regions_and_expiry(self):
        ads.save("shop2", "eu", "Atzr|REFRESHV", [{"站点": s, "大区": "eu", "profileId": s, "名称": "ShopTwo", "类型": "seller", "账号编号": "A1TWO", "币种": "", "时区": ""}
                  for s in "IN TR".split()], today=dt.date(2026, 12, 31))
        self.assertEqual(ads.missing("shop2"), ["JP", "US"]); self.assertEqual(ads.first_todo("shop2"), (["fe", "na"], False))
        self.assertEqual(ads.read_index()["shop2"]["授权"]["shop2-ads-token-eu-api-key"]["到期"], "2027-12-31")

    def test_health(self):
        self.kc.update({"shop1-ads-id-api-key": ID, "shop1-ads-secret-api-key": SEC, "shop1-ads-token-fe-api-key": "Atzr|REFRESHV"})
        ads.INDEX.write_text(json.dumps({"shop1": {"授权": {"shop1-ads-token-fe-api-key": {"授权日": "2026-12-31", "到期": "2027-12-31"}},
                                                     "账户": [{"站点": "JP", "profileId": "1", "账号编号": "A1ONE", "用哪串": "x"}]}}))
        self.replies = [TOK, J([P("JP", 1)]), J([]), J([])]; b = io.StringIO()
        with contextlib.redirect_stdout(b):
            self.assertEqual(ads.main(["体检", "--店", "shop1"]), 0)
        self.assertIn("日本 JP", b.getvalue()); self.assertNotIn("REFRESHV", b.getvalue())


if __name__ == "__main__":
    unittest.main()

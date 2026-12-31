#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小工具：把一个店的广告接口（Amazon Ads API）接上。

    python3 connect_ads.py          打开窗口（有好几个店时，加 --店 shop1 就不用选）
    python3 connect_ads.py 体检      看接通了哪些站点（只读，AI 可以跑）

窗口做两段：
  1. 复制 Client ID 和 Client Secret，点“读取剪贴板”，存进 Mac 钥匙串。
  2. 窗口把授权链接放进剪贴板 → 你在那个店自己的浏览器里打开、点“允许” → 复制跳转后的整条地址
     → 点“读取剪贴板”。窗口换到长期授权（365 天），列出看到的广告账户，你确认是这个店才存。

每个店分开存。拿错应用、拿错店、链接对不上，都会停下来，不存。
钥匙不显示、不写文件、不进日志。哪个站点的广告账户用哪一串，记在 local/广告授权清单.json（没有钥匙）。
这个文件只查“有哪些广告账户”，不改广告。AI 可以替你打开窗口，但不要让它往里贴钥匙、也不要让它替你点允许。
"""
import datetime as dt
import importlib.util
import json
import secrets
import subprocess
import sys
import urllib.parse
import urllib.request
from pathlib import Path


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


ck = _load("save_keys")
sp = ck.sp

INDEX = sp.LOCAL / "广告授权清单.json"
REDIRECT = "https://amazon.com"  # 要和 Web Settings 里填的一字不差
SCOPE = "advertising::campaign_management"
CONSENT = {"fe": "https://apac.account.amazon.com/ap/oa", "na": "https://www.amazon.com/ap/oa",
           "eu": "https://eu.account.amazon.com/ap/oa"}
API = {"fe": "https://advertising-api-fe.amazon.com", "na": "https://advertising-api.amazon.com",
       "eu": "https://advertising-api-eu.amazon.com"}
WHERE = {k: v.get("browser") or "这个店平时用的浏览器里" for k, v in sp.CONFIG["stores"].items()}
# 配置里写的站点，用来提示还差哪些
EXPECT = {k: v.get("sites", []) for k, v in sp.CONFIG["stores"].items()}
TITLE = "接亚马逊广告接口"
AMAZON = {"amazon." + x for x in "com com.au ca co.uk de fr it es nl se pl com.be ie com.tr ae sa eg in co.jp sg com.mx com.br co.za".split()}


def names(store):
    return {"client_id": f"{store}-ads-id-api-key", "client_secret": f"{store}-ads-secret-api-key"}


def read_index():
    try:
        d = json.loads(INDEX.read_text(encoding="utf-8"))
        days = [dt.date.fromisoformat(v[k]) for rec in d.values() for v in rec["授权"].values() for k in ("授权日", "到期")]
        names_ok = all(sp.own_token(store, "ads", n) for store, rec in d.items() for n in rec["授权"])
        if names_ok and len(days) % 2 == 0 and not sp.has_key_mark(json.dumps(d, ensure_ascii=False)) and all(
                isinstance(a["站点"], str) and len(a["站点"]) <= 3 for rec in d.values() for a in rec["账户"]):
            return d
    except FileNotFoundError:
        return {}
    except (ValueError, KeyError, AttributeError, TypeError):
        pass
    raise sp.Stop("广告授权清单的格式不对，可能被改过。把 local/广告授权清单.json 移走，重新授权一次。")


def sites_of(store):
    return list(dict.fromkeys(a["站点"] for a in read_index().get(store, {}).get("账户", [])))


def missing(store):
    have = sites_of(store)
    return [x for x in EXPECT[store] if x not in have]


# ───────── 检查和联网 ─────────

def wrong_app(store, kind, value):
    """贴成别的应用、别的店的钥匙时，返回一句提醒。"""
    for s, label in sp.STORES.items():
        if sp.keychain(sp.app_names(s)[kind], read=True) == value:
            return f"这一串是 {label} 店铺接口那个应用的，不是广告接口的。要用 developer.amazon.com 里 Login with Amazon 页面上的。"
        if s != store and sp.keychain(names(s)[kind], read=True) == value:
            return f"这一串是 {label} 的广告接口，不是 {sp.STORES[store]} 的。看一下是不是开错了浏览器。"
    return ""


def consent_url(region, client_id, state):
    return CONSENT[region] + "?" + urllib.parse.urlencode(
        {"client_id": client_id, "scope": SCOPE, "response_type": "code", "redirect_uri": REDIRECT, "state": state})


def code_from(text, state):
    """从跳转后的地址里取授权码。对不上就报错。"""
    text = text.strip()
    if text.startswith(tuple(CONSENT.values())):
        raise sp.Stop("剪贴板里还是授权链接。先去店铺浏览器打开它、点“允许”，等页面跳到亚马逊首页，再复制地址栏的整条地址。")
    try:
        u = urllib.parse.urlsplit(text)
        q = urllib.parse.parse_qs(u.query, keep_blank_values=True)
    except ValueError:
        raise sp.Stop("这条地址的格式不对，没有用。要复制点“允许”之后跳到的那一页。") from None
    if (q.get("code") or q.get("error")) and (u.scheme != "https" or u.netloc.lower().removeprefix("www.") not in AMAZON):
        raise sp.Stop("这条地址不是亚马逊的网址，没有用。要复制点“允许”之后跳到的那一页。")
    if q.get("error"):  # 只显示固定的错误代号，不把地址里的其他文字带出来
        raise sp.Stop(f"亚马逊说授权没成功：{sp.error_code({'error': q['error'][0]})}。重新点一次“允许”。")
    if not any(x.strip() for x in q.get("code", [])):
        raise sp.Stop("这条地址里没有授权码（code=）。要复制点“允许”之后跳到的那一页，从 https 到最后一个字全部复制。")
    if len(q["code"]) != 1:
        raise sp.Stop("这条地址里有不止一个授权码，不对劲，没有用。重新点一次“允许”。")
    if q.get("state") != [state]:
        raise sp.Stop("这条地址不是刚才那条链接跳出来的（可能是上一次的，或者另一个店的）。用现在这条链接重新点一次“允许”。")
    return q["code"][0]


def exchange(app, code):
    """授权码换 (临时通行证, 长期授权)。"""
    data = urllib.parse.urlencode({"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT, **app}).encode()
    req = urllib.request.Request(sp.TOKEN_URL, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    status, _, raw = sp.send(req, [app["client_secret"], code])
    body = sp.parse(raw)
    if status == 200 and body.get("access_token") and body.get("refresh_token"):
        return body["access_token"], body["refresh_token"]
    err = sp.error_code(body)
    hint = {"invalid_client": "Client ID 或 Client Secret 不对。重新复制这两串，再点一次“允许”。",
            "invalid_grant": "授权码过期了或者用过了（只有 5 分钟，只能用一次）。重新点一次“允许”。",
            "invalid_request": "多半是授权码过期，或者 Web Settings 里的返回网址不是 https://amazon.com。",
            "unauthorized_client": "这个应用还没有绑上广告权限，先做 docs/02 的第 4 步。"}.get(err, "")
    raise sp.Stop(f"换授权失败，HTTP {status} {err}。{hint}")


def list_accounts(client_id, access):
    """三个大区各问一次有哪些广告账户。返回 (账户清单, 出错说明)。"""
    out, errs = [], []
    for region, base in API.items():
        req = urllib.request.Request(base + "/v2/profiles", headers={
            "Amazon-Advertising-API-ClientId": client_id, "Authorization": f"Bearer {access}",
            "Accept": "application/json", "User-Agent": sp.USER_AGENT})
        try:
            status, _, raw = sp.send(req, [access])
        except sp.Stop as err:
            errs.append(f"{sp.REGIONS[region][0]}：{err}")
            continue
        rows = sp.parse(raw)
        if status != 200 or not isinstance(rows, list):
            errs.append(f"{sp.REGIONS[region][0]}：HTTP {status} {sp.mask(raw[:160].decode('utf-8', 'replace'), [access])}")
            continue
        for r in rows:
            info, site = r.get("accountInfo") or {}, r.get("countryCode", "?")
            out.append({"站点": {"GB": "UK"}.get(site, site), "大区": region, "profileId": str(r.get("profileId", "")),
                        "名称": info.get("name", ""), "类型": info.get("type", ""), "账号编号": info.get("id", ""),
                        "币种": r.get("currencyCode", ""), "时区": r.get("timezone", "")})
    return out, errs


def check_store(store, accounts):
    """这些账户已经登记在另一个店名下，就是登错了账号。"""
    mine = {a["profileId"] for a in accounts} | {a["账号编号"] for a in accounts if a["账号编号"]}
    for other, rec in read_index().items():
        if other != store and mine & {v for a in rec.get("账户", []) for v in (a["profileId"], a["账号编号"])}:
            raise sp.Stop(f"看到的是 {sp.STORES[other]} 的广告账户，不是 {sp.STORES[store]} 的。没有存。看一下浏览器里登录的是哪个店。")


def describe(accounts):
    shops = {}
    for a in accounts:
        shops.setdefault((a["名称"] or "（没有名称）", a["类型"]), []).append(a["站点"])
    return "\n".join(f"　{n}（{t}）：{sp.zh(list(dict.fromkeys(s)))}" for (n, t), s in shops.items())


def save(store, region, token, accounts, today=None):
    """存长期授权，更新清单。"""
    today = today or dt.date.today()
    name = f"{store}-ads-token-{region}-api-key"
    ck.store_key(name, token, f"{sp.STORES[store]} 广告接口，{today.isoformat()} 授权"[:120])
    index = read_index()
    rec = index.setdefault(store, {"授权": {}, "账户": []})
    rec["授权"][name] = {"授权日": today.isoformat(), "到期": (today + dt.timedelta(days=365)).isoformat()}
    new = {a["profileId"] for a in accounts}
    rec["账户"] = ([a for a in rec["账户"] if a["用哪串"] != name and a["profileId"] not in new]
                 + [{**a, "用哪串": name} for a in accounts])
    sp.ensure_dir(INDEX.parent)
    INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")


# ───────── 窗口 ─────────

def copy(text):
    subprocess.run(["pbcopy"], input=text, text=True)


def dialog(text, buttons, default):
    return ck.jxa(f"app.displayDialog({json.dumps(text)},{{withTitle:{json.dumps(TITLE)},buttons:{json.dumps(buttons)},"
                  f"defaultButton:{json.dumps(default)}}}).buttonReturned")


def choose_store():
    labels = list(sp.STORES.values())
    if len(labels) == 1:
        return next(iter(sp.STORES))
    out = ck.jxa(f"const r=app.chooseFromList({json.dumps(labels)},{{withTitle:{json.dumps(TITLE)},"
                 f"withPrompt:'接哪个店的广告接口？',okButtonName:'下一步',cancelButtonName:'取消'}});r===false?'':r[0]")
    if not out:
        raise ck.Cancelled
    return next(k for k, v in sp.STORES.items() if v == out)


def take_keys(store, app, text):
    """从剪贴板文字里收 Client ID / Client Secret，返回提示。"""
    got = {"client_id": None, "client_secret": None, "refresh_token": []}
    if not ck.recognise(text, got) or not (got["client_id"] or got["client_secret"]):
        return "⚠️ 剪贴板里没认出 Client ID 或 Client Secret。看一下开头对不对，再复制一次。"
    tips = []
    for kind, name in names(store).items():
        value = got[kind]
        if not value:
            continue
        bad = wrong_app(store, kind, value)
        if bad:
            tips.append("❌ 没存。" + bad)
        elif value == app[kind]:
            tips.append(f"这一把以前存过：{ck.ZH[kind]}")
        else:
            ck.store_key(name, value, f"{sp.STORES[store]} 广告接口")
            app[kind] = value
            tips.append(f"✅ 存好了：{ck.ZH[kind]}")
    return "\n".join(tips) + "\n" + ck.clear_note()


def authorise(store, app, region, state, text):
    """用跳转后的地址完成一次授权。返回 (成没成, 提示)。"""
    code = code_from(text, state)
    ck.clear_clipboard()
    access, refresh = exchange(app, code)
    accounts, errs = list_accounts(app["client_id"], access)
    if not accounts:
        raise sp.Stop("授权通了，但没看到任何广告账户，所以没存。看一下登录的是不是这个店的主账号。" + "\n".join(["", *errs]))
    check_store(store, accounts)
    ok = "对，存下来"
    if dialog(f"亚马逊说，这次授权能看到这些广告账户：\n\n{describe(accounts)}\n\n这是 {sp.STORES[store]} 吗？"
              + ("\n\n没问到的大区：\n" + "\n".join(errs) if errs else ""), ["不是，别存", ok], ok) != ok:
        return False, "没有存。看一下浏览器里登录的是哪个店，再重新点一次“允许”。"
    save(store, region, refresh, accounts)
    return True, "✅ 授权存好了，能看到：" + sp.zh(sorted({a["站点"] for a in accounts}))


def status(store, app):
    lines = [f"{'✅' if app[k] else '⬜️'} {ck.ZH[k]}" for k in names(store)]
    return "\n".join([*lines, f"\n已经接通的站点：{sp.zh(sites_of(store))}", f"还没接通的：{sp.zh(missing(store))}"])


def first_todo(store):
    """要去哪几个大区点授权。全都有了就问要不要续期。"""
    left = missing(store)
    todo = [r for r in CONSENT if any(sp.SITES[x][0] == r for x in left)]
    if todo:
        return todo, False
    rec = read_index()[store]["授权"]
    day = min(v["到期"] for v in rec.values())
    if dialog(f"{sp.STORES[store]} 的广告接口都接好了。\n最早一串授权 {day} 到期。\n\n要重新授权（续期）吗？",
              ["不用", "重新授权"], "不用") == "不用":
        return [], False
    return [r for r in CONSENT if f"{store}-ads-token-{r}-api-key" in rec], True


def window(store=None, first="na"):
    store = store or choose_store()
    app = {k: sp.keychain(n, read=True) for k, n in names(store).items()}
    todo, renew = first_todo(store)
    todo.sort(key=lambda r: r != first)  # 默认先走美国入口：实测点一次，三个大区的站点都通；远东入口要经过日本站，代理可能连不上
    tip, state, stop = "", None, "没做完，先关掉"
    while todo:
        if not all(app.values()):
            pick = dialog((tip + "\n\n" if tip else "") + f"第一段：存钥匙（{sp.STORES[store]}）\n\n"
                          f"在{WHERE[store]}，打开 developer.amazon.com 的 Login with Amazon，找到广告那个应用，"
                          "把 Client ID 和 Client Secret 各复制一次。每复制一串，点一下“读取剪贴板”。\n\n" + status(store, app),
                          [stop, "读取剪贴板"], "读取剪贴板")
            if pick == stop:
                break
            tip = take_keys(store, app, ck.clipboard())
            continue
        region = todo[0]
        state = state or secrets.token_urlsafe(16)
        link = consent_url(region, app["client_id"], state)
        copy(link)  # 每次弹窗之前都重新放一遍：上一次读到的可能是贴错的钥匙，不能让人拿去浏览器里粘贴
        try:
            copied = ck.clipboard() == link
        except RuntimeError:
            copied = False
        if not copied:
            ck.clear_clipboard()
            if dialog("⚠️ 授权链接没能放进剪贴板。先不要去浏览器里粘贴。\n\n点“再试一次”。还不行就关掉小工具重开。", [stop, "再试一次"], "再试一次") == stop:
                break
            continue
        pick = dialog((tip + "\n\n" if tip else "") + f"第二段：点“允许”（{sp.STORES[store]} · {sp.REGIONS[region][0]}）\n\n"
                      "授权链接已经放进剪贴板了。\n"
                      f"1. 去{WHERE[store]}，新开标签页，粘贴，回车。\n"
                      "2. 选“All current and future accounts”（所有当前和未来的账户），点 Continue，再点允许。\n"
                      "3. 跳到亚马逊首页就是成功了。复制地址栏里的整条地址（带 code=）。\n"
                      "4. 5 分钟内回到这里，点“读取剪贴板”。\n\n" + status(store, app),
                      [stop, "重新复制链接", "读取剪贴板"], "读取剪贴板")
        if pick == stop:
            break
        if pick == "重新复制链接":
            state, tip = None, "链接换了一条新的，已经放进剪贴板。"
            continue
        text = ck.clipboard()
        if ck.PATTERNS["client_secret"].search(text):  # 中途发现钥匙贴错了，允许换
            tip, state = take_keys(store, app, text), None
            tip += "\n新的授权链接已经放进剪贴板。"
            continue
        try:
            done, tip = authorise(store, app, region, state, text)
        except sp.Stop as err:
            done, tip = False, "❌ " + sp.mask(str(err))
            if "剪贴板里还是授权链接" in tip or "没有授权码" in tip:
                continue  # 链接还有效，不用换
        state = None
        if done:
            left = missing(store)
            todo = [r for r in todo[1:] if renew or any(sp.SITES[x][0] == r for x in left)]
        else:
            tip += "\n新的授权链接已经放进剪贴板。"
    left = missing(store)
    text = f"{sp.STORES[store]} 已经接通：{sp.zh(sites_of(store))}\n还没接通：{sp.zh(left)}"
    if not todo:
        dialog((tip + "\n\n" if tip else "") + text + ("\n\n没接通的，可能是那个站点还没开过广告。" if left else ""), ["好"], "好")
    print(text)
    return 0


# ───────── 体检 ─────────

def health(stores):
    bad = 0
    for store in stores:
        rec = read_index().get(store)
        if not rec:
            print(f"{sp.STORES[store]}：还没接。打开小工具：python3 connect_ads.py")
            continue
        app = {k: sp.keychain(n, read=True) for k, n in names(store).items()}
        for name, info in rec["授权"].items():
            token = sp.keychain(sp.own_token(store, "ads", name), read=True)
            if not token or not all(app.values()):
                bad += 1
                print(f"  ❌ {name}：钥匙取不出来。" + sp.SANDBOX_HINT)
                continue
            try:
                accounts, errs = list_accounts(app["client_id"], sp.get_access_token({**app, "refresh_token": token}))
            except sp.Stop as err:
                accounts, errs = [], [str(err)]
            bad += bool(errs) or not accounts
            print(f"{sp.STORES[store]}　{name}　{info['到期']} 到期")
            if accounts:
                print(describe(accounts))
            for x in errs:
                print("  ❌", sp.mask(x))
        print(f"  还没接通：{sp.zh(missing(store))}")
    return 1 if bad else 0


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if sp.refuse_keys(argv):
        return 1
    p = sp.Parser(description="接亚马逊广告接口。不带参数就是打开小工具。")
    p.add_argument("cmd", nargs="?", choices=["体检"])
    p.add_argument("--店", dest="store", choices=list(sp.STORES))
    p.add_argument("--先", dest="first", choices=list(CONSENT), default="na", help="先走哪个大区的入口，默认美国")
    a = p.parse_args(argv)
    try:
        if a.cmd:
            return health([a.store] if a.store else list(sp.STORES))
        ck.remember_clipboard()
        try:
            return window(a.store, a.first)
        finally:
            ck.wipe_leftover()
    except ck.Cancelled:
        print("小工具关了。已经提示“存好了”的都在，没提示的没存。")
    except (sp.Stop, RuntimeError) as err:
        print("出错停了：", sp.mask(str(err)))
    return 1


if __name__ == "__main__":
    sys.exit(main())

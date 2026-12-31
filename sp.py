#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""亚马逊店铺接口（SP-API）命令行，给卖家自己和自己的 AI 助手用。**只读，改不了店铺。**

    python3 sp.py 体检                                  钥匙齐不齐、连不连得上、开通了哪些站点
    python3 sp.py 库存                                  FBA 库存（可售、在途、预留、不可售）
    python3 sp.py 销量 --天 30 --按 周                   订单数、件数、销售额；加 --asin 或 --sku 看单个
    python3 sp.py 搜索词 --asin B0XXXXXXXX              买家搜什么词看到它、点了、买了（按整周）
    python3 sp.py 商品表                                全部 Listing 清单
    python3 sp.py 报表 GET_SALES_AND_TRAFFIC_REPORT --天 7 --选项 asinGranularity=CHILD --选项 dateGranularity=DAY
    python3 sp.py 查 /catalog/2022-04-01/items/B0XXXXXXXX marketplaceIds=@ includedData=summaries,salesRanks

共用选项（放哪都行）：--店 shop1　--站点 US　--谁 claude
只存了一个店的钥匙时 --店 可以不写。--站点 不写就用配置里的默认站点。“@”会换成站点编号。
每个卖家账号一串授权（北美一串、欧洲一串，澳洲、日本、沙特、阿联酋各一串），哪个站点用哪一串记在 local/授权清单.json。

钥匙在 Mac 钥匙串里，运行时现取，不显示、不写文件。完整结果存进 local/数据/，屏幕只打摘要。
只用 Python 自带库。
"""
import argparse
import csv
import datetime as dt
import getpass
import gzip
import http.client
import io
import json
import os
import re
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / "local"  # 你自己的配置、清单、数据、流水都在这里，整个文件夹不进 git
DATA, LOG = LOCAL / "数据", LOCAL / "操作流水.jsonl"
INDEX = LOCAL / "授权清单.json"  # {店: {站点: 钥匙名}}，只有名字，没有钥匙
TOKEN_URL = "https://api.amazon.com/auth/o2/token"
REGIONS = {"fe": ("远东", "https://sellingpartnerapi-fe.amazon.com"),
           "na": ("北美", "https://sellingpartnerapi-na.amazon.com"),
           "eu": ("欧洲（含中东）", "https://sellingpartnerapi-eu.amazon.com")}
SITES = {  # 站点: (区域, 编号, 时区)
    "AU": ("fe", "A39IBJ37TRP1C6", "Australia/Sydney"), "SG": ("fe", "A19VAU5U5O7RUS", "Asia/Singapore"),
    "JP": ("fe", "A1VC38T7YXB528", "Asia/Tokyo"),
    "US": ("na", "ATVPDKIKX0DER", "America/Los_Angeles"), "CA": ("na", "A2EUQ1WTGCTBG2", "America/Los_Angeles"),
    "MX": ("na", "A1AM78C64UM0Y8", "America/Los_Angeles"), "BR": ("na", "A2Q3Y263D00KWC", "America/Sao_Paulo"),
    "UK": ("eu", "A1F83G8C2ARO7P", "Europe/London"), "DE": ("eu", "A1PA6795UKMFR9", "Europe/Berlin"),
    "FR": ("eu", "A13V1IB3VIYZZH", "Europe/Paris"), "IT": ("eu", "APJ6JRA9NG5V4", "Europe/Rome"),
    "ES": ("eu", "A1RKKUPIHCS9HS", "Europe/Madrid"), "NL": ("eu", "A1805IZSGTT6HS", "Europe/Amsterdam"),
    "BE": ("eu", "AMEN7PMS3EDWL", "Europe/Brussels"), "SE": ("eu", "A2NODRKZP88ZB9", "Europe/Stockholm"),
    "PL": ("eu", "A1C3SOZRARQ6R3", "Europe/Warsaw"),
    "IE": ("eu", "A28R8C7NBKEWEA", "Europe/Dublin"), "TR": ("eu", "A33AVAJ2PDY3EV", "Europe/Istanbul"),
    "AE": ("eu", "A2VIGQ35RCS4UG", "Asia/Dubai"), "SA": ("eu", "A17E79C6D8DWNP", "Asia/Riyadh"),
    "EG": ("eu", "ARBP9OOSHTCHU", "Africa/Cairo"), "IN": ("eu", "A21TJRUUN4KGV", "Asia/Kolkata"),
    "ZA": ("eu", "AE08WJ6YKNBMC", "Africa/Johannesburg"),
}
SITE_ZH = {"AU": "澳洲", "SG": "新加坡", "JP": "日本", "US": "美国", "CA": "加拿大", "MX": "墨西哥", "BR": "巴西", "UK": "英国",
           "DE": "德国", "FR": "法国", "IT": "意大利", "ES": "西班牙", "NL": "荷兰", "BE": "比利时", "SE": "瑞典", "PL": "波兰",
           "IE": "爱尔兰", "TR": "土耳其", "AE": "阿联酋", "SA": "沙特", "EG": "埃及", "IN": "印度", "ZA": "南非"}
SITE_OF = {v[1]: k for k, v in SITES.items()}


def plain(s):
    """把网址编码一层层解开，套了几层都解到底。"""
    for _ in range(30):
        t = urllib.parse.unquote(s)
        if t == s:
            break
        s = t
    return s


def looks_like_key(s):
    """像不像钥匙或授权码：有固定开头的，或者一长串大小写和数字混在一起的。"""
    s = plain(str(s))
    if has_key_mark(s):
        return True
    for x in re.findall(r"[A-Za-z0-9]{16,}", s):
        mixed = re.search("[a-z]", x) and re.search("[A-Z]", x)
        if mixed and (re.search("[0-9]", x) or len(re.findall("[a-z][A-Z]|[A-Z][a-z]", x)) >= 6):
            return True
    return False


def has_key_mark(s):
    """有钥匙、授权码、签名网址的固定标记。"""
    return bool(re.search(r"Atz[ar]\||amzn1\.|client_secret|X-Amz-|[?&]Signature=|\bcode=", plain(str(s)), re.I))


def load_config():
    """local/stores.json 是你自己的配置；没有就用示例里的“我的店”，只有一个店的话不用改也能跑。"""
    path = os.environ.get("SELLER_KIT_CONFIG") or (LOCAL / "stores.json")
    path = Path(path) if Path(path).exists() else ROOT / "stores.example.json"
    where = "店铺配置文件"  # 报错只说哪里不对，不重复里面写了什么
    text = path.read_text(encoding="utf-8")
    if looks_like_key(text):
        sys.exit(where + "里像是写了钥匙。钥匙不要写在这里，删掉它，用 python3 save_keys.py 存。")
    try:
        c = json.loads(text)
        stores = [(str(k), [str(x) for x in v.get("sites", [])]) for k, v in c["stores"].items()]
        texts = [str(v.get(f) or "") for v in c["stores"].values() for f in ("name", "browser")] + [str(c.get("user_agent") or "")]
        ok = isinstance(c.get("default_site"), str) and all(len(x) <= 120 and x.isprintable() for x in texts) and texts[-1].isascii()
    except (ValueError, KeyError, AttributeError, TypeError):
        ok = False
    if not ok:
        sys.exit(where + "的格式不对，照 stores.example.json 改。")
    if looks_like_key(json.dumps(c, ensure_ascii=False)):  # 解析完再查一遍，转义写法也躲不过
        sys.exit(where + "里像是写了钥匙。钥匙不要写在这里，删掉它，用 python3 save_keys.py 存。")
    for i, (key, sites) in enumerate(stores, 1):
        if not re.fullmatch(r"[a-z0-9]{1,20}", key):
            sys.exit(where + f"里第 {i} 个店的代号不行，只能用小写英文字母和数字，20 个以内。")
        if any(x not in SITES for x in sites):
            sys.exit(where + f"里第 {i} 个店有不认识的站点代码。可以写：{' '.join(SITES)}")
    if not stores or c.get("default_site") not in SITES:
        sys.exit(where + f"里的 default_site 不认识，或者一个店都没写。站点可以写：{' '.join(SITES)}")
    return c


CONFIG = load_config()
STORES = {k: v.get("name") or k for k, v in CONFIG["stores"].items()}  # {代号: 显示的名字}
USER_AGENT = CONFIG.get("user_agent") or "MySellerTool/1.0 (Language=Python)"
REPORTS_PATH = "/reports/2021-06-30/reports"
DATE_ONLY = re.compile("SALES_AND_TRAFFIC|BRAND_ANALYTICS")

# ── 只读的边界 ──
# 能用 POST 的只有“生成一份报表”和“估算费用”，都不改店铺。别的一律 GET。
POST_OK = [re.compile(r"^/reports/2021-06-30/reports$"),
           re.compile(r"^/products/fees/v0/(items|listings)/[^/]+/feesEstimate$")]
# 申请时承诺过不要买家个人信息：相关接口、报表不调，返回里碰巧有也删掉。
PII_PATH = re.compile(r"/tokens/|buyerInfo|/address\b|/messaging/|/solicitations/|/shipping/|/mfn/", re.I)
PII_REPORT = re.compile(r"SHIPPING|INVOIC|_TAX|VAT|BUYER|CUSTOMER_(NAME|ADDRESS)", re.I)
PII_KEY = re.compile(r"buyer|recipient|(ship|bill|billing|delivery|shipping)([-_ ]?to)?[-_ ]?(address|name|phone|postal|city|state|county)"
                     r"|address-?line|^address([-_. ]|\d|$)|^(mobile|cell|tele)?[-_ ]?phone([-_ ]?number)?$|^mobile$|e-?mail|^cpf$"
                     r"|customer[-_ ]?(first|last|full)?[-_ ]?(name|phone|address)|postal|收件|收货|姓名|电话|手机|地址|邮箱", re.I)
SECRET_KEY = re.compile(r"^(access|refresh|restricted_?data)_?token$|client_?secret", re.I)
FREE_TEXT = re.compile(r"comment|note|message|备注|留言", re.I)  # 买家自己写的话，里面的邮箱和电话盖掉


class Stop(Exception):
    """能用人话说清楚的失败。"""


# ───────── 钥匙 ─────────

def app_names(store):
    return {"client_id": f"{store}-sp-id-api-key", "client_secret": f"{store}-sp-secret-api-key"}


def read_index():
    try:
        d = json.loads(INDEX.read_text(encoding="utf-8"))
        if all(site in SITES and own_token(store, "sp", name) for store, sites in d.items() for site, name in sites.items()):
            return d
    except FileNotFoundError:
        return {}
    except (ValueError, AttributeError, TypeError):
        pass
    raise Stop("授权清单的格式不对，可能被改过。把 local/授权清单.json 移走，重新存一次钥匙。")


def zh(sites):
    return "、".join(f"{SITE_ZH.get(x, x)} {x}" for x in sites) or "无"


def keychain(name, read):
    cmd = ["/usr/bin/security", "find-generic-password", "-a", getpass.getuser(), "-s", name]
    r = subprocess.run(cmd + (["-w"] if read else []), capture_output=True, text=True)
    if r.returncode != 0:
        return None
    return r.stdout.strip() if read else True


def mask(text, secrets=()):
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    text = re.sub(r"(Atz[ar](?:\||%(?:25)*7C)|amzn1\.oa2-cs\.|amzn1\.application-oa2-client\.)[^\s\"',}&]+", r"\1***", text, flags=re.I)
    text = re.sub(r"(?i)([\"'](?:nextToken|pageToken|\w*token|code|state|client_secret)[\"']\s*:\s*[\"'])[^\"']+", r"\1***", text)
    return re.sub(r"(?i)\b(code|state|token|client_secret|refresh_token|access_token|nextToken|X-Amz-[\w-]+)=[^\s\"'&]+", r"\1=***", text)


def error_code(body):
    """亚马逊返回的错误代号，只认“小写加下划线”这种固定写法，别的一律不显示。"""
    e = body.get("error", "") if isinstance(body, dict) else ""
    return e if isinstance(e, str) and re.fullmatch(r"[a-z_]{3,40}", e) else "（未知错误）"


SANDBOX_HINT = ("还没存过：跑 python3 save_keys.py。"
                "已经存过了还报这个：多半是 AI 在沙箱里运行，读不到钥匙串，要申请在沙箱外运行。")


def pick_store(given):
    if given:
        return given
    have = [s for s in STORES if keychain(app_names(s)["client_id"], read=False)]
    if len(have) == 1:
        return have[0]
    raise Stop(f"有好几个店的钥匙，用 --店 说明是哪个：{'、'.join(have)}。" if have
               else "钥匙串里没找到店铺接口的钥匙。" + SANDBOX_HINT)


def own_token(store, kind, name):
    """清单里写的钥匙名，必须是这个店、这套接口的，防止清单被改错以后取到别的钥匙。"""
    if not re.fullmatch(rf"{re.escape(store)}-{kind}-token-[a-z0-9-]+-api-key", str(name)):
        raise Stop("授权清单里的钥匙名不对，可能被改过。重新存一次钥匙。")
    return name


def load_keys(store, site):
    names, mine = app_names(store), read_index().get(store, {})
    if site not in mine:
        raise Stop(f"{STORES[store]} 的{zh([site])}还没存授权。已有：{zh(mine)}。要加的话，跑 python3 save_keys.py。")
    names["refresh_token"] = own_token(store, "sp", mine[site])
    missing = [n for n in names.values() if not keychain(n, read=False)]
    if missing:
        raise Stop(f"{STORES[store]} 还缺：{'、'.join(missing)}。" + SANDBOX_HINT)
    keys = {k: keychain(n, read=True) for k, n in names.items()}
    if not all(keys.values()):
        raise Stop("有钥匙取不出来，可能是系统弹窗没点“允许”。")
    return keys


# ───────── 网络 ─────────

def _context():
    ctx = ssl.create_default_context()
    if not ctx.get_ca_certs() and os.path.exists("/etc/ssl/cert.pem"):
        ctx.load_verify_locations("/etc/ssl/cert.pem")
    return ctx


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不自动跳转：跳转会把通行证一起带到别的网址去。"""

    def redirect_request(self, *a, **k):
        return None


def send(req, secrets=()):
    """返回 (状态码, 响应头, 原始字节)。只走 https，不跟着跳转。"""
    if urllib.parse.urlsplit(req.full_url).scheme != "https":
        raise Stop("只连 https 的地址。")
    opener = urllib.request.build_opener(urllib.request.HTTPSHandler(context=_context()), _NoRedirect)
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as err:
        return err.code, dict(err.headers or {}), err.read()
    except (http.client.InvalidURL, UnicodeError, ValueError):
        raise Stop("请求的路径或参数格式不对，看一下有没有多出来的空格。") from None
    except (urllib.error.URLError, TimeoutError, OSError) as err:
        host = urllib.parse.urlsplit(req.full_url).netloc
        raise Stop(f"连不上 {host}：{mask(str(err), secrets)}。你在沙箱里的话，请申请联网或在沙箱外运行。")


def parse(raw):
    try:
        return json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        return {}


def get_access_token(keys):
    data = urllib.parse.urlencode({"grant_type": "refresh_token", **keys}).encode()
    req = urllib.request.Request(TOKEN_URL, data=data, method="POST",
                                 headers={"Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"})
    code, _, raw = send(req, [keys["client_secret"], keys["refresh_token"]])
    body = parse(raw)
    if code == 200 and body.get("access_token"):
        return body["access_token"]
    err = error_code(body)
    hint = {"invalid_client": "Client ID 或 Client Secret 不对，或者密钥已经换过。",
            "invalid_grant": "授权（refresh token）不对或已失效，要重新点一次授权。",
            "unauthorized_client": "授权不是这个应用的，三把钥匙要来自同一个应用。"}.get(err, "")
    raise Stop(f"换临时通行证失败，HTTP {code} {err}。{hint}")


def tidy(k, v):
    if isinstance(v, str) and FREE_TEXT.search(k):
        v = re.sub(r"[\w.+-]+\s*[@＠]\s*[\w-]+(\s*[.．]\s*[\w-]+)+", "（邮箱已隐藏）", v)
        v = re.sub(r"\+?\d(?:[\s().\-‐-―·/]*\d){7,}", "（号码已隐藏）", v)
    return v


def scrub(o):
    """去掉买家个人信息字段，盖掉留言里的联系方式。"""
    if isinstance(o, dict):
        return {k: tidy(k, scrub(v)) for k, v in o.items() if not PII_KEY.search(k) and not SECRET_KEY.search(k)}
    return [scrub(v) for v in o] if isinstance(o, list) else o


def hide_links(o):
    """带签名的临时下载网址，谁拿到谁就能下载，不显示也不存。"""
    if isinstance(o, dict):
        return {k: hide_links(v) for k, v in o.items()}
    if isinstance(o, list):
        return [hide_links(v) for v in o]
    return "（临时下载网址，已隐藏）" if isinstance(o, str) and any(w in o.lower() for w in ("signature", "x-amz", "%")) and re.search(r"X-Amz-(Signature|Credential|Security-Token)|[?&]Signature=", plain(o), re.I) else o


class Client:
    def __init__(self, store, site):
        self.store, self.site = store, site
        self.region, self.market, self.tz = SITES[site]
        self.base = REGIONS[self.region][1]
        self.calls = 0
        self._token = None

    def token(self):
        if not self._token:
            self._token = get_access_token(load_keys(self.store, self.site))
        return self._token

    def safe(self, msg, params):
        """亚马逊的报错里可能带着用户填的内容，显示之前先盖掉。"""
        typed = [str(v) for k, v in (params or {}).items() if len(str(v)) >= 8 and k not in ("marketplaceIds", "MarketplaceId", "marketplaceId")]
        return mask(hide_links(msg), [self._token, *typed])[:300]

    def call(self, method, path, params=None, body=None):
        guard(method, path, params, body)
        url = self.base + path + ("?" + urllib.parse.urlencode(params) if params else "")
        waits = [2, 5, 15, 30]
        while True:
            req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body else None, headers={
                "x-amz-access-token": self.token(), "Accept": "application/json", "Content-Type": "application/json",
                "x-amz-date": dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
                "User-Agent": USER_AGENT})
            code, _, raw = send(req, [self._token])
            self.calls += 1
            if code in (429, 503) and waits:
                time.sleep(waits.pop(0))
                continue
            out = parse(raw)
            if 200 <= code < 300:
                return scrub(out)
            msg = "；".join(f"{x.get('code')} {x.get('message')} {x.get('details') or ''}".strip()
                           for x in out.get("errors", [])) or raw[:200].decode("utf-8", "replace")
            hint = {403: "没有这项权限，或者授权的区域不对。", 429: "调用太频繁，过几分钟再试。",
                    400: "参数不对，照官方文档核对。", 404: "没有这个东西，或者路径写错。"}.get(code, "")
            raise Stop(f"{brief(path)} 失败，HTTP {code}：{self.safe(msg, params)}。{hint}")


def guard(method, path, params=None, body=None):
    full = plain(path)
    if not path.startswith("/") or "://" in full or ".." in full:
        raise Stop("路径要以 / 开头，只写亚马逊接口的路径，不写网址。")
    if "?" in full or "#" in full:
        raise Stop("参数不要写进路径里，写在后面，比如：查 /路径 名字=值")
    if method != "GET" and not (method == "POST" and any(p.match(path) for p in POST_OK)):
        raise Stop(f"这个工具只读，不允许对 {brief(path)} 用 {method}。")
    if PII_PATH.search(full) or any(re.search("BUYER|RECIPIENT", str(v), re.I) for k, v in (params or {}).items()
                                     if k.lower() == "includeddata"):
        raise Stop("这个接口会带出买家个人信息，申请时承诺过不取，不调。")
    if body and PII_REPORT.search(str(body.get("reportType", ""))):
        raise Stop("这类报表可能带买家个人信息，申请时承诺过不取，不调。")


# ───────── 存结果 ─────────

def stamp():
    return dt.datetime.now().strftime("%Y%m%d_%H%M%S")


def ensure_dir(p):
    """先看在不在再建：有的 AI 沙箱会把“文件夹已存在”当成报错。"""
    if not p.is_dir():
        p.mkdir(parents=True, exist_ok=True)


def new_file(cl, name, ext):
    """同一秒里查了两次，后一份加编号，不覆盖前一份。"""
    base, n = f"{cl.store}_{cl.site}_{name}_{stamp()}", 1
    while True:
        p = DATA / f"{base}{'' if n == 1 else f'-{n}'}.{ext}"
        try:
            p.open("x").close()  # 先占住名字，两个查询同时跑也不会撞上
            return p
        except FileExistsError:
            n += 1


def rel(p):
    """只显示在工具文件夹里的位置，不带出本机用户名。"""
    return p.relative_to(ROOT) if p.is_relative_to(ROOT) else p.name


def brief(path):
    """报错、流水、文件名里只写是哪一套接口，不写完整路径：里面可能有编号，也可能是贴错的东西。"""
    m = re.match(r"/([A-Za-z]{2,20}(?:/[A-Za-z]{2,20})?)/(v\d{1,2}|\d{4}-\d\d-\d\d)(?=/|$)", plain(path))
    return f"{m[1]} {m[2]}" if m else "这个接口"


def save_json(cl, name, obj):
    ensure_dir(DATA)
    p = new_file(cl, name, "json")
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
    return p


def save_csv(cl, name, rows):
    ensure_dir(DATA)
    p = new_file(cl, name, "csv")
    cols = list(dict.fromkeys(k for r in rows for k in r))
    with p.open("w", encoding="utf-8-sig", newline="") as f:  # 带 BOM，Excel 打开不乱码
        w = csv.DictWriter(f, cols)
        w.writeheader()
        w.writerows(rows)
    return p


def show(rows, cols, limit=20):
    for r in rows[:limit]:
        print("  " + " | ".join(str(r.get(c, ""))[:42] for c in cols))
    if len(rows) > limit:
        print(f"  …… 还有 {len(rows) - limit} 行，看文件")


def log_args(a):
    """流水里只留查了什么：参数只记名字不记值，像钥匙的盖掉。"""
    if a.cmd != "查":
        return " ".join(a.args)  # 报表类型或报表编号，格式已经查过
    return mask(" ".join([brief(a.args[0]), *(x.split("=")[0] + "=…" for x in a.args[1:])]))


def log(a, store, ok, note, calls):
    try:
        ensure_dir(LOG.parent)
        who = a.who or ("claude" if os.environ.get("CLAUDECODE") else
                        "codex" if any(k.startswith("CODEX_") for k in os.environ) else
                        "antigravity" if any(k.startswith(("ANTIGRAVITY", "GEMINI_CLI")) for k in os.environ) else "未注明")
        row = {"时间": dt.datetime.now().isoformat(timespec="seconds"), "谁": who, "店": store, "站点": a.site,
               "命令": a.cmd, "参数": log_args(a), "结果": "成功" if ok else "失败", "说明": mask(note)[:200], "调用次数": calls}
        with LOG.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass  # 沙箱里写不了记录，不影响查数据


# ───────── 命令 ─────────

def participating(cl):
    """这串授权管哪些站点：[(站点代码, 店名, 有没有被暂停的商品)]，只算开通了的。"""
    out = []
    for r in cl.call("GET", "/sellers/v1/marketplaceParticipations").get("payload") or []:
        site, p = SITE_OF.get(r.get("marketplace", {}).get("id")), r.get("participation", {})
        if site and p.get("isParticipating"):
            out.append((site, r.get("storeName", "?"), bool(p.get("hasSuspendedListings"))))
    return out


def cmd_health(cl, a):
    mine = read_index().get(cl.store, {})
    if not mine:
        load_keys(cl.store, cl.site)  # 报“还没存授权”
    groups, bad, total = {}, [], 0
    for site, name in mine.items():
        groups.setdefault(name, []).append(site)
    for name, sites in groups.items():
        one = Client(cl.store, sites[0])
        try:
            rows = participating(one)
            total += len(rows)
            for site, shop, suspended in rows:
                print(f"  ✅ {zh([site])}　店名 {shop}{'　有被暂停的商品' if suspended else ''}")
        except Stop as err:
            bad.append(sites)
            print(f"  ❌ {zh(sites)}　{err}")
        cl.calls += one.calls
    print(f"{STORES[cl.store]}：{len(groups)} 串授权，{total} 个站点能用" + (f"，{len(bad)} 串有问题" if bad else ""))
    if bad:
        raise Stop(f"{len(bad)} 串授权不能用")
    return f"{total} 个站点"


def cmd_stock(cl, a):
    rows, params = [], {"details": "true", "granularityType": "Marketplace", "granularityId": cl.market,
                        "marketplaceIds": cl.market}
    while True:
        out = cl.call("GET", "/fba/inventory/v1/summaries", params)
        for s in (out.get("payload") or {}).get("inventorySummaries", []):
            d = s.get("inventoryDetails") or {}
            rows.append({"SKU": s.get("sellerSku"), "ASIN": s.get("asin"), "FNSKU": s.get("fnSku"),
                         "可售": d.get("fulfillableQuantity"),
                         "在途_已建": d.get("inboundWorkingQuantity"), "在途_已发": d.get("inboundShippedQuantity"),
                         "在途_接收中": d.get("inboundReceivingQuantity"),
                         "预留": (d.get("reservedQuantity") or {}).get("totalReservedQuantity"),
                         "不可售": (d.get("unfulfillableQuantity") or {}).get("totalUnfulfillableQuantity"),
                         "合计": s.get("totalQuantity"), "品名": s.get("productName"), "更新时间": s.get("lastUpdatedTime")})
        nxt = (out.get("pagination") or {}).get("nextToken")
        if not nxt:
            break
        params["nextToken"] = nxt
        time.sleep(0.5)
    p = save_csv(cl, "库存", rows)
    print(f"{STORES[cl.store]} {cl.site}：{len(rows)} 个 SKU，可售合计 {sum(r['可售'] or 0 for r in rows)} 件。SKU | ASIN | 可售 | 在途已发 | 品名")
    show(sorted(rows, key=lambda r: -(r["可售"] or 0)), ["SKU", "ASIN", "可售", "在途_已发", "品名"])
    print("完整表：", rel(p))
    return f"{len(rows)} 个 SKU"


def site_days(cl, days):
    """站点当地时间，往前整 days 天，到今天零点为止（不含今天）。"""
    from zoneinfo import ZoneInfo
    end = dt.datetime.now(ZoneInfo(cl.tz)).replace(hour=0, minute=0, second=0, microsecond=0)
    return end - dt.timedelta(days=days), end


def bucket(day, by):
    """按周归到周一，按月归到 1 号。"""
    return day if by == "天" else day - dt.timedelta(days=day.weekday()) if by == "周" else day.replace(day=1)


def cmd_sales(cl, a):
    """永远按天取、自己归周归月：亚马逊按周按月给数时会把头尾凑成整周整月，合计会偏大（实测）。"""
    start, end = site_days(cl, a.days)
    last = (end - dt.timedelta(days=1)).date()
    params = {"marketplaceIds": cl.market, "interval": f"{start.isoformat()}--{end.isoformat()}",
              "granularity": "Total" if a.by == "总" else "Day"}
    if a.by != "总":
        params["granularityTimeZone"] = cl.tz
    if a.asin:
        params["asin"] = a.asin
    if a.sku:
        params["sku"] = a.sku
    groups = {}
    for x in cl.call("GET", "/sales/v1/orderMetrics", params).get("payload") or []:
        day = dt.date.fromisoformat(x["interval"][:10])
        g = groups.setdefault("总" if a.by == "总" else bucket(day, a.by), {"起": day, "止": day, "订单": 0, "件数": 0, "销售额": 0.0, "币种": ""})
        g["止"] = last if a.by == "总" else max(g["止"], day)
        g["订单"] += x.get("orderCount") or 0
        g["件数"] += x.get("unitCount") or 0
        g["销售额"] = round(g["销售额"] + float((x.get("totalSales") or {}).get("amount") or 0), 2)
        g["币种"] = (x.get("totalSales") or {}).get("currencyCode") or g["币种"]
    rows = list(groups.values())
    p = save_csv(cl, "销量", rows)
    print(f"{STORES[cl.store]} {cl.site} {a.asin or ('你指定的那个 SKU' if a.sku else '全店')}，{start:%Y-%m-%d} 到 {last}（站点当地日期，不含今天）")
    print(f"合计 {sum(r['件数'] for r in rows)} 件，销售额 {sum(r['销售额'] for r in rows):.2f}。起 | 止 | 订单 | 件数 | 销售额 | 币种")
    show(rows, ["起", "止", "订单", "件数", "销售额", "币种"], 40)
    print("完整表：", rel(p))
    return f"{len(rows)} 段"


def fetch_report(cl, rtype, days=None, options=None):
    body = {"reportType": rtype, "marketplaceIds": [cl.market]}
    if days:
        start, end = site_days(cl, days)
        if DATE_ONLY.search(rtype):  # 只认日期：带时差会被换算成前一天，多算一天（实测）
            body["dataStartTime"] = f"{start:%Y-%m-%d}T00:00:00Z"
            body["dataEndTime"] = f"{end - dt.timedelta(days=1):%Y-%m-%d}T23:59:59Z"
        else:
            body["dataStartTime"], body["dataEndTime"] = start.isoformat(), end.isoformat()
    if options:
        body["reportOptions"] = options
    rid = cl.call("POST", REPORTS_PATH, body=body)["reportId"]
    print(f"报表已排队（编号 {rid}），等亚马逊生成，一般几十秒到几分钟……", flush=True)
    return wait_report(cl, rid, rtype)


def check_download(url):
    """报表下载地址只认亚马逊的存储。"""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not (u.hostname or "").endswith((".amazonaws.com", ".cloudfront.net", ".amazon.com")):
        raise Stop("报表的下载地址不像亚马逊的，没有下载。")
    return url


def wait_report(cl, rid, rtype=None, limit=420):
    t0 = time.time()
    while True:
        r = cl.call("GET", f"{REPORTS_PATH}/{rid}")
        rtype, st = rtype or r.get("reportType", "报表"), r.get("processingStatus")
        guard("POST", REPORTS_PATH, body={"reportType": rtype})
        if st == "DONE":
            break
        if st == "CANCELLED":
            raise Stop("亚马逊取消了这份报表，通常是这段时间没有数据。")
        if st == "FATAL":
            raise Stop("亚马逊生成失败，通常是日期或选项不对。")
        if time.time() - t0 > limit:
            raise Stop(f"还没生成好。过几分钟跑：sp.py 取报表 {rid}")
        time.sleep(10)
    doc = cl.call("GET", f"/reports/2021-06-30/documents/{r['reportDocumentId']}")
    code, _, raw = send(urllib.request.Request(check_download(doc["url"])))  # 预签名网址，不带通行证
    if code != 200:
        raise Stop(f"下载报表失败，HTTP {code}")
    if doc.get("compressionAlgorithm") == "GZIP":
        raw = gzip.decompress(raw)
    return rtype, raw


def finish_report(cl, rtype, raw):
    short = re.sub(r"^GET_|_DATA$|_REPORT$", "", rtype)
    for enc in ("utf-8-sig", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text.lstrip()[:1] in "{[":
        obj = hide_links(scrub(json.loads(text)))
        p = save_json(cl, short, obj)
        print("这份是 JSON，结构：", ", ".join(f"{k}（{len(v)} 条）" if isinstance(v, list) else k for k, v in obj.items())
              if isinstance(obj, dict) else f"{len(obj)} 条")
        print("完整文件：", rel(p))
        return "JSON"
    rows = [{k: hide_links(tidy(k, v)) for k, v in r.items() if k and not PII_KEY.search(k) and not SECRET_KEY.search(k)}
            for r in csv.DictReader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE)]
    p = save_csv(cl, short, rows)
    print(f"{len(rows)} 行。列：" + "、".join(rows[0] if rows else []))
    if rows:
        show(rows, list(rows[0])[:6], 5)
    print("完整表：", rel(p))
    return f"{len(rows)} 行"


def cmd_report(cl, a):
    opts = dict(x.split("=", 1) for x in a.option or [])
    return finish_report(cl, *fetch_report(cl, a.args[0], a.days if a.days_given else None, opts))


def cmd_report_get(cl, a):
    return finish_report(cl, *wait_report(cl, a.args[0]))


def cmd_queries(cl, a):
    """品牌分析的搜索词表现。只能按整周（周日到周六）要，--周 1 是最近一个完整的周。"""
    if not a.asin:
        raise Stop("要写 --asin B0…，一次一个。")
    today = site_days(cl, 1)[1].date()
    sat = today - dt.timedelta(days=(today.weekday() - 5) % 7 or 7) - dt.timedelta(weeks=a.week - 1)
    sun = sat - dt.timedelta(days=6)
    rt = "GET_BRAND_ANALYTICS_SEARCH_QUERY_PERFORMANCE_REPORT"
    rid = cl.call("POST", REPORTS_PATH, body={"reportType": rt, "marketplaceIds": [cl.market],
                  "dataStartTime": f"{sun}T00:00:00Z", "dataEndTime": f"{sat}T23:59:59Z",
                  "reportOptions": {"reportPeriod": "WEEK", "asin": a.asin}})["reportId"]
    print(f"{sun} 到 {sat}，等亚马逊生成，一般一两分钟……", flush=True)
    try:
        _, raw = wait_report(cl, rid, rt)
    except Stop as err:
        raise Stop(f"{err}这一周的数据可能还没出，或者这个 ASIN 不是本店品牌的。试试 --周 {a.week + 1}。")
    rows = []
    for x in json.loads(raw).get("dataByAsin") or []:
        q, i, c, b = (x.get(k) or {} for k in ("searchQueryData", "impressionData", "clickData", "purchaseData"))
        rows.append({"搜索词": q.get("searchQuery"), "搜索量": q.get("searchQueryVolume"),
                     "总曝光": i.get("totalQueryImpressionCount"), "我的曝光": i.get("asinImpressionCount"), "曝光占比%": i.get("asinImpressionShare"),
                     "总点击": c.get("totalClickCount"), "我的点击": c.get("asinClickCount"), "点击占比%": c.get("asinClickShare"),
                     "总成交": b.get("totalPurchaseCount"), "我的成交": b.get("asinPurchaseCount"), "成交占比%": b.get("asinPurchaseShare")})
    rows.sort(key=lambda r: -(r["我的曝光"] or 0))
    p = save_csv(cl, f"搜索词_{a.asin}", rows)
    print(f"{STORES[cl.store]} {cl.site} {a.asin}：{len(rows)} 个搜索词。搜索词 | 搜索量 | 我的曝光 | 我的点击 | 点击占比% | 我的成交")
    show(rows, ["搜索词", "搜索量", "我的曝光", "我的点击", "点击占比%", "我的成交"])
    print("完整表：", rel(p))
    return f"{len(rows)} 个词"


def cmd_listings(cl, a):
    return finish_report(cl, *fetch_report(cl, "GET_MERCHANT_LISTINGS_ALL_DATA"))


def cmd_get(cl, a):
    params = {k: v.replace("@", cl.market) if v == "@" else v for k, v in (x.split("=", 1) for x in a.args[1:])}
    if re.search(r"/documents(/|$)", plain(a.args[0]), re.I):
        raise Stop("这个接口会给出能直接下载报表的临时网址，不在这里查。要拿报表，用：取报表 <编号>")
    out = hide_links(cl.call("GET", a.args[0], params))
    text = json.dumps(out, ensure_ascii=False, indent=1)
    print(text[:3500] + ("\n……（后面省略，看文件）" if len(text) > 3500 else ""))
    print("完整结果：", rel(save_json(cl, "查_" + re.sub(r"[^A-Za-z0-9]+", "-", brief(a.args[0])).strip("-"), out)))
    return "成功"


COMMANDS = {"体检": cmd_health, "库存": cmd_stock, "销量": cmd_sales, "商品表": cmd_listings, "搜索词": cmd_queries,
            "报表": cmd_report, "取报表": cmd_report_get, "查": cmd_get}


class Parser(argparse.ArgumentParser):
    """命令写错时只说哪个选项不对，不重复用户输入了什么：贴错的可能是钥匙。"""

    def error(self, message):
        m = re.match(r"argument (--[^\s:/]+|命令)", message)
        self.exit(2, f"命令写得不对{'，看一下 ' + m[1] if m else ''}。用 --help 看写法。\n")


def check_args(a):
    """联网和记流水之前，先把每个输入的格式查一遍。不合格就停，只说第几个、哪一项，不重复原文。"""
    def need(ok, what):
        if not ok:
            raise Stop(what + "（没有执行。要是贴错了钥匙，去后台换一把新的。）")
    for i, x in enumerate(a.args, 1):
        paging = re.match(r"(next|page|pagination)Token=", x) and not has_key_mark(x) and "://" not in plain(x)  # 翻页用的令牌本来就是一长串
        need(paging or not looks_like_key(x), f"命令后面第 {i} 个内容像是钥匙或授权码")
    for name, v in (("--asin", a.asin), ("--谁", a.who), *(("--选项", x) for x in a.option or [])):
        need(v is None or not looks_like_key(v), f"{name} 里像是钥匙或授权码")
    need(a.sku is None or not has_key_mark(a.sku), "--sku 里像是钥匙或授权码")  # SKU 本来就可能大小写混着写，只查固定标记；它也不会被显示
    need(a.asin is None or re.fullmatch(r"[A-Z0-9]{10}", a.asin), "--asin 要写 10 位的商品编号，比如 B0 开头那种")
    need(a.sku is None or (len(a.sku) <= 40 and a.sku.isprintable()), "--sku 最多 40 个字符")
    need(a.who is None or re.fullmatch(r"[a-z][a-z0-9_-]{0,19}", a.who), "--谁 只能写小写英文，比如 claude")
    need(all(re.fullmatch(r"[A-Za-z]{1,40}=[A-Za-z0-9_.:,+ -]{1,80}", x) for x in a.option or []), "--选项 要写成 名字=值，比如 dateGranularity=DAY")
    if a.cmd == "报表":
        need(len(a.args) == 1 and re.fullmatch(r"[A-Z][A-Z0-9]*(_[A-Z0-9]+)+", a.args[0]), "报表后面写一个报表类型，比如 GET_SALES_AND_TRAFFIC_REPORT")
    elif a.cmd == "取报表":
        need(len(a.args) == 1 and re.fullmatch(r"[0-9]{1,25}", a.args[0]), "取报表后面写一个报表编号，全是数字")
    elif a.cmd == "查":
        need(a.args and re.fullmatch(r"/[A-Za-z0-9/_.~%:-]+", a.args[0]), "查后面先写接口路径，以 / 开头，中间不能有空格，比如 /catalog/2022-04-01/items/B0XXXXXXXX")
        for i, x in enumerate(a.args[1:], 1):
            need(re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,40}=.+", x) and x.isprintable(), f"路径后面第 {i} 个参数不对，要写成 名字=值")
    else:
        need(not a.args, f"“{a.cmd}”后面不用跟别的内容")


def refuse_keys(argv):
    """命令行里只要有一处像钥匙，整条都不执行。"""
    if any(has_key_mark(x) for x in argv):
        print("没成： 命令里像是有钥匙或授权码，没有执行。它可能已经留在终端的历史记录里，去后台换一把新的。")
        return True
    return False


def main(argv=None):
    argv = sys.argv[1:] if argv is None else list(argv)
    if refuse_keys(argv):
        return 1
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("cmd", choices=list(COMMANDS), metavar="命令", help="、".join(COMMANDS))
    ap.add_argument("args", nargs="*", metavar="参数")
    ap.add_argument("--店", dest="store", choices=list(STORES))
    ap.add_argument("--站点", dest="site", type=str.upper, choices=list(SITES), default=CONFIG["default_site"])
    ap.add_argument("--天", dest="days", type=int)
    ap.add_argument("--按", dest="by", choices=["天", "周", "月", "总"], default="天")
    ap.add_argument("--asin")
    ap.add_argument("--周", dest="week", type=int, default=1, help="搜索词用：1 是最近一个完整的周，2 是再往前一周")
    ap.add_argument("--sku")
    ap.add_argument("--选项", dest="option", action="append", help="报表选项，名字=值，可写多次")
    ap.add_argument("--谁", dest="who", help="记在流水里，谁查的，比如 claude、codex")
    a = ap.parse_intermixed_args(argv)
    a.days_given, a.days = a.days is not None, a.days or 30
    store, cl = a.store or "?", None
    try:
        check_args(a)
    except Stop as err:
        print("没成：", err)
        return 1  # 输入没过检查，流水里也不记
    try:
        store = pick_store(a.store)
        cl = Client(store, a.site)
        note, ok = COMMANDS[a.cmd](cl, a), True
    except Stop as err:
        note, ok = str(err), False
        print("没成：", err)
    except Exception as err:  # 没料到的错误：只说类型和位置，不把请求内容带出来
        tb = err.__traceback__
        while tb.tb_next:
            tb = tb.tb_next
        note, ok = f"程序出错：{type(err).__name__}，{Path(tb.tb_frame.f_code.co_filename).name} 第 {tb.tb_lineno} 行", False
        print("没成：", note)
    log(a, store, ok, note, cl.calls if cl else 0)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())

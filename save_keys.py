#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""小工具：把店铺接口的几串钥匙存进 Mac 钥匙串。

    python3 save_keys.py

做法：复制 → 点“读取剪贴板”，一串接一串，全粘完点“粘完了”。它按开头自己认哪串是哪把。
授权（refresh token）有几个账号就有几串。每读到一串就连亚马逊测一次，认出它管哪几个站点，通了马上存。
已经存过的 Client ID 和 Client Secret 不用再粘；以后加站点，再开一次窗口只粘新的那串。读到就清空剪贴板。
钥匙不显示、不写文件、不进日志。以后在“钥匙串访问”里搜 -sp- 能看到、能删。

AI 可以替你打开这个窗口，但不要让它往里面贴钥匙。
"""
import getpass
import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location("sp", Path(__file__).with_name("sp.py"))
sp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sp)

PATTERNS = {
    "client_id": re.compile(r"amzn1\.application-oa2-client\.[A-Za-z0-9]+"),
    "client_secret": re.compile(r"amzn1\.oa2-cs\.[A-Za-z0-9._-]+"),
    "refresh_token": re.compile(r"Atzr\|[A-Za-z0-9_\-+/=]+"),
}
ZH = {"client_id": "客户端标识符 Client ID（amzn1.application-oa2-client. 开头）",
      "client_secret": "客户端密钥 Client Secret（amzn1.oa2-cs. 开头）",
      "refresh_token": "授权 refresh token（Atzr| 开头）"}


class Cancelled(Exception):
    pass


def jxa(body):
    """弹系统窗口。只有提示文字会传进去，钥匙不会。"""
    code = ("const app=Application.currentApplication();app.includeStandardAdditions=true;app.activate();" + body)
    r = subprocess.run(["osascript", "-l", "JavaScript", "-e", code], capture_output=True, text=True)
    if r.returncode != 0:
        if "-128" in r.stderr:
            raise Cancelled
        raise RuntimeError(r.stderr.strip()[:200])
    return r.stdout.strip()


def dialog(text, buttons, default):
    return jxa(f"app.displayDialog({json.dumps(text)},{{withTitle:'存亚马逊店铺接口的钥匙',buttons:{json.dumps(buttons)},"
               f"defaultButton:{json.dumps(default)}}}).buttonReturned")


def choose_store():
    names = list(sp.STORES.values())
    if len(names) == 1:
        return next(iter(sp.STORES))
    out = jxa(f"const r=app.chooseFromList({json.dumps(names)},{{withTitle:'存亚马逊店铺接口的钥匙',"
              f"withPrompt:'这几串钥匙是哪个店的？',okButtonName:'下一步',cancelButtonName:'取消'}});r===false?'':r[0]")
    if not out:
        raise Cancelled
    return next(k for k, v in sp.STORES.items() if v == out)


def clipboard():
    r = subprocess.run(["pbpaste"], capture_output=True, text=True)
    if r.returncode != 0:
        raise RuntimeError("读不了剪贴板")
    return r.stdout


def clear_clipboard():
    if subprocess.run(["pbcopy"], input="", text=True).returncode != 0:
        raise RuntimeError("写不了剪贴板")


BEFORE = {"text": None}  # 打开小工具之前剪贴板里的内容，只在内存里比一下


def remember_clipboard():
    try:
        BEFORE["text"] = clipboard().strip()
    except (RuntimeError, OSError):
        BEFORE["text"] = None


def wipe_leftover():
    """关掉之前看一眼：剪贴板里还留着钥匙或授权码，就清掉。"""
    try:
        text = clipboard().strip()
        # 授权码没有固定开头，所以没有空格的一长串都当成钥匙清掉；普通网址不动
        # 打开小工具之前就在剪贴板里的普通文字，不是在这里复制的，也不动
        if not sp.has_key_mark(text) and text == BEFORE["text"]:
            return
        if not sp.looks_like_key(text) and (text.startswith("http") or not re.fullmatch(r"[\x21-\x7e]{16,}", text)):
            return
    except (RuntimeError, OSError):
        pass  # 读不到，就当里面有
    note = clear_note()
    if note == NOT_CLEARED:
        print(note)
        try:
            dialog(note, ["知道了"], "知道了")
        except (Cancelled, RuntimeError):
            pass


NOT_CLEARED = "⚠️ 剪贴板没清掉，里面可能还有钥匙。随便复制几个别的字盖掉它，盖掉之前不要到处粘贴。"


def clear_note():
    """清空剪贴板，读回来确认真的清了。读不回来也算没清。"""
    try:
        clear_clipboard()
        return NOT_CLEARED if clipboard().strip() else "（剪贴板已清空）"
    except (RuntimeError, OSError):
        return NOT_CLEARED


def recognise(text, got):
    """把文字里认得出的钥匙收进 got，返回这次认出几把。"""
    n = 0
    for kind in ("client_id", "client_secret"):
        found = list(dict.fromkeys(PATTERNS[kind].findall(text)))
        if len(found) > 1:
            raise ValueError(f"剪贴板里有 {len(found)} 个不同的 {ZH[kind]}，分不清用哪个。只复制要用的那个应用的。")
        if found:
            got[kind], n = found[0], n + 1
    for t in PATTERNS["refresh_token"].findall(text):
        if t not in got["refresh_token"]:
            got["refresh_token"].append(t)
            n += 1
    return n


def quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def store_key(name, value, note):
    """走 security 的标准输入，钥匙不出现在进程列表里。存完读回来逐字比对。"""
    line = " ".join(["add-generic-password", "-U", "-a", quote(getpass.getuser()), "-s", quote(name),
                     "-D", quote("API Key"), "-j", quote(note), "-w", quote(value)]) + "\n"
    if len(line.encode()) > 4000:
        raise RuntimeError("这一串太长，钥匙串命令放不下")
    subprocess.run(["/usr/bin/security", "-i"], input=line, capture_output=True, text=True)
    if sp.keychain(name, read=True) != value:
        raise RuntimeError(f"{name} 存完读回来不一样")


# 配置里写的站点，只用来提示还差哪些，不影响存。
EXPECT = {k: v.get("sites", []) for k, v in sp.CONFIG["stores"].items()}


def find_sites(keys):
    """这串授权管哪些站点。一串只属于一个大区，挨个试，通了就停。返回 (大区, [站点])。"""
    token, errs = sp.get_access_token(keys), []
    for region, site in (("fe", "AU"), ("na", "US"), ("eu", "UK")):
        cl = sp.Client(next(iter(sp.STORES)), site)
        cl._token = token
        try:
            sites = [x[0] for x in sp.participating(cl)]
        except sp.Stop as err:
            errs.append(f"{sp.REGIONS[region][0]}：{err}")
            continue
        if sites:
            return region, sites
        errs.append(f"{sp.REGIONS[region][0]}：连上了，但没有开通的站点")
    raise sp.Stop("这串授权三个大区都没认出站点。\n" + "\n".join(errs))


def token_name(store, region, sites, mine):
    """只管一个站点的用站点名，管好几个的用大区名。名字被别的站点占了就加编号，不覆盖。"""
    base, n = (sites[0].lower() if len(sites) == 1 else region), 1
    while True:
        name = f"{store}-sp-token-{base}{'' if n == 1 else f'-{n}'}-api-key"
        users = {x for x, v in mine.items() if v == name}
        if not users or users & set(sites):
            return name
        n += 1


def save_token(store, app, token):
    """测通、存钥匙、更新授权清单。返回 [站点]。"""
    region, sites = find_sites({**app, "refresh_token": token})
    index = sp.read_index()
    mine = index.setdefault(store, {})
    name = token_name(store, region, sites, mine)
    store_key(name, token, f"{sp.STORES[store]} 店铺接口，{sp.zh(sites)}"[:120])
    for x in [x for x, v in mine.items() if v == name]:
        del mine[x]
    mine.update({x: name for x in sites})
    sp.ensure_dir(sp.INDEX.parent)
    sp.INDEX.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return sites


def status(store, app):
    mine = sp.read_index().get(store, {})
    left = [x for x in EXPECT[store] if x not in mine]
    return "\n".join([*(f"{'✅' if app.get(k) else '⬜️'} {ZH[k]}" for k in ("client_id", "client_secret")),
                      f"\n已经能用的站点：{sp.zh(mine)}", f"还没有授权的：{sp.zh(left)}"])


def main():
    if sys.argv[1:]:
        print("这个小工具不用跟参数，直接跑 python3 save_keys.py。钥匙不要写在命令里。")
        return 1
    remember_clipboard()
    try:
        store = choose_store()
        names = sp.app_names(store)
        app = {k: sp.keychain(n, read=True) for k, n in names.items()}
        waiting, done, tip = [], set(), ""
        while True:
            pick = dialog((tip + "\n\n" if tip else "") + "复制一串，点“读取剪贴板”。全部粘完点“粘完了”。\n"
                          "每个站点的授权（Atzr| 开头）不一样，一串一串来。\n\n" + status(store, app),
                          ["粘完了", "读取剪贴板"], "读取剪贴板")
            if pick == "粘完了":
                break
            got = {"client_id": None, "client_secret": None, "refresh_token": []}
            try:
                if not recognise(clipboard(), got):
                    tip = "⚠️ 剪贴板里没认出钥匙。看一下开头对不对，再复制一次。"
                    continue
            except ValueError as err:
                tip = f"⚠️ {err}"
                continue
            note = clear_note()
            tips = []
            for k, n in names.items():
                if got[k] and got[k] != app[k]:
                    store_key(n, got[k], f"{sp.STORES[store]} 店铺接口")
                    app[k] = got[k]
                    tips.append(f"✅ 存好了：{ZH[k]}")
                elif got[k]:
                    tips.append(f"这一把以前存过：{ZH[k]}")
            waiting += [t for t in got["refresh_token"] if t not in waiting]
            if waiting and not all(app.values()):
                tips.append("授权先记下了，还要 Client ID 和 Client Secret 才能测。")
            elif waiting:
                for t in waiting:
                    if t in done:
                        tips.append("这一串刚才存过了。")
                        continue
                    try:
                        tips.append(f"✅ 存好了，这一串管：{sp.zh(save_token(store, app, t))}")
                        done.add(t)
                    except (sp.Stop, RuntimeError) as err:
                        tips.append("❌ 这一串没存：" + sp.mask(str(err)))
                waiting = []
            tip = "\n".join(tips) + "\n" + note
    except Cancelled:
        print("小工具关了。已经提示“存好了”的都在，没提示的没存。")
        return 1
    except (sp.Stop, RuntimeError) as err:
        print("出错停了：", sp.mask(str(err)))
        return 1
    finally:
        wipe_leftover()
    print(f"{sp.STORES[store]} 现在能用的站点：{sp.zh(sp.read_index().get(store, {}))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

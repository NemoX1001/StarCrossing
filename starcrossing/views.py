"""Offline presentation of a single already-aggregated snapshot."""
from datetime import datetime, timedelta
from decimal import Decimal
from html import escape
import json
from zoneinfo import ZoneInfo

from .reporting import ASSETS, ZONE, UNKNOWN

WARN = {"CLI_UNAVAILABLE":"未找到可执行程序","NOT_CONFIRMED":"目标尚未确认",
        "PAID_CONSENT_REQUIRED":"可能额外付费，须逐次授权","SAME_GROUP":"同组，不能假设可节省额度",
        "POOL_RELATION_UNKNOWN":"尚无独立资源池证据","READ_NOT_CONFIRMED":"只读能力未确认",
        "ARGV_CONSENT_REQUIRED":"任务将进入进程参数，须单独授权",
        "NO_CONSERVE_ROUTE":"未配置轻任务分工方案","SIMULATION_ONLY":"以下仅为模拟，不代表实际账户"}
STATE = {"NOT_CONFIGURED":"未配置观察源","NOT_QUERIED":"未授权查询，本次离线",
         "UNAVAILABLE":"观察不可用","UNSUPPORTED":"未配置观察源","PARTIAL":"部分字段可用",
         "SUCCESS":"已取得快照","NOT_CONNECTED":"未接入","NO_EVENTS":"区间内无可用尝试",
         "NO_USAGE":"未报告用量","UNASSIGNED_USAGE":"用量尚未归属","REPORTED":"已报告"}


CHECK = {
    "NO_WINDOWS": "没有可用窗口",
    "UNKNOWN_DURATION": "窗口时长未知",
    "NO_WEEK": "未识别到周窗口",
    "MULTIPLE_WEEKS": "存在多个周窗口",
    "INCOMPLETE_POOLS": "资源池信息不完整",
    "RESET_INVALID": "周窗口重置时间无效",
    "RESET_UNCOMPARABLE": "观察时刻无法比较",
    "RESET_EXPIRED": "周窗口在观察时已到期",
    "NO_RESERVE": "未设置保留线",
}


def esc(x):
    return escape(str(x),quote=True)


def num(n):
    return "—" if n is None else f"{n:,}"


def pct(n):
    return "—" if n is None else f"{n:.1f}%"


def pts(n):
    return "—" if n is None else f"{Decimal(n):,.2f}"


def when(s):
    if s is None:
        return "未知"
    try:
        instant = datetime.fromisoformat(s)
        if instant.utcoffset() is not None:
            return instant.astimezone(ZoneInfo(ZONE)).strftime("%Y-%m-%d %H:%M")
    except (TypeError, ValueError, OverflowError):
        pass
    return "无法显示"


def window_detail(w, advice):
    state = w["reset_state"]
    reset = "无效" if state == "INVALID" else when(w["reset"])
    if state == "EXPIRED":
        return reset, "已到期，仅供复核"
    if state in ("INVALID", "UNCOMPARABLE") or not w["minutes"] or w["remaining_pct"] is None:
        return reset, "信息不足，仅供复核"
    if w["minutes"] == 10080 and advice["weekly"] is None:
        return reset, "周余量待核对，仅供复核"
    return reset, ""


def label(k):
    return "未归属" if k == UNKNOWN else "项目 "+str(k)


TOKEN_LABELS = (("input", "输入"), ("cached_input", "缓存输入"), ("output", "输出"), ("total", "总量"))
WEIGHT_REASONS = {
    "NO_USAGE": "无用量",
    "INVALID_COUNTER": "计数无效",
    "INCONSISTENT_USAGE": "计数矛盾",
    "UNVERIFIED_MODEL_ID": "实际模型未确认",
    "UNKNOWN_CACHE_BASIS": "缓存口径未知",
    "UNKNOWN_SPEED": "速度未知",
    "MISSING_COMPONENT": "计权分项缺失",
    "UNKNOWN_RATE_BASIS": "费率口径未知",
    "UNKNOWN_RATE": "缺少费率",
    "INVALID_RATE": "费率无效",
}


def usage_lines(name, row, unit):
    attempts = row["attempts"]
    values, coverage = [], []
    for key, title in TOKEN_LABELS:
        value = row["tokens"][key]
        count = row["coverage"][key]
        if value is None:
            values.append(title + "未上报")
        else:
            subtotal = "小计" if count < attempts else ""
            values.append(f"{title}{subtotal} {num(value)}")
        coverage.append(f"{title} {count}/{attempts}")

    eligible = row["eligible"]
    weight = f"  计权条件  满足 {eligible}/{attempts}"
    if eligible:
        share = row.get("share_pct", {}).get("points")
        weight += f"  积分 {pts(row['points'])}"
        if share is not None:
            weight += f"  占比 {pct(share)}"
    if row["reasons"]:
        reasons = [f"{WEIGHT_REASONS[code]} {count} 次" for code, count in row["reasons"].items()]
        weight += "  " + "、".join(reasons)
    return [
        f"{name}  {attempts} 次{unit}  " + "  ".join(values),
        "  用量覆盖  " + "  ".join(coverage),
        weight,
    ]


def text(obj):
    a = obj["account"]
    out = ["StarCrossing  ·  " + ("模拟演示" if obj.get("demo") else "本地观察"),
           "Codex  "+STATE.get(a["status"],a["status"])]
    advice = obj["advice"]
    if advice["action"] == "CHECK_SCOPE":
        out.append("请核对窗口和保留线。" + CHECK[advice["reason"]] + "。")
    for w in a.get("windows",[]):
        reset, note = window_detail(w, advice)
        value = "上报值" if note else "剩余"
        out.append(f"组 {w['pool']}  窗口 {num(w['minutes'])} 分钟  {value} {pct(w['remaining_pct'])}  重置 {reset}  {note}".rstrip())
    if "daily" in a:
        out.append(f"账户日桶  {len(a['daily']['days'])} 天  {num(a['daily']['tokens'])} Token")
    if "targets" in obj:
        for k,m in obj["targets"].items():
            found = "仅预演" if m["found"] is None else "可发现" if m["found"] else "未找到"
            fee = "声明付费，需另行授权" if m["paid"] else "未声明额外付费"
            out.append(f"{k:<12} {m['adapter']}  {m['verification']}  {found}  {fee}")
        out.append("路由  "+"  ".join(f"{r}→{k}" for r,k in obj["routes"].items()))
        out.append("conserve  "+("  ".join(f"{r}→{k}" for r,k in obj["conserve"].items()) or "未配置"))
        for k,v in obj["observers"].items():
            if "found" in v:
                note = "可发现" if v["found"] else "未找到"
                if v.get("configured") is False:
                    note = "未配置可信绝对路径"
            else:
                note = "凭据未检查"
            out.append(f"{k}  {note}")
        out.append("手动观察须显式授权 usage --provider <来源> --allow-network。Codex 对应 openai。")
        out.append(obj["next_step"])
    else:
        p = obj["period"]
        out.append(f"[{p['start']}, {p['end_exclusive']})  {p['timezone']}  生成 {obj['generated']}")
        d = obj["dispatch"]
        out.append(f"任务执行  记录 {d['records']}  未启动 {d['not_started']}  "
                   f"协议成功 {d['success']}  成功率 {pct(d['success_pct'])}  任务验收另行判断")
        for field, title, unit in (("controller", "主控", "请求"), ("dispatch", "派发", "派发")):
            view = obj[field]
            if view["state"] in ("NOT_CONNECTED", "NO_EVENTS"):
                out.append(title + "  " + STATE[view["state"]])
                continue
            heading = title + "  Token 用量"
            if view["state"] == "UNASSIGNED_USAGE":
                heading += "  用量尚未归属"
            out.append(heading)
            out.extend(usage_lines("合计", view["all"], unit))
            for code, row in view["projects"].items():
                out.extend(usage_lines(label(code), row, unit))
        out.append(f"映射版本 {num(d['mapping']['version'])}  排除 {d['excluded']}")
        if obj["demo"]:
            out.append("项目 B 切换试算  "+pts(obj["alternate"]["all"]["points"])+"  B "+pct(obj["alternate"]["projects"]["B"]["share_pct"]["points"]))
        out.append("账户额度不按项目拆分。手动调整前先 --dry-run。")
    if a.get("error_type"):
        out.append(a["error_type"])
    if obj.get("advice",{}).get("below_reserve"):
        out.append("周余量低于保留线。手动复核轻任务分工，先确认权限和额度池。")
    for stage,reason in a.get("errors",{}).items():
        out.append(f"{stage}  {reason}")
    for code in obj["warnings"]:
        message = WARN[code]
        if "targets" not in obj and code != "SIMULATION_ONLY":
            message = "备选路由 conserve / light  " + ("未配置" if code == "NO_CONSERVE_ROUTE" else message)
        out.append(message)
    return "\n".join(out)


def table(head, rows):
    def cells(tag, row):
        return "".join(f"<{tag}>{esc(v)}</{tag}>" for v in row)
    body = "".join("<tr>"+cells("td",r)+"</tr>" for r in rows)
    return '<div class="tablewrap"><table><thead><tr>'+cells("th",head)+'</tr></thead><tbody>'+body+'</tbody></table></div>'


def trend(a):
    daily = a.get("daily",{})
    days = daily.get("days",[])
    if not days:
        return '<div class="empty">暂无有效日数据</div>'
    out = f'<div class="flex"><strong class="big">{num(daily["tokens"])}</strong><span class="muted">Token　·　{len(days)} 个有效日</span></div>'
    dates = [datetime.fromisoformat(d["date"]) for d in days]
    if daily.get("timezone")==ZONE and len(days)==7 and (dates[-1]-dates[0]).days==6:
        top = max(1,max(d["tokens"] for d in days))
        coords = [(35+i*73,134-round(99*d["tokens"]/top)) for i,d in enumerate(days)]
        path = " ".join(f"{x},{y}" for x,y in coords)
        out += f'''<div class="chart"><svg viewBox="0 0 508 172" role="img" aria-label="账户每日 Token，单位千">
        <defs><linearGradient id="tint" x2="0" y2="1"><stop stop-color="#299a95" stop-opacity=".26"/>
        <stop offset="1" stop-color="#299a95" stop-opacity="0"/></linearGradient></defs>
        <path d="M15 134H493 M15 84H493 M15 34H493" fill="none" stroke="#deeae9" stroke-dasharray="4 5"/>
        <polygon points="35,134 {path} 473,134" fill="url(#tint)"/>
        <polyline points="{path}" fill="none" stroke="#0d7474" stroke-width="3" stroke-linejoin="round"/>'''
        for (x,y),d in zip(coords,days):
            out += f'''<circle cx="{x}" cy="{y}" r="4" fill="#fff" stroke="#0d7474" stroke-width="2"/>
            <text x="{x}" y="{y-12}" text-anchor="middle" fill="#183347" font-size="14">{d["tokens"]/1000:g}</text>
            <text x="{x}" y="160" text-anchor="middle" fill="#617681" font-size="13">{esc(d["date"][5:])}</text>'''
        out += "</svg></div>"
    else:
        out += '<p class="hint">有效日不足连续一周或来源时区未确认，未绘制周趋势。</p>'
    out += '<details><summary>每日上报值</summary>'+table(["来源日期","Token"],[(d["date"],num(d["tokens"])) for d in days])+'</details>'
    return out+f'<p class="hint">排除 {daily["rejected"]} 条。账户来源独立，不与本地记录相减。</p>'


def hero(obj):
    a,ad = obj["account"],obj["advice"]
    w,low = ad["weekly"],ad["below_reserve"]
    left = w["remaining_pct"] if w else None
    threshold = a.get("reserve_weekly_pct")
    signal = "低于保留线" if low else "未低于保留线" if low is False else "未设置保留线" if left is not None else "没有唯一可读的周窗口"
    if obj["demo"] and low:
        title = "把主控额度留给架构审查"
        desc = f'模拟账户低于保留线。可先试算将 {len(obj["shift"]["scenarios"])-1} 次轻任务中的一部分，交给独立资源池的 {esc(obj["shift"]["target"])}。'
    elif left is None:
        title = "请先核对窗口"
        desc = CHECK[ad["reason"]] + "。明细仅供复核，暂不判断周余量。"
    elif low:
        title,desc = "优先复核轻任务分工","保留重要任务的空间。切换前请核实计费、目标权限和资源池归属。"
    else:
        title,desc = "按任务需要手动选择","本次只展示可见窗口。余量不能证明目标可执行，也不能代替授权。"
    bar = ""
    if left is not None:
        tick = f'<b style="left:{threshold}%"></b>' if threshold is not None else ""
        bar = f'<div class="meterbar"><i style="width:{left}%;background:{"#ff896d" if low else "#5fc8b8"}"></i>{tick}</div>'
    big = f"{left}<span>%</span>" if left is not None else "—"
    reset = when(w["reset"]) if w else "待核对"
    return f'''<section id="account"><div class="hero"><div class="sky" aria-hidden="true">{asset("peaks.svg")}</div>
    <div class="meter"><h3>Codex　/　账户周额度剩余</h3><div class="number">{big}</div>{bar}
    <p class="{"" if low else "fine"}">{signal}</p><small>重置时间　{reset}</small></div>
    <div class="advice"><div class="eyebrow">本周建议　·　手动决定</div><h2>{title}</h2><p>{desc}</p>
    <a href="#shift">查看分工方案　→</a></div></div>'''


def accounts(obj):
    a = obj["account"]
    out = hero(obj)+f'''<div class="grid"><article class="box"><div class="panelhead"><h2>账户资源快照</h2>
    <small>{when(a.get("observed"))}</small></div>'''
    rows = []
    for w in a.get("windows",[]):
        duration = {10080:"周窗口",300:"5 小时"}.get(w["minutes"],num(w["minutes"])+" 分钟")
        reset, note = window_detail(w, obj["advice"])
        limit = a["reserve_weekly_pct"] if w["minutes"] == 10080 and not note else None
        rows.append((f'Codex · 组 {w["pool"]}',duration,w["remaining_pct"],limit,reset,note))
    for pool in a.get("pools",[]):
        rows.append((pool["name"],"周窗口",pool["remaining_pct"],pool["threshold"],"未知",""))
    if not rows:
        out += f'<div class="empty">Codex · {esc(STATE.get(a["status"],"未知"))}</div>'
    for name,kind,value,limit,reset,note in rows:
        tone = "" if note else "red" if limit is not None and value is not None and value<limit else "teal"
        detail = note or "保留线 " + pct(limit)
        out += f'''<div class="poolrow"><div class="source"><strong>{esc(name)}</strong>
        <strong class="{tone}">{esc(kind)}　{pct(value)}</strong></div><p>{detail}　 /　重置 {reset}</p></div>'''
    out += f'<p class="hint">观察状态　{esc(STATE.get(a["status"],"未知"))}。不同窗口不相加，重置时间与报告周期独立。</p>'
    if a.get("errors"):
        out += '<p class="hint">'+esc(" · ".join(a["errors"].values()))+'</p>'
    return out+'''</article><article class="box"><div class="panelhead"><h2>Codex 账户活动</h2>
    <small>来源日桶</small></div>'''+trend(a)+'</article></div></section>'


def tabs(group, panels):
    keys = list(panels)
    nav,body = "",""
    for i,k in enumerate(keys):
        key = f"{group}-{i}"
        nav += f'<button type="button" data-tab="{key}" aria-controls="{key}" aria-pressed="{str(i==0).lower()}">{esc(k)}</button>'
        body += f'<div data-panel="{group}" id="{key}" {"" if i==0 else "hidden"}>{panels[k]}</div>'
    return f'<div class="tabs js" data-group="{group}">{nav}</div>'+body


def raw_table(part):
    rows = []
    for code,v in part["projects"].items():
        t,c = v["tokens"],v["coverage"]
        rows.append([label(code), v["attempts"],f'{c["total"]}/{v["attempts"]}',
                     *[num(t[k]) for k in ("input","uncached_input","cached_input","output","total")],
                     pct(v["share_pct"]["total"])])
    return table(["项目","尝试","总量覆盖","输入","未缓存","缓存","输出","已报总量","占比"],rows)


def compare(part,key,title):
    rows = sorted(part["projects"].items(),key=lambda x:x[1]["share_pct"][key] or 0,reverse=True)
    chart = f'<div class="wgrid"><div><div class="key"><span>总 Token 占比</span><span>{title}占比</span><small>变化 / 百分点</small></div>'
    for code,row in rows:
        x,y = row["share_pct"]["total"],row["share_pct"][key]
        delta = f"{y-x:+.1f}" if x is not None and y is not None else "—"
        chart += f'''<div class="line"><b>{esc(label(code))}</b><div class="rails"><div><i style="width:{x or 0}%"></i></div>
        <div><i style="width:{y or 0}%"></i></div></div><div class="vals">{pct(x)}<br><b>{pct(y)}</b></div>
        <div class="delta">{delta}</div></div>'''
    top = rows[0]
    a = part["all"]
    total = pts(a["points"]) if key=="points" else num(a["tokens"][key])
    counts = a["eligible"] if key=="points" else a["coverage"][key]
    return chart+f'''</div><div class="callout"><div class="split"><h3>{esc(label(top[0]))} · {title}最高</h3>
    <b>{pct(top[1]["share_pct"][key])}</b></div><p>该项目占已报告总 Token 的 {pct(top[1]["share_pct"]["total"])}。
    只比较具备对应字段的请求，未归属也在分母内。</p><div class="wtotal">{title}合计　<strong>{total}</strong></div>
    <p class="hint">有效覆盖 {counts}/{a["attempts"]} 次请求</p></div></div>'''


def projects(obj):
    c = obj["controller"]
    out = '<section id="projects"><div class="part"><h2>项目资源消耗</h2><small>主控请求　/　独立统计</small></div><article class="box">'
    if not c["all"]:
        return out+'<h3>主控请求 · 未接入</h3><p class="hint">没有可确认来源的逐请求数据。派发项目见下表，账户余量不按比例分摊。</p></article></section>'
    alt = obj["alternate"]
    panels = {"加权占比":"","总 Token":raw_table(c)}
    for k,name in (("uncached_input","未缓存输入"),("cached_input","缓存输入"),("output","输出")):
        panels[name] = compare(c,k,name)
    variants = {}
    for caption,part in (("标准费率",c),("仅 B 换 demo-alternate",alt)):
        result = compare(part,"points","参考积分")
        result += table(["项目","可计权 / 尝试","未缓存输入","缓存输入","输出","参考积分","加权占比"],
                        [[label(code),f'{r["eligible"]}/{r["attempts"]}',*[num(r["tokens"][k]) for k in ("uncached_input","cached_input","output")],
                          pts(r["points"]),pct(r["share_pct"]["points"])] for code,r in part["projects"].items()])
        variants[caption] = result
    panels["加权占比"] = tabs("rate",variants)
    out += '<h3>项目用量对比</h3>'+tabs("metric",panels)
    a = c["all"]
    out += f'''<p class="note">主控尝试 {a["attempts"]} 次，{a["eligible"]} 次可计权。已报 {num(a["tokens"]["total"])} Token。
    参考积分无法换算为订阅扣减或实际金额。</p><details class="inner"><summary>核对分项与试算口径</summary>'''
    out += raw_table(c)
    out += table(["模拟费率 / 每百万","未缓存输入","缓存输入","输出"],[[k,*v] for k,v in obj["rates"]["models"].items()])
    return out+f'''<p class="hint">版本 {esc(obj["rates"]["version"])} · 标准速度。逐请求将三项分别乘对应费率，再除以一百万。
    仅 B 改用备选模型时，参考积分合计 {pts(alt["all"]["points"])}，B 占 {pct(alt["projects"]["B"]["share_pct"]["points"])}。</p></details></article></section>'''


def local(obj):
    d = obj["dispatch"]
    a = d["all"]
    n = a["attempts"]
    duration = d["duration_seconds"] or {}
    cards = [
        ("本地调用尝试",num(n),f'{d["records"]} 条记录 · {d["not_started"]} 条未启动'),
        ("协议成功率",pct(d["success_pct"]),f'{d["success"]} 次成功 · {n-d["success"]} 次未成功'),
        ("平均耗时",num(duration.get("mean"))+" 秒",f'中位 {num(duration.get("median"))} · P90 {num(duration.get("p90"))}'),
        ("已报 Token",num(a["tokens"]["total"]),f'总量覆盖 {a["coverage"]["total"]}/{n}')]
    out = '<section id="local"><div class="part"><h2>本地派发复盘</h2><small>按启动记录统计</small></div><div class="box strip">'
    for k,v,desc in cards:
        out += f'<div class="stat"><span>{esc(k)}</span><strong>{esc(v)}</strong><small>{esc(desc)}</small></div>'
    out += '</div><div class="grid"><article class="box"><div class="panelhead"><h3>每日派发</h3><small>单位 / 次</small></div>'
    peak = max(d["days"].values(),default=0)
    if not n:
        out += '<div class="empty">所选区间内没有启动记录</div>'
    for day,count in d["days"].items():
        out += f'<div class="day"><span>{esc(day[5:])}</span><div><i style="width:{100*count/peak:.4f}%"></i></div><b>{count}</b></div>'
    out += '</article><article class="box"><div class="panelhead"><h3>分工分布</h3><small>按请求目标</small></div>'
    if n:
        for r in d["models"]:
            out += f'''<div class="barlabel"><b>{esc(r["target"])}</b><span>{r["success"]}/{r["attempts"]} 成功　{pct(r["share_pct"])}</span></div>
            <div class="track"><i style="width:{r["share_pct"]}%"></i></div>'''
    else:
        out += '<div class="empty">暂无可比较的目标</div>'
    out += '</article></div><article class="box full"><h3>派发项目归属</h3>'
    if n:
        out += raw_table(d)
    mapping = d["mapping"]
    out += f'''<p class="hint">映射版本 {num(mapping["version"])} · 未解析目录 {mapping["unresolved"]} · 冲突 {mapping["conflicts"]} ·
    未归属 {d["projects"].get(UNKNOWN,{}).get("attempts",0)} 次 · 排除 {sum(d["excluded"].values())} 条。</p>
    <p class="note">可计权 {a["eligible"]}/{n}。派发历史缺少独立确认的实际模型、速度和缓存口径，保留原始计数。</p>
    <details class="inner"><summary>查看覆盖与失败分类</summary>'''
    out += table(["字段","有效记录","小计"],[[k,v,num(a["tokens"][k])] for k,v in a["coverage"].items()])
    if d["errors"]:
        out += table(["错误分类","记录数"],list(d["errors"].items()))
    return out+'</details></article></section>'


def shift(obj):
    out = '<section id="shift"><div class="part"><h2>下周怎样分工？</h2><small>手动选择　·　不会执行任务</small></div>'
    if obj["account"].get("windows") and obj["advice"]["weekly"] is None:
        return out + '<article class="box">先核对窗口和资源池，暂不建议调整分工。</article></section>'
    if obj["demo"]:
        s = obj["shift"]
        maximum = len(s["scenarios"])-1
        index = maximum//2
        out += f'''<article class="box sig"><div><h3>把部分轻任务交给独立组</h3>
        <p class="hint">{esc(s["source"])} → {esc(s["target"])}　·　固定任务数，仅模拟分工。</p>
        <label class="js">拟转移轻任务次数 <input id="range" type="range" min="0" max="{maximum}" value="{index}"></label>
        <p class="note">模拟资源池和权限仅对本例有效。换模型前仍须核对计费和任务质量。</p></div><div class="aside" aria-live="polite">'''
        for r in s["scenarios"]:
            out += f'<div data-move="{r["move"]}" {"" if r["move"]==index else "hidden"}><b>转移 {r["move"]} 次后</b>'
            for k in ("source","target"):
                out += f'''<div class="barlabel">{esc(s[k])}<span>{r[k+"_count"]} 次　{pct(r[k+"_pct"])}</span></div>
                <div class="track {k}"><i style="width:{r[k+"_pct"]}%"></i></div>'''
            out += '</div>'
        out += '</div></article>'
    else:
        out += '<article class="box"><h3>切换前先核对轻任务的路由</h3><p class="note warn">'+esc(" · ".join(WARN[k] for k in obj["warnings"]))+'</p>'
        if "NO_CONSERVE_ROUTE" not in obj["warnings"]:
            out += '<p class="hint">可手动选择 conserve 后预演 light，检查与默认路由的差异。拒绝时停止，不自动追加授权。</p>'
        out += '</article>'
    return out+'</section>'


def asset(name):
    return (ASSETS/name).read_text(encoding="utf-8")


def interval(p):
    begin,end = (datetime.fromisoformat(p[k]) for k in ("start","end_exclusive"))
    if begin.weekday()==0 and begin.hour==begin.minute==begin.second==begin.microsecond==0:
        return f"{begin:%Y 年 %m 月 %d 日} — {(end-timedelta(days=1)):%m 月 %d 日}"
    return f"{begin:%Y-%m-%d %H:%M} 至 {end:%m-%d %H:%M} 前"


def html(obj):
    p = obj["period"]
    flag = "模拟演示 · 全部为虚构数据" if obj["demo"] else "本地汇总 · 注意隐私"
    # Inert data only. No user-supplied strings are evaluated as markup or scripts.
    data = json.dumps(obj,ensure_ascii=True,allow_nan=False).replace("<","\\u003c").replace(">","\\u003e").replace("&","\\u0026")
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>StarCrossing · AI 资源周报 · {flag}</title><style>{asset("report.css")}</style></head>
<body><main id="top"><header><div class="brand">{asset("mark.svg")}StarCrossing <span>星阡陌</span></div>
<nav class="nav"><a href="#account">账户资源</a><a href="#projects">项目用量</a><a href="#local">派发复盘</a><a href="#shift">分工建议</a></nav>
<button id="print" class="js noprint">打印周报</button></header>
<div class="title"><div><h1>AI 资源周报</h1><p>{esc(interval(p))}　·　北京时间</p></div>
<span class="flag">{flag}</span></div>
{accounts(obj)}{projects(obj)}{local(obj)}{shift(obj)}
<article class="box full"><details><summary>统计口径与使用限制</summary>
<p>统计区间　{esc(p["start"])} 至 {esc(p["end_exclusive"])}。</p>
<p>报告期包含左端点，不含右端点。派发按开始时间，主控尝试按结束观察时间。周报边界与提供方的重置周期互相独立。</p>
<p>执行成功仅代表通过协议检查，仍需单独验收。平均和 P90 耗时包括失败尝试。未启动记录不参与成功率。</p>
<p>派发项目按显式登记的完整工作目录精确匹配。缺失显示为 —，未归属仍计入分母。缺少证据时不能认定两个模型使用不同额度池。</p>
<p>不含提示词或单次活动明细。汇总仍可能透露使用习惯，请谨慎分享。</p></details></article>
<footer><span>StarCrossing　/　{flag}　·　生成 {esc(obj["generated"])}</span><a href="#top">回到顶部 ↑</a></footer>
</main><script type="application/json" id="snapshot">{data}</script><script>{asset("report.js")}</script></body></html>'''

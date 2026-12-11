"""On-demand public search. Only the current query is sent to fixed endpoints."""
import html
import json
import re
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen
from xml.etree import ElementTree as ET

COMMAND = re.compile(r"^(?:(?:请|麻烦|能不能|可以|你能|帮我|帮忙|给我|替我)\s*)*(?:(?:上网|联网|网上|上网帮我|去网上)(?:搜索|搜一搜|搜一下|查一查|查一下|查查|查询|搜搜|搜|查)?|搜索一下|搜索|搜一搜|搜一下|搜搜|查一下|查一查|查查|查询)\s*[：:，,]?\s*")
NEWS = re.compile(r"新闻|头条|热搜|热榜|最新.{0,12}(消息|动态|进展)|(?:最近|近期).{0,15}(新消息|新进展|新动态|发生了什么)")
SOCIAL = re.compile(r"我(?:最近|今天|这两天).{0,12}(忙|累|新闻课|学新闻)|不(?:用|要)(?:上网|联网|搜|查)|(?:新闻|头条)(?:学|专业|稿|怎么写)|(?:写|编|创作).{0,6}新闻")
PRIVATE = re.compile(r"密码|密钥|身份证|验证码|银行卡|我的(?:账户|账号|余额|成绩|快递)|https?://\S*[?&](?:key|token)=|(?<!\d)1[3-9]\d{9}(?!\d)",re.I)
AGENT="YumemiChat/2.1 (interactive desktop knowledge lookup)"

def intent(message):
    text=message.strip(" \t\n。？！!?")
    specified=COMMAND.match(text) or re.match(r"^(?:(?:请|可以|能否|你能|帮我|麻烦|替我)\s*)+(?:搜|查)\s*",text)
    if SOCIAL.search(text) and not specified:return None
    news=NEWS.search(text)
    if news and not specified:
        asking=re.search(r"有哪些|有什么|有没有|什么新闻|哪条|咋回事|什么情况|看看|来[一点条两]|告诉我|吗$|呢$",text)
        headline_request=len(text)<=22 and (NEWS.fullmatch(text) or re.search(r"(新闻|头条|热搜|热榜|最新消息|最新进展|最新动态)$",text))
        personal=re.search(r"我.{0,12}(看|刷|喜欢|讨厌|怕|难过|累|开心)|(?:新闻|热搜).{0,8}(难过|焦虑|开心|难受)",text)
        if not asking and (not headline_request or personal):news=None
    if not specified and not news and not re.search(r"(最新版本|实时比分|今天.{0,8}比分|现在.{0,8}票价)",text):
        return None
    query=(text[specified.end():] if specified else text).strip(" ：:，,。？！?")
    return ("news" if news else "web",query)

def fetch(url,params):
    req=Request(url+"?"+urlencode(params),headers={"User-Agent":AGENT,"Accept-Language":"zh-CN,zh;q=0.9"})
    with urlopen(req,timeout=6) as response:
        raw=response.read(1024*1024+1)
    if len(raw)>1024*1024:raise ValueError("response too large")
    return raw

def clean(raw):
    value=html.unescape(raw or "")
    value=re.sub(r"<sup[^>]*>\s*([+−–-]?\d+)\s*</sup>",r"^\1",value,flags=re.I)
    return re.sub(r"\s+"," ",re.sub(r"<[^>]*>"," ",value)).strip()

def safe_link(url):
    parsed=urlsplit(url or "")
    return parsed.scheme in {"https","http"} and bool(parsed.hostname) and not parsed.username

def terms(value):
    value=value.lower()
    chunks=re.findall(r"[\u3400-\u9fff]+|[a-z0-9]+",value)
    return {t for s in chunks for t in ([s] if s.isascii() or len(s)==1 else [s[i:i+2] for i in range(len(s)-1)])}

def relevant(query,text):
    words=terms(query);matches=len(words & terms(text))
    return bool(words) and matches>=max(1,min(4,(len(words)+2)//3))

def excerpt(text,limit=98):
    s=re.split(r"(?<=[。！？])",text,1)[0].strip()
    if len(s)<=limit:return s
    head=s[:limit-1]
    cut=max(head.rfind(c) for c in "，；。")
    return head[:cut]+"。" if cut>=20 else head.rstrip("，、； ")+"…"

def usable(text):
    # Some feeds flatten scientific exponents to digits, changing their value.
    return bool(text) and not re.search(r"[×xX]\s*10\d{1,3}\b|[×xX]\s*10\d{1,3}(?=[\u3400-\u9fff])",text)

def web(query):
    query=re.sub(r"^什么是|(?:到底)?是什么(?:意思)?$","",query).strip() or query
    try:
        data=fetch("https://www.bing.com/search",{"q":query,"format":"rss","mkt":"zh-CN","setlang":"zh-hans"})
        for item in ET.fromstring(data).findall("./channel/item"):
            title=clean(item.findtext("title"));summary=clean(item.findtext("description"))
            url=item.findtext("link")
            if safe_link(url) and relevant(query,title+" "+summary) and usable(summary):
                site=urlsplit(url).hostname
                return f"{excerpt(summary)}\n来源：{site}",url
    except (OSError,ValueError,ET.ParseError):
        pass
    # Text extracts also work when a search feed is unavailable.
    data=json.loads(fetch("https://zh.wikipedia.org/w/api.php",{"action":"query","format":"json",
        "generator":"search","gsrsearch":query,"gsrlimit":2,"prop":"extracts|info","inprop":"url",
        "exintro":1,"explaintext":1,"exchars":450,"variant":"zh-cn"}))
    pages=sorted(data.get("query",{}).get("pages",{}).values(),key=lambda p:p.get("index",999))
    for page in pages:
        url=page.get("fullurl");summary=clean(page.get("extract"))
        if safe_link(url) and usable(summary) and relevant(query,page.get("title","")+" "+summary):
            return excerpt(summary)+"\n来源：中文维基百科",url
    return None

def news(query):
    subject=NEWS.sub(" ",query)
    subject=re.sub(r"最近|近期|最新|今天|这几天|这两天|这周|有什么|有没有|看一下|看看|来点|来一条|发生了什么|有哪些|关于|的|吗|呢|热点","",subject).strip(" ：:，,、？?")
    params={"hl":"zh-CN","gl":"CN","ceid":"CN:zh-Hans"}
    url="https://news.google.com/rss"
    if subject:
        url+="/search";params["q"]=subject+" when:7d"
    items=ET.fromstring(fetch(url,params)).findall("./channel/item")
    now=datetime.now(timezone.utc)
    candidates=[]
    for item in items:
        title=clean(item.findtext("title"));link=item.findtext("link")
        if not safe_link(link) or not title or subject and not relevant(subject,title):continue
        try:
            date=parsedate_to_datetime(item.findtext("pubDate") or "")
            if not now-timedelta(days=7)<=date<=now+timedelta(hours=1):continue
        except (TypeError,ValueError,OverflowError):continue
        publisher=clean(item.findtext("source"))
        if publisher:title=title.removesuffix(" - "+publisher)
        candidates.append((date,title,link,publisher))
    if candidates:
        date,title,link,publisher=max(candidates,key=lambda c:c[0])
        return f"{date.astimezone().strftime('%m月%d日')}的报道：{excerpt(title)}\n来源：{publisher or 'Google 新闻'}",link
    return None

def lookup(state,mode,query):
    state.topic="web";state.source="";state.ask_city=False
    if not query:return "想查什么？比如说“搜一下詹姆斯·韦布望远镜”。"
    if PRIVATE.search(query):return "我无法读取私人账户，也不会把这些信息发给搜索服务。"
    if len(query)>200:return "发几个要查的关键词吧，一小句就行。"
    try:
        result=news(query) if mode=="news" else web(query)
    except (OSError,ValueError,KeyError,TypeError,ET.ParseError):
        result=None
    if not result:return "这次没查到能核实的结果。要不要换个关键词？"
    answer,state.source=result
    return answer

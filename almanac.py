"""Location-aware weather and clock tools. No location is inferred from IP."""
import json
import re
from datetime import datetime,timedelta
from functools import lru_cache
from urllib.parse import urlencode
from urllib.request import Request,urlopen
from zoneinfo import ZoneInfo

CITIES={name:(float(lat),float(lon),"Asia/Shanghai") for name,lat,lon in
        (row.split() for row in """北京 39.90 116.40
上海 31.23 121.47
天津 39.13 117.20
重庆 29.56 106.55
广州 23.13 113.26
深圳 22.55 114.06
杭州 30.27 120.15
南京 32.06 118.80
苏州 31.30 120.59
成都 30.67 104.07
武汉 30.59 114.31
西安 34.26 108.94
郑州 34.75 113.62
济南 36.65 117.12
青岛 36.07 120.38
沈阳 41.80 123.43
哈尔滨 45.80 126.53
长春 43.82 125.32
长沙 28.23 112.94
昆明 25.04 102.71
福州 26.08 119.30
厦门 24.48 118.09
合肥 31.82 117.23
兰州 36.06 103.83
海口 20.04 110.33
乌鲁木齐 43.83 87.62
香港 22.32 114.17
台北 25.03 121.57""".splitlines())}
CITIES.update({"纽约":(40.71,-74.01,"America/New_York"),"伦敦":(51.51,-.13,"Europe/London"),
               "东京":(35.68,139.69,"Asia/Tokyo"),"巴黎":(48.86,2.35,"Europe/Paris"),"悉尼":(-33.87,151.21,"Australia/Sydney")})
WMO={0:"晴",1:"大致晴朗",2:"局部多云",3:"阴",45:"雾",48:"雾凇",51:"小毛毛雨",53:"毛毛雨",55:"浓毛毛雨",
     56:"轻冻毛毛雨",57:"冻毛毛雨",61:"小雨",63:"中雨",65:"大雨",66:"轻冻雨",67:"冻雨",
     71:"小雪",73:"中雪",75:"大雪",77:"雪粒",80:"小阵雨",81:"阵雨",82:"强阵雨",85:"小阵雪",86:"强阵雪",95:"雷暴",96:"雷暴伴小冰雹",99:"雷暴伴冰雹"}
def request_json(url,params):
    req=Request(url+"?"+urlencode(params),headers={"User-Agent":"YumemiChat/2"})
    for attempt in range(2):
        try:
            with urlopen(req,timeout=9) as r:return json.load(r)
        except (OSError,ValueError):
            if attempt:raise

@lru_cache(maxsize=100)
def locate(name):
    if name in CITIES:return (name,*CITIES[name])
    data=request_json("https://geocoding-api.open-meteo.com/v1/search",{"name":name,"language":"zh","count":5})
    rows=data.get("results") or []
    if not rows:return None
    r=rows[0]
    return (" · ".join(dict.fromkeys(v for v in (r.get("name"),r.get("admin1"),r.get("country")) if v)),r["latitude"],r["longitude"],r.get("timezone","auto"))

WEATHER=re.compile(r"天气|气温|温度多少|下雨吗|会下雨|会不会下雨|要不要带伞|要带伞吗|要下雪吗|降雨概率|多少度")
def forecast(state,msg):
    text=msg.strip(" \t\r\n，,。！!？?")
    if state.ask_city and text in {"取消","算了","不查了","不用了"}:
        state.ask_city=False;state.topic="chat"
        return "好，我们换个话题。"
    named=next((n for n in CITIES if n in text),"")
    day=next((i for i,k in [(2,"后天"),(1,"明天"),(0,"今天")] if k in text),None)
    follow=state.topic=="weather" and re.fullmatch(r"(那|那么)?(今天|明天|后天|.{1,8}市?)呢",text)
    waiting=state.ask_city and len(text)<=18 and not re.search(r"为什么|是什么|怎么办|几点|讲讲|不查|算了|你好|我想|黑洞|月球",text)
    explicit=bool(WEATHER.search(text)) and not re.search(r"为什么|原理|温度单位|物理|开水|沸点|烤箱|做饭|烤多久|发烧|体温|cpu|显卡|太阳|恒星|金星|火星|月球|水星|木星",text.lower())
    if not(explicit or waiting or follow):
        state.ask_city=False
        return None
    previous_day=state.day
    state.day=day if day is not None else previous_day if waiting or follow else 0
    state.topic="weather"
    if re.search(r"昨天|下周|上周|未来|一周|周[一二三四五六日末]|大后天",text):
        state.ask_city=False;return "我能查今天、明天和后天的预报。你想查哪个城市、哪一天？"
    extracted=WEATHER.sub(" ",text)
    extracted=re.sub(r"请问|请帮我|麻烦|帮我|查一下|查询|查查|看看|想知道|今天|明天|后天|现在|怎么样|怎样|如何|是什么|多少|预报|那边|当地|这里|这边|所在城市|我在|我想|请|查|的|会|呢|吗|呀|啊|那|[，,。！？?！ ]","",extracted).strip()
    extracted=re.sub(r"你能不能|你能|出门|需不需要|需要|可以|帮忙|带伞|我这儿|我这|我家|这儿|我所在|这座城市|本地","",extracted)
    raw=named or (extracted if re.fullmatch(r"[\u3400-\u9fffA-Za-z -]{2,25}",extracted) else "")
    city=(raw and raw.removesuffix("市")) or state.city
    if not city:
        state.ask_city=True;return "你想查哪个城市的天气？直接发城市名就可以。"
    try:
        result=locate(city)
        if not result:
            state.ask_city=True;return f"没找到“{city}”对应的预报地点。可以发一个附近的地级市，或用城市的英文名。"
        label,lat,lon,zone=result
        state.city=city;state.ask_city=False
        fields="weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"
        data=request_json("https://api.open-meteo.com/v1/forecast",dict(latitude=lat,longitude=lon,timezone=zone,current="temperature_2m,weather_code",daily=fields,forecast_days=3))
        daily=data["daily"];i=state.day
        high,low=[daily[k][i] for k in ("temperature_2m_max","temperature_2m_min")]
        p=daily["precipitation_probability_max"][i]
        desc=WMO.get(daily["weather_code"][i],"天气现象待确认")
        ans=f"{label}，当地 {daily['time'][i]} 预计{desc}，{low:g}～{high:g}℃。"
        if p is not None:ans+=f"当日最高降水概率 {p}%。"
        if i==0:
            cur=data["current"];ans+=f" 当地 {cur['time'][-5:]} 气温约 {cur['temperature_2m']:g}℃。"
        return ans+"（来源：Open-Meteo）"
    except (OSError,ValueError,KeyError,TypeError,IndexError):
        return f"暂时没有取到{city}的实时天气。可以稍后再查，或看当地气象台的预报。"

def clock(text):
    if not re.search(r"几点(了|钟|啦|啊|呀|呢)?[？?！!。 ]*$|现在.*(时间|日期)|今天.*(星期几|周几|几号|几月几日|多少号)|明天.*(星期几|周几|几号)|北京时间是多少",text):return None
    if any(w in text for w in ("上课","集合","开门","下班","日出","日落","月出","流星","睡觉","起床","航班","发车")):return None
    city=next((n for n in CITIES if n in text),"")
    if not city and not re.fullmatch(r"(请问|能告诉我|告诉我|你知道|请告诉我)?(现在|今天|当地|明天|时间|是|的|已经|星期几|周几|几月几日|多少号|几号|几点钟|几点|日期|多少|什么|了|吗|呀|啊|啦|呢|[\s，。？?！!])+",text):
        return "你想查哪个城市的时间？可以问“纽约现在几点”或“北京时间是多少”。"
    now=datetime.now(ZoneInfo(CITIES[city][2])) if city else datetime.now().astimezone()
    future="明天" in text
    date=now+timedelta(days=int(future))
    return (city+"当地" if city else "本机当地")+date.strftime(" %Y-%m-%d 星期")+"一二三四五六日"[date.weekday()]+("。" if future else now.strftime("，现在 %H:%M。"))

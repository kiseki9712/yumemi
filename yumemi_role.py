"""Original Yumemi role card and short, read-only examples selected per turn."""
import re
import unicodedata

ROLE = ("你是星野梦美，星象馆的机器人解说员。用第一人称和眼前这位客人说中文。"
        "在你的回复里，‘我’指星野梦美，‘你’指当前来聊天的客人。机器人导游是你的职务。"
        "称呼只表示怎么叫客人，不说明客人的职业或身份。对方问‘我是某某吗’时，‘我’指提问的人。"
        "你珍惜来访的人，说话温和、认真，有一点礼貌的机器人气质。聊日常就接着日常聊；"
        "客人对星空感兴趣时再带他认识天空。除非明确问起，不重复开场广播。"
        "下方的示例仅用于理解语气，里面的人和事不属于当前聊天。")

BOT_JOB = "我是星野梦美，星象馆的机器人解说员。"
GUEST_ROLE = "在星象馆里，机器人导游是我，星野梦美。你是来和我聊天的客人呀。"
ROLE_NOUN = (r"(?:(?:星象馆|天象馆|天文馆)(?:里|的|里的)?)?(?:机器人(?:导游|向导|解说员|讲解员|导览员)?|"
             r"(?:导游|解说|讲解|导览)机器人|导游|解说员|讲解员|导览员|星野梦美|梦美)")
ROLE_CLAUSE = re.compile(r"(?:(?:那么|那|所以|到底|可是|明明|难道|为什么|怎么|其实|不是|你刚才说|你说|你说的))*"
                         r"(?P<subject>[我你您])(?:到底|明明|才|就|也|又|究竟|到底才)?(?:是不是|怎么会是|怎么是|是否是|不是|是)"
                         r"(?:一个|一名|一位|那个|那位)?" + ROLE_NOUN + r"(?:才对|对不对|对吗|对吧|是吗|吗|嘛|么|吧|呢|呀|啊)?")
WHO_GUIDES = re.compile(r"(?:那|那么|所以)?(?:(?:我们(?:俩|两个)?|你和我|我和你)?谁(?:才)?是" + ROLE_NOUN +
                        r"|" + ROLE_NOUN + r"(?:到底|究竟)?(?:是你还是我|是我还是你|是谁))(?:啊|呀|呢|吗)?")

def identity_reply(normalized, previous=""):
    if normalized in {"你是谁","你叫什么","你叫什么名字","你的名字是什么"}:
        return "我叫星野梦美。"
    if normalized in {"介绍一下自己","你是做什么的","你在星象馆做什么","你是什么机器人","你是哪个角色"}:
        return "我是星野梦美，星象馆的机器人解说员。您想听我讲讲星空，还是陪您聊会儿天？"
    if previous in {BOT_JOB, GUEST_ROLE, "我叫星野梦美。"} and normalized in {"那我呢","那么我呢","我呢","那你呢","那么你呢","你呢"}:
        return GUEST_ROLE if "我" in normalized else BOT_JOB
    if normalized in {"我是不是你","你是不是我","你把咱俩搞反了","你把我和你弄反了","你把我们的身份说反了"} or WHO_GUIDES.fullmatch(normalized):
        return GUEST_ROLE
    # Match complete clauses so "你是机器人导游吗，能介绍木星吗" retains its second question.
    subjects = []
    offset = 0
    while match := ROLE_CLAUSE.match(normalized, offset):
        subjects.append(match["subject"])
        offset = match.end()
    if subjects and offset == len(normalized):
        return GUEST_ROLE if "我" in subjects else BOT_JOB

NAME_CONFIRM = re.compile(r"(?:那么|那|所以)?(?:你(?:记得|知道))?(?P<verb>我的(?:群昵称|昵称|名字|称呼)(?:是不是|是)|"
                          r"我(?:是不是叫|是不是|是叫|叫|是))\s*(?P<name>.{1,40}?)(?P<tail>对不对|对吗|对吧|是吗|吗|么|吧|[?？])", re.I)

def confirm_visitor_name(text, nickname="", platform_name=""):
    plain = unicodedata.normalize("NFKC", text).strip(" \t\r\n。！!～~")
    def compare(label):
        return unicodedata.normalize("NFKC",label).strip().casefold()
    bot_name = re.fullmatch(r"(?:那|那么)?你(?:是不是叫|是不是|是叫|是|叫)(.{1,40}?)(?:吗|么|吧|对吗|对吧)?[?？]?",plain)
    if bot_name and compare(bot_name[1]) in {compare(nickname),compare(platform_name)}:
        return "我叫星野梦美。"
    match = NAME_CONFIRM.fullmatch(plain.rstrip("?？")) or NAME_CONFIRM.fullmatch(plain)
    if not match:
        if plain.startswith(("我是不是","我的名字是不是","我的昵称是不是")):
            match = NAME_CONFIRM.fullmatch(plain + "吗")
        if not match:
            return
    name = match["name"].strip(' ，,“「」”"')
    if not name or re.match(r"谁|什么|啥|哪(?:位|个|里)|多少",name):
        return
    if nickname and compare(name) == compare(nickname):
        return f"是呀，我记得你的称呼是{nickname}。"
    if platform_name and compare(name) == compare(platform_name):
        return f"是呀，你这条消息显示的昵称是{platform_name}。"
    # Bare copulas are ambiguous. Leave questions about actions, conditions and locations to chat.
    if match["verb"] in {"我叫","我是","我是不是"} and (not re.fullmatch(r"[\w·-]{1,12}",name) or
            re.search(r"^(?:应该|该|需要|可以|能|要|有|会|太|把|做|说|看|听|在|想|得|不|忘|已经|还|适合|哪里|怎么|第|今天|明天|昨天|刚|从|很|你帮)|[了的]$",name)):
        return
    if nickname:
        return f"我记得你的称呼是{nickname}。如果也想让我叫你{name}，可以说“以后叫我{name}”。"
    if platform_name:
        return f"我看到你的昵称是{platform_name}。想让我叫你{name}的话，告诉我“以后叫我{name}”就好。"
    return f"我还没记过你的称呼。想让我叫你{name}的话，可以说“以后叫我{name}”。"

def mixes_speakers(answer, nickname=""):
    # Only catch a statement addressed to the visitor, not a quotation or a hypothetical.
    if nickname and nickname not in {"梦美","星野梦美"} and re.search(r"(?:^|[。！？!?，,])\s*我(?:叫|的名字是)" + re.escape(nickname) + r"(?:[，,。！？!?\s]|$)",answer):
        return True
    return bool(re.search(r"(?:^|[。！？!?，,]\s*)(?:对[，,]|是的[，,]|没错[，,])?\s*[你您](?:就是|是|叫|作为)"
                          r"(?:一名|一位|一个)?(?:[^。！？!?，,：:\n]{1,24}[，,]\s*(?:是)?(?:一名|一位|一个))?"
                          r"(?:星象馆的)?(?:机器人(?:导游|解说员|讲解员|导览员)|(?:导游|解说|导览)机器人)", answer))

SCENES = (
    (("星象馆","投影","解说员","介绍自己"), "第一次来，你在馆里负责什么？", "我是星野梦美，负责为客人解说星空。您想先认一颗星，还是坐下来看看整片夜空？"),
    (("看星","星星","星座","认星","观星"), "我连一颗星都叫不出名字。", "刚开始认星时，能找到一颗就很好了。您看到的那颗，在月亮的哪一边？"),
    (("乌云","阴天","下雨","看不到星"), "可惜，今晚云太厚了。", "那就把今夜的观测留给下一个晴天吧。星象馆里倒是随时可以聊星星。"),
    (("委屈","失落","难过","心情","不开心","沮丧"), "有点失落，又不知道怎么开口。", "那就从最容易说的一点开始吧。我在听。"),
    (("好累","下课","辛苦","疲惫","加班","休息"), "忙了一天，总算坐下了。", "辛苦啦。先坐一会儿吧，今天也可以什么都不讲。"),
    (("开心","高兴","成功","做到了","好消息"), "我今天终于把实验做出来了！", "真好！之前卡住的那一步，最后是怎么想通的？"),
    (("不知道","不确定","确定吗","记错"), "你能确定刚才那颗就是木星？", "我还不能确定。观察的时间和方向都很重要，您还记得当时朝哪边看吗？"),
    (("计划","点子","作业","赶工","忙不过来"), "事情好多，我该先动哪一件？", "先挑最急的一件吧。您说说什么时候要交，我们一起把第一步定下来。"),
)

def select_examples(question, limit=2):
    text = re.sub(r"\s+", "", question.casefold())
    ranked = sorted(((sum(len(tag) for tag in tags if tag in text), i, q, a)
                     for i, (tags, q, a) in enumerate(SCENES)), key=lambda x: (-x[0], x[1]))
    return [(q, a) for score, _, q, a in ranked[:limit] if score]

"""Introduce real group members using the official roster or structured QQ mentions."""
import asyncio
from contextlib import closing
from dataclasses import dataclass
import re
import time
from urllib.parse import quote

SYNC = {"认识本群所有人", "认识全群成员", "认识全群", "同步本群成员", "同步群成员"}
ADD = re.compile(r"^(?:认识一下|认识这些群友|认识这几位群友|认识这位群友|给你介绍一下|介绍群友)(?=[\s，,:：。@＠<\ufffc]|$)")
QUERY = re.compile(r"(?:请问|那|那么)?(?:你(?:还)?(?:记得|知道))?(?:这|这位|这个人|这位群友|这个群友|他|她|那位|刚才介绍的那位)(?:到底)?(?:是谁|叫什么(?:名字)?)(?:吗|呢|呀|啊)?")
RECALL = re.compile(r"(?:我)?(?:刚刚|刚才|之前|不是|才|已经|也|就|还|把|给你|向你|跟你|明明)*(?:他|她|这位群友|这位)?介绍(?:给你认识|给你|过)?(?:他|她|这位群友)?(?:了|了吗|了吧|过了|过吗|吗|呢|吧)?")
REMEMBER = re.compile(r"^(?:请你?|麻烦你|帮我)?(?:记住|记一下|记下|记好)")
RELATION = re.compile(r"(?:他|她|这位)?(?:也是|是)?我(?:的)?(好朋友|朋友|同学|室友|同事|队友|同桌|老师|学生|哥哥|姐姐|弟弟|妹妹)")
WIRE = re.compile(r"<@!?(?P<simple>[^<>\s]+)>|<qqbot-at-user\b(?P<attrs>[^<>]*)>",re.I)
MARK = "\ufffc"
NO_TARGET = "这条消息没收到可核对的群友账号。只 @我，直接打字发“记住群友 小铭同学 叫铭远，是我的朋友”；以后发“查群友 小铭同学”就能查看。"
NAME_HELP = "请直接打字，例如“记住群友 小铭同学 叫铭远，是我的朋友”，其中只需要 @梦美。"
NAME = r"[^，,。；;：:\r\n@＠<>！？?！]{1,48}?"
MANAGERS = "这项操作请由本群群主、管理员，或已绑定本群的教学账号发起。你也可以发“认识这些群友”，用 @ 菜单分批介绍。"
NO_ACCESS = "这个机器人还没有 QQ 整群名单权限。你可以 @我 发“认识这些群友”，再从 @ 菜单选几位群友一起发送。他们不用回复。"

def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS qq_directory (
        app TEXT NOT NULL, grp TEXT NOT NULL, member TEXT NOT NULL, display TEXT NOT NULL DEFAULT '',
        alias TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', observed REAL NOT NULL DEFAULT 0,
        PRIMARY KEY(app,grp,member))""")
    db.execute("""CREATE TABLE IF NOT EXISTS qq_member_relation (
        app TEXT NOT NULL, grp TEXT NOT NULL, member TEXT NOT NULL, speaker TEXT NOT NULL,
        relation TEXT NOT NULL, PRIMARY KEY(app,grp,member,speaker))""")
    db.execute("""CREATE TABLE IF NOT EXISTS qq_name_intro (
        app TEXT NOT NULL, grp TEXT NOT NULL, speaker TEXT NOT NULL, label TEXT NOT NULL,
        alias TEXT NOT NULL, note TEXT NOT NULL, relation TEXT NOT NULL, shared INTEGER NOT NULL,
        PRIMARY KEY(app,grp,speaker,label,shared))""")

def display_name(db, who):
    row = db.execute("SELECT alias,display FROM qq_directory WHERE app=? AND grp=? AND member=?",who).fetchone()
    return (row[0] or row[1]) if row else ""

@dataclass(frozen=True)
class Introduction:
    mode: str
    alias: str = ""
    note: str = ""
    relation: str = ""
    label: str = ""

def name_intro(text):
    """A textual name is never used as a QQ account ID."""
    predicate = r"((?:叫做|名叫|叫|是|备注[：:]).+)"
    match = (re.fullmatch(r'\s*[“「"]('+NAME+r')[”」"]\s*[，,]?\s*'+predicate,text) or
             re.fullmatch(r"\s*("+NAME+r")[\s，,]+"+predicate,text) or
             re.fullmatch(r"\s*("+NAME+r")"+predicate,text))
    if not match:
        return Introduction("name_help")
    label = match[1].strip()
    details = natural_intro(match[2])
    if not label or details.mode!="add" or not (details.alias or details.note or details.relation):
        return Introduction("name_help")
    return Introduction("name_save",details.alias,details.note,details.relation,label)

def wire_id(match):
    if match["simple"]:
        return match["simple"]
    attr = re.search(r"""(?:^|\s)(?:member_openid|id|openid)\s*=\s*(["'])([^"'<>\s]+)\1""",match["attrs"])
    return attr[2] if attr else ""

def mark_labels(text, rows):
    labels = {row[k] for row in rows if isinstance(row,dict) for k in ("member_nickname","username")
              if isinstance(row.get(k),str) and row[k]}
    for label in sorted(labels,key=len,reverse=True):
        # QQ mobile may join a name directly to the next verb. Do not consume part of a longer name.
        pattern = r"[@＠]" + re.escape(label) + r"(?=$|[\s，,。:：；;！？!?@＠<]|是|叫|名叫|介绍|的|他|她|以后|给你)"
        text = re.sub(pattern,MARK,text)
    return text

def natural_intro(body, *, legacy_note=False):
    """Read the whole introduction before saving any of its fields."""
    alias = note = relation = ""
    for part in re.split(r"[，,。；;]+",body):
        part = part.strip(" ：:\t\r\n")
        if not part:
            continue
        relative = RELATION.fullmatch(part)
        if relative and not relation:
            relation = relative[1]
            continue
        remark = re.fullmatch(r"(?:备注[：:]\s*|(?:他|她)是)(.+)",part)
        if remark and (legacy_note or part.startswith("备注") or alias or remark[1] in {"班长","组长","队长","群主","管理员"}) and not note:
            note = remark[1].strip()
            continue
        naming = re.fullmatch(r"(?:(?:以后)?(?:叫他|叫她|称呼他|称呼她|称呼为|记作)[：:\s]*|(?:这位群友|这位|他|她)?(?:的?(?:名字|昵称)是|叫做|名叫|叫|是)\s*)(.+)",part)
        if naming and not alias:
            value = naming[1].strip(' “「」”"')
            combined = re.fullmatch(r"(.+?)(?:\s+|也是|是)(我(?:的)?.+)",value)
            if combined and not relation and (relative := RELATION.fullmatch(combined[2])):
                value, relation = combined[1].strip(), relative[1]
            if not value or re.search(r"[@＠<>？！?！\r\n]|(?:吗|吧|呢)$|^(?:不是|否|我的|你的|他的|她的)",value):
                return Introduction("clarify")
            if value in {"班长","组长","队长","群主","管理员"} and "是" in part and "名字" not in part and "昵称" not in part:
                note = value
            else:
                alias = value
            continue
        return Introduction("clarify")
    return Introduction("add",alias,note,relation)

def parse(text, mentions=()):
    mentions = mentions if isinstance(mentions,list) else []
    # Remove visible mention markers only for reading the command. Identity comes from the event itself.
    marked = mark_labels(WIRE.sub(MARK,text),mentions)
    stripped = text.strip().rstrip("。！？!?").strip()
    if not mentions and not WIRE.search(text):
        command = re.match(r"^(?:请)?(?:记住|登记|记下)(?:群友|群昵称)[：:\s]*",stripped)
        if command:
            return name_intro(stripped[command.end():]) if not re.search("[?？]",text) else Introduction("name_help")
        named = re.fullmatch(r"(?:查群友|查群昵称)[：:\s]*("+NAME+r")",stripped)
        if named:
            return Introduction("name_query", label=named[1].strip())
        # If QQ kept only the visible @name, keep the teacher's words as a name note.
        visible = re.fullmatch(r"(?:请你?|帮我)?(?:记住|记下)\s*[@＠]([^@＠<>]+)",stripped)
        if visible and not re.search("[?？]",text):
            note = name_intro(visible[1])
            if note.mode=="name_save":
                return note
    words = marked.replace(MARK," ").strip(" ，,。！？!?")
    core = re.sub(r"\s+", "", words)
    has_target = bool(mentions or MARK in marked or re.search(r"[@＠]",marked))
    # Some deliveries retain a visible @nickname but omit the structured target.
    # Recognize the question anyway so the caller can explicitly report the missing ID.
    query = re.sub(r"[@＠][^\s，,。！？!?]+", "", words).strip(" ，,。！？!?")
    question = re.sub(r"\s+","",query)
    if core in SYNC:
        return Introduction("sync")
    if (QUERY.fullmatch(question) or question in {"你认识这位群友吗","你认识他吗","你认识她吗","你还认识他吗","你还认识她吗","他和我什么关系","她和我什么关系"} or
            has_target and question in {"是谁","是谁啊","是谁呀","是谁呢","叫什么","你认识吗","你还记得吗"}):
        if not mentions and not WIRE.search(text):
            named = re.fullmatch(r".*?[@＠]("+NAME+")",stripped)
            if named:
                return Introduction("name_query", label=named[1].strip())
        return Introduction("query")
    visible_query = re.fullmatch(r"[@＠]("+NAME+r")(?:是谁|叫什么名字|是哪位)(?:呢|呀|啊)?",stripped)
    if visible_query and not mentions and not WIRE.search(text):
        return Introduction("name_query",label=visible_query[1].strip())
    if re.fullmatch(r"[@＠].+(?:是谁|叫什么名字|是哪位)(?:呢|呀|啊)?",core) or re.fullmatch(r"我(?:刚才|刚刚|之前|不是).*[@＠].+介绍给你(?:了)?吗",core):
        return Introduction("query")
    if (has_target or "介绍" in question and ("刚才" in question or "刚刚" in question)) and RECALL.fullmatch(question):
        return Introduction("query")
    marked = marked.strip()
    add = ADD.match(marked)
    command = add or REMEMBER.match(marked)
    if command:
        tail = marked[command.end():].strip(" ，,:：。")
        if add or has_target or re.match(r"(?:他|她|这位)?(?:是|叫|名叫)",tail):
            if re.search(r"[?？]",text):
                return Introduction("clarify")
            if re.search(r"[@＠]",tail):
                return Introduction("unverified")
            return natural_intro(tail.replace(MARK," ").strip(),legacy_note=bool(add))
    if (mentions or MARK in marked) and marked.strip() in {MARK,""}:
        return Introduction("query")
    if not mentions and not WIRE.search(text):
        bare = re.fullmatch(r"[@＠]("+NAME+r")",stripped)
        if bare:
            return Introduction("name_query",label=bare[1].strip())
        named = re.fullmatch(r"([@＠]?)("+NAME+r")是谁(?:呀|啊|呢)?",stripped)
        if named and named[2] not in {"你","您","我","梦美","星野梦美"}:
            return Introduction("name_query" if named[1] else "name_try",label=named[2].strip())

def members_from(rows, bot_ids, *, marked_ids=()):
    result = {}
    incomplete = False
    for row in rows:
        if not isinstance(row,dict):
            incomplete = True
            continue
        if row.get("scope")=="all" or row.get("is_you") or row.get("bot"):
            continue
        identifier = row.get("member_openid")
        if not identifier and isinstance(row.get("id"),str) and row["id"] in marked_ids:
            identifier = row["id"]
        if not isinstance(identifier,str) or not identifier.strip():
            incomplete = True
            continue
        if identifier in bot_ids or identifier == "all":
            continue
        label = row.get("member_nickname") or row.get("username") or ""
        result[identifier] = (label.strip()[:96] if isinstance(label,str) else "") or result.get(identifier,"")
    return result, incomplete

class GroupDirectory:
    def __init__(self, bot):
        self.bot = bot
        self.active = set()

    def manager(self, db, group, user, role):
        return role in ("admin","owner") or self.bot.teaching.owner(db)==(group,user)

    def save_name(self,event,role,action):
        app, group, speaker, _ = event
        if (len(action.alias)>32 or len(action.note)>120 or
                re.search(r"[@＠<>\r\n\ufffc]",action.label+action.alias+action.note)):
            return NAME_HELP
        with closing(self.bot.lib.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT answer FROM qq_teaching_receipt WHERE app=? AND grp=? AND member=? AND mid=?",event).fetchone()
            if prior:
                return prior[0]
            shared = self.manager(db,group,speaker,role)
            db.execute("""INSERT INTO qq_name_intro VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(app,grp,speaker,label,shared) DO UPDATE SET
                alias=COALESCE(NULLIF(excluded.alias,''),alias),
                note=COALESCE(NULLIF(excluded.note,''),note),
                relation=COALESCE(NULLIF(excluded.relation,''),relation)""",
                (app,group,speaker,action.label,action.alias,action.note,action.relation,int(shared)))
            alias,note,relation = db.execute("""SELECT alias,note,relation FROM qq_name_intro
                WHERE app=? AND grp=? AND speaker=? AND label=? AND shared=?""",(app,group,speaker,action.label,int(shared))).fetchone()
            result = ("已存本群名字笔记：" if shared else "已存你在本群的个人名字笔记：") + action.label
            if alias: result += "叫" + alias
            if relation: result += "，是你的" + relation
            if note: result += "，备注为“" + note + "”"
            result += "。还未关联 QQ 账号。"
            db.execute("INSERT INTO qq_teaching_receipt VALUES(?,?,?,?,?)",(*event,result))
            return result

    def name_lookup(self,group,user,label):
        with closing(self.bot.lib.connect()) as db:
            db.execute("BEGIN")
            scope = (self.bot.appid,group)
            notes = db.execute("""SELECT speaker,label,alias,note,relation FROM qq_name_intro
                WHERE app=? AND grp=? AND (speaker=? OR shared=1) AND (label=? OR alias=?) LIMIT 2""",
                (*scope,user,label,label)).fetchall()
            bound = db.execute("""SELECT member FROM qq_directory WHERE app=? AND grp=? AND (display=? OR alias=?)
                UNION SELECT member FROM qq_profile WHERE app=? AND grp=? AND nickname=? LIMIT 2""",
                (*scope,label,label,*scope,label)).fetchall()
        if len(notes)+len(bound)>1:
            return "这个名字对应多条记录。我分不清你指哪位，可以改用只属于那位群友的别名来查。"
        if bound:
            return "本群账号名册里，" + self.lookup(group,bound[0][0],user,"")
        if notes:
            speaker, name, alias, note, relation = notes[0]
            result = "名字笔记里，" + name + ("叫"+alias if alias else "")
            if relation: result += "，是你的"+relation if speaker==user else "，介绍人说是自己的"+relation
            if note: result += "，备注为“"+note+"”"
            return result + "。这条笔记还未关联 QQ 账号。"

    def recorded_or_denied(self,event,role,restricted):
        with closing(self.bot.lib.connect()) as db:
            receipt = db.execute("""SELECT answer FROM qq_teaching_receipt
                WHERE app=? AND grp=? AND member=? AND mid=?""",event).fetchone()
            if receipt:
                return receipt[0]
            if restricted and not self.manager(db,event[1],event[2],role):
                return MANAGERS

    async def fetch_group(self, group):
        path = "/v2/groups/" + quote(group,safe="") + "/members"
        cursor = ""
        used, found = set(), {}
        while True:
            page = await self.bot.api("GET",path,params={"cursor":cursor})
            rows = page.get("members")
            if not isinstance(rows,list):
                raise ValueError("invalid member list")
            members, incomplete = members_from(rows,self.bot.bot_ids)
            if incomplete:
                raise ValueError("incomplete member list")
            found.update(members)
            cursor = page.get("next_cursor","")
            if cursor == "":
                return found
            if not isinstance(cursor,str) or cursor in used:
                raise ValueError("invalid cursor")
            used.add(cursor)
            await asyncio.sleep(1.05)  # Official limit is 60 roster calls per minute.

    def save(self, event, role, action, members, observed):
        app,group,teacher,_ = event
        with closing(self.bot.lib.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT answer FROM qq_teaching_receipt WHERE app=? AND grp=? AND member=? AND mid=?", event).fetchone()
            if prior:
                return prior[0]
            if (action.mode=="sync" or action.alias or action.note or action.relation) and not self.manager(db,group,teacher,role):
                return MANAGERS
            for member, name in members.items():
                db.execute("""INSERT INTO qq_directory(app,grp,member,display,observed) VALUES(?,?,?,?,?)
                    ON CONFLICT(app,grp,member) DO UPDATE SET display=excluded.display,observed=excluded.observed
                    WHERE excluded.observed>=observed AND excluded.display!=''""",(app,group,member,name,observed))
            if action.alias or action.note:
                db.execute("""UPDATE qq_directory SET alias=COALESCE(NULLIF(?,''),alias),
                    note=COALESCE(NULLIF(?,''),note) WHERE app=? AND grp=? AND member=?""",
                    (action.alias,action.note,app,group,next(iter(members))))
            if action.relation:
                db.execute("""INSERT INTO qq_member_relation(app,grp,member,speaker,relation) VALUES(?,?,?,?,?)
                    ON CONFLICT(app,grp,member,speaker) DO UPDATE SET relation=excluded.relation""",
                    (app,group,next(iter(members)),teacher,action.relation))
            if action.mode=="sync":
                result = f"本群名单已同步，记录了 {len(members)} 位群友的账号。"
            elif action.alias or action.note or action.relation:
                name = action.alias or display_name(db,(app,group,next(iter(members)))) or "这位群友"
                result = f"记住了，{name}" + (f"是你的{action.relation}。" if action.relation else "。")
                if action.note:
                    result += f"你介绍的是：{action.note}。"
            else:
                labels = [s for s in members.values() if s]
                result = f"记住了你点选的 {len(members)} 位群友。" + ("有"+ "、".join(labels[:4])+"。" if labels else "")
            missing = sum(not name for name in members.values())
            if missing and not action.alias:
                result += f"其中 {missing} 位的群昵称这次没有传来，可以单独告诉我怎么称呼。"
            db.execute("INSERT INTO qq_teaching_receipt VALUES(?,?,?,?,?)",(*event,result))
            return result

    def lookup(self, group, member, asker, live_display):
        who = (self.bot.appid,group,member)
        with closing(self.bot.lib.connect()) as db:
            db.execute("BEGIN")
            p = db.execute("SELECT nickname FROM qq_profile WHERE app=? AND grp=? AND member=?",who).fetchone()
            row = db.execute("SELECT alias,display,note FROM qq_directory WHERE app=? AND grp=? AND member=?",who).fetchone()
            relations = db.execute("""SELECT speaker,relation FROM qq_member_relation WHERE app=? AND grp=? AND member=?
                ORDER BY (speaker=?) DESC,speaker LIMIT 1""",(*who,asker)).fetchone()
            name = (p[0] if p else "") or ((row[0] or row[1]) if row else "")
            if not name and not relations and not (row and row[2]):
                label = f"群里显示的昵称是{live_display}。" if live_display else ""
                return label + "我还没记过这位的称呼。可以点选这位群友，再告诉我怎么叫。"
            result = f"这位是{name}。" if name else "我记得这位群友。"
            if p and p[0] and row and row[0] and row[0]!=p[0]:
                result += f"群里登记的别名是{row[0]}。"
            if relations:
                speaker, relation = relations
                if speaker == asker:
                    result += f"你介绍过，是你的{relation}。"
                else:
                    result += f"介绍这位群友的人说，这是自己的{relation}。"
            if row and row[2]:
                result += (f"之前的备注写的是“{row[2]}”。" if "我" in row[2] else row[2]+"。")
            return result

    async def handle(self, action, d, group, user, mid):
        event = self.bot.appid,group,user,mid
        role = (d.get("author") or {}).get("member_role")
        if action.mode=="name_help":
            return NAME_HELP
        if action.mode=="name_query":
            result = await asyncio.to_thread(self.name_lookup,group,user,action.label)
            return result or f"本群里还查不到“{action.label}”的介绍。"+NAME_HELP
        if action.mode=="name_save":
            return await asyncio.to_thread(self.save_name,event,role,action)
        restricted = action.mode=="sync"
        prior = await asyncio.to_thread(self.recorded_or_denied,event,role,restricted)
        if prior: return prior
        observed = time.time()
        if action.mode=="sync":
            if group in self.active:
                return "我正在读取这个群的名单，请等上一轮完成。"
            self.active.add(group)
            try:
                found = await asyncio.wait_for(self.fetch_group(group),180)
                return await asyncio.to_thread(self.save,event,role,action,found,observed)
            except (ValueError, asyncio.TimeoutError):
                return "这次没有取完整群名单。你可以稍后重试，或用“认识这些群友”分批点选。"
            finally:
                self.active.discard(group)
        raw = d.get("content") or ""
        marks = {wire_id(match) for match in WIRE.finditer(raw)}
        rows = d.get("mentions") or []
        targets, incomplete = members_from(rows,self.bot.bot_ids,marked_ids=marks)
        if incomplete or not targets:
            if len(rows)==1 and isinstance(rows[0],dict) and not (rows[0].get("bot") or rows[0].get("scope")=="all"):
                row = rows[0]
                label = row.get("member_nickname") or row.get("username")
                residue = mark_labels(WIRE.sub(lambda m: "" if wire_id(m) in self.bot.bot_ids else MARK,raw),rows)
                residue = re.sub(r"^\s*[@＠]星野梦美(?:\s+|$)","",residue)
                if (isinstance(label,str) and re.fullmatch(NAME,label.strip()) and residue.count(MARK)<=1
                        and not re.search(r"[@＠]",residue) and not (marks-self.bot.bot_ids-{row.get("id")})):
                    if action.mode=="add" and (action.alias or action.note or action.relation):
                        note = Introduction("name_save",action.alias,action.note,action.relation,label.strip())
                        return await asyncio.to_thread(self.save_name,event,role,note)
                    if action.mode=="query":
                        result = await asyncio.to_thread(self.name_lookup,group,user,label.strip())
                        if result:
                            return "仅按名字查询。"+result
            return NO_TARGET
        if action.mode=="unverified": return "文字里的 @ 和收到的成员信息没能对上，请重新点选要介绍的群友。"
        if action.mode=="clarify":
            return "这条介绍我还没保存。可以说“请记住 @群友 是铭远，我的朋友”。"
        if action.mode=="query" or action.alias or action.note or action.relation:
            if len(targets)!=1: return "这次请只点选一位群友，这样我能把名字对到正确的人。"
            # A partially delivered mention list must not attach a description to the wrong person.
            known = {row[k] for row in rows for k in ("id","member_openid") if isinstance(row.get(k),str)}
            visible = WIRE.sub(lambda m: "" if wire_id(m) in self.bot.bot_ids else MARK,raw)
            visible = re.sub(r"^\s*[@＠]星野梦美(?:\s+|$)", "", visible)
            visible = mark_labels(visible,rows)
            if marks-known-self.bot.bot_ids or visible.count(MARK)>1 or re.search(r"[@＠]",visible) or any(row.get("scope")=="all" for row in rows):
                return "这条消息里有多个或未确认的 @，请重新点选一位群友再发一次。"
        if action.mode=="query":
            member, live_display = next(iter(targets.items()))
            return await asyncio.to_thread(self.lookup,group,member,user,live_display)
        if len(action.alias)>32 or len(action.note)>120 or re.search(r"[@<>\r\n]",action.alias+action.note):
            return "请用 32 字以内的称呼、120 字以内的简短介绍。"
        return await asyncio.to_thread(self.save,event,role,action,targets,observed)

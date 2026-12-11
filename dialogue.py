import os
import json
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from sky_notes import retrieve
from yumemi_role import ROLE, mixes_speakers, select_examples

ROOT=Path(sys.executable if getattr(sys,"frozen",False) else __file__).resolve().parent
MODEL_DIR=ROOT/"本地模型"
LOCK=threading.Lock()
TIPS=[
    (("找不到钥匙","钥匙丢了","钥匙忘放哪"),"先从最后一次用钥匙的地方往回走一遍。把刚穿过的外套、裤袋、背包小隔层翻空，再看门边和放快递的位置。你最后一次确定拿着它，是进门还是出门时？"),
    (("拖延","不想写作业","作业写不下去"),"先选一道最容易开始的题，只给自己五分钟，把题目要求和第一步写下来。五分钟后再决定要不要继续。你现在卡在读题、找思路，还是事情太多排不出顺序？"),
    (("连不上wifi","连不上无线网","wifi连不上","无线网连不上"),"先看同一 Wi-Fi 下另一台设备能否上网。如果其他设备正常，在这台设备上关闭再打开 Wi-Fi，确认没有连到同名网络；如果全部断网，再检查路由器供电和网线。现在是哪种情况？"),
    (("手机空间不足","手机内存满","手机存储满"),"先打开手机设置里的存储空间，看占用最大的是视频、应用还是缓存。把重要照片备份并核对后，先清理下载目录和离线视频，聊天记录最后处理。你的手机是哪种系统？"),
]
def short_reply(text,limit=80):
    # Prefer complete sentences; use a clause boundary if the model rambles.
    text=re.sub(r"^\s*(?:星野梦美\s*[:：]|[\-*•] |\d+[.、] )","",text).strip()
    sentences=re.findall(r"[^。！？!?\n]+[。！？!?]?|[。！？!?]+",text)
    chosen=""
    for sentence in sentences[:2]:
        if len(chosen)+len(sentence)>limit:break
        chosen+=sentence.strip()
    if chosen:return chosen
    head=text[:limit]
    cut=max(head.rfind(c) for c in "，；、： ")
    return (head[:cut]+"。") if cut>=14 else head.rstrip("，。")+"…"

def local_model(question, history, notes, preference="", nickname=""):
    runner=MODEL_DIR/"llama-cli.exe"; model=MODEL_DIR/"model.gguf"
    if not runner.is_file() or not model.is_file():return ""
    def clean(s):return re.sub(r"<\|[^\n]{0,64}?\|>","",s)[:800]
    detailed=bool(re.search(r"详细|展开讲|展开说|具体步骤|分步解释",question) or
                  "详细" in preference and not re.search(r"简短|简单说|一句话|不要详细|别详细", question + preference))
    style="用户想听细节，按需要展开。" if detailed else "像和朋友发消息，通常只回一两句。直接接对方的话，不列清单，不重复欢迎词，不用总结和客套的结束语。"
    system=(ROLE+style+
            "认真回答最后一个问题，结合用户前面提供的条件。日常困难先给一个可行的小建议。"
            "缺少关键信息就只问一个具体问题；不理解就坦白并请对方举例。不要编造实时数据、引用或已经做过的事。"
            "天气与时间由程序专用工具查询；不能确定实时情况时请说明。不要自称能上网或替用户执行操作。")
    if notes:
        system+="\n可用天文资料（只使用相关部分）：\n"+"\n".join(n[2] for n in notes)
    examples = select_examples(question)
    if examples:
        system += "\n语气示例：\n" + "\n".join("示例访客："+q+"\n示例梦美："+a for q,a in examples)
    system += "\n当前对话资料中的称呼和偏好只描述这位客人。称呼为空表示尚未登记。历史回复若与人物设定或当前资料矛盾，以当前资料为准。\n"
    system += json.dumps({"解说员":"星野梦美","客人的称呼":clean(nickname),"客人的聊天偏好":clean(preference)},ensure_ascii=False)
    parts=[("system",system)]
    for q,a in history[-3:]:
        if mixes_speakers(a,nickname):
            continue
        parts.extend([("user",clean(q)),("assistant",clean(a))])
    parts.append(("user",clean(question)))
    prompt="".join("<|im_start|>"+role+"\n"+body+"<|im_end|>\n" for role,body in parts)+"<|im_start|>assistant\n"
    if not LOCK.acquire(timeout=30):return ""
    try:
        with tempfile.TemporaryDirectory(dir=MODEL_DIR) as temp:
            path=Path(temp)/"question.txt";path.write_text(prompt,encoding="utf-8")
            args=[str(runner),"-m",model.name,"-f",str(path.relative_to(MODEL_DIR)),"--no-escape","-no-cnv","--no-display-prompt","--simple-io",
                  "--special","-c","4096","-n","220" if detailed else "104","-t","6","--temp","0.55","--repeat-penalty","1.1"]
            process=subprocess.run(args,cwd=MODEL_DIR,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                   timeout=110,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            if process.returncode:return ""
            response=process.stdout.decode("utf-8","replace").replace("\r","").strip()
            response=re.split(r"<\|(?:im_end|endoftext|im_start)\|>|\[end of text\]",response)[0].strip()
            return response[:850] if detailed else short_reply(response) if response else ""
    except (OSError,subprocess.TimeoutExpired):return ""
    finally:LOCK.release()

def discuss(state,msg):
    q=msg.strip(" 。，！？?!").lower()
    if (not re.search(r"[\w\u3400-\u9fff]",q) or re.fullmatch(r"(.)\1{4,}",q)
            or re.search(r"asdf|qwerty|hjkl",q) or q in {"那个怎么办","它怎么弄","这个怎么弄","帮我弄一下","怎么办"} and not state.history):
        return "这句我没看明白。你是在问一件事，还是想聊聊刚发生的事？可以举个例子。"
    if re.search(r"(帮我查|告诉我|查询).*(银行卡余额|快递到哪|银行卡密码|我的成绩|我的余额)",q):
        return "我无法读取你的私人账户。可以到对应的官方应用里查看；如果你告诉我卡在哪一步，我可以帮你梳理操作。"
    if q in {"天文知识","天文知识库","天文目录","讲点天文知识"}:
        return "可以聊月亮、行星、黑洞，也可以聊怎么认星星。想从哪个开始？"
    casual={"在吗":"在呀。","在不在":"在呀。","在干嘛":"正好有空，陪你聊会儿。","好无聊":"要不聊点好玩的？你最近有没有迷上什么？","今天好开心":"听起来有好事！发生什么啦？","哈哈哈":"哈哈，什么事这么好笑？"}
    if q in casual:
        state.topic="chat";state.source="";return casual[q]
    if re.search(r"(今晚|今天|明晚|现在|今年|下次).*(哪颗星|流星雨|日食|月食|星空|看到.*星|看见.*星|观星)",q):
        return "具体能看见哪些天体，要结合观测地点、日期和当晚的星图。我这里没有实时星历。你可以在 Stellarium 里设置城市和时间查看；若想知道是否多云，可以直接问我当地天气。"
    notes=retrieve(q)
    if q in {"资料来源","出处","来源呢","有来源吗"} and state.source:
        return "上一条天文资料来自 NASA Science："+state.source
    if not notes and state.topic=="astro" and q.startswith(("它","那颗","那这个","那为什么","为什么会这样","也就是","所以呢","具体呢")):
        notes=retrieve(state.astro)
    if notes:
        from sky_notes import CARDS
        direct=any(q==k or q in {"什么是"+k,k+"是什么","讲讲"+k,"介绍一下"+k} for keys,_,_ in CARDS for k in keys.split())
        state.source=notes[0][3];state.topic="astro"
        if retrieve(q):state.astro=q
        if direct:return short_reply(notes[0][2],95)
    else:
        state.topic="chat";state.source=""
    for triggers,ans in TIPS:
        if any(t in q for t in triggers):return short_reply(ans)
    generated=local_model(msg,state.history,notes,getattr(state,"chat_preference",""),getattr(state,"nickname",""))
    if generated:return generated
    if notes:return "我能从资料里确认的是："+notes[0][2]+" 你想了解其中的哪一部分？"
    return "这句我暂时没能组织好回答。你可以告诉我发生了什么、想达到什么结果，或举一个具体例子，我们再试试。"

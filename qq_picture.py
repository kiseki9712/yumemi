from html import unescape
from urllib.parse import urljoin, urlsplit
import asyncio
import aiohttp
from vision import MAX_BYTES, VisionError, prepare

MEDIA = {"multimedia.nt.qq.com.cn", "multimedia.nt.qq.com"}

def is_picture(a):
    if not isinstance(a, dict):
        return False
    mime = str(a.get("content_type") or "").lower()
    return (mime.startswith("image/") or str(a.get("file_type")) == "1" or
            (mime in ("","application/octet-stream") and (bool(a.get("width") and a.get("height")) or
             str(a.get("filename") or "").lower().endswith((".png",".jpg",".jpeg",".webp",".bmp",".gif")))))

def media_url(value):
    url = unescape(str(value or "")).strip()
    if url.startswith("//"): url = "https:" + url
    elif "://" not in url: url = "https://" + url
    parsed = urlsplit(url)
    host = parsed.hostname or ""
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.port not in (None,443)
            or not (host in MEDIA or host in {"qpic.cn","qlogo.cn"} or host.endswith((".qpic.cn",".qlogo.cn")))):
        raise VisionError("这条消息里没有可以读取的 QQ 图片地址，请用群里的发图按钮再发一次。")
    return url, host

async def download(bot, attachment):
    url, host = media_url(attachment.get("url"))
    authenticated = False
    for _ in range(5):
        headers = {"Authorization": await bot.auth()} if authenticated and host in MEDIA else {}
        async with bot.http.get(url, headers=headers, allow_redirects=False,
                                timeout=aiohttp.ClientTimeout(total=15)) as response:
            if response.status in (301,302,303,307,308) and response.headers.get("Location"):
                url, host = media_url(urljoin(url,response.headers["Location"]))
                authenticated = False
                continue
            if response.status in (401,403) and host in MEDIA and not authenticated:
                authenticated = True
                continue
            if response.status != 200:
                break
            if (response.content_length or 0) > MAX_BYTES:
                raise VisionError("图片超过 12 MB 了。请缩小或裁剪后再发。")
            raw = bytearray()
            async for chunk in response.content.iter_chunked(64*1024):
                raw.extend(chunk)
                if len(raw)>MAX_BYTES:
                    raise VisionError("图片超过 12 MB 了。请缩小或裁剪后再发。")
            return await asyncio.to_thread(prepare, bytes(raw))
    raise VisionError("我没能从 QQ 取到这张图。请把图片和 @ 放在同一条消息里重新发送。")

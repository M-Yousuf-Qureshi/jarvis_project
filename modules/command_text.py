"""Conservative normalization shared by typed and spoken command routes."""
import re


def normalize_command(text: str) -> str:
    text = (text or "").strip().strip('"“”‘’').strip().lower()
    text = text.replace("’", "'")
    corrections = {"currcent": "current", "delet": "delete", "meesgae": "message",
                   "wathsap": "whatsapp", "yoyube": "youtube", "doeplay": "play",
                   "caopen": "open", "eamil": "email", "yotube": "youtube",
                   "perfrom": "perform", "summerise": "summarise", "artical": "article",
                   "througth": "through", "leptop": "laptop", "volumee": "volume", "specfication": "specification",
                   "perfom": "perform", "tranding": "trending",
                   "linkdein": "linkedin", "linkdin": "linkedin"}
    return re.sub(r"\b(?:" + "|".join(corrections) + r")\b",
                  lambda match: corrections[match.group()], text)

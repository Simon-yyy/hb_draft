"""Clean organization names shared by Markdown formatting and regeneration rules."""
import re


_ORG_ROLE_TAILS = (
    "提出并技术归口",
    "提出并归口",
    "负责组织起草",
    "组织制订",
    "组织起草",
    "负责起草并",
    "负责起草和",
    "负责起草",
    "共同起草",
    "提出并",
    "技术归口",
    "归口",
    "提出",
    "扩出",
)
_ORG_ROLE_GLUE = (
    "提出并负责日常管理，由",
    "提出并归口本标准",
    "提出并归本标准",
    "提出并归口",
    "提出并归",
    "负责起草，由",
    "负责起草，",
    "负责起草、",
    "参加起草",
    "负责起草",
    "提出并",
)
_ORG_GLUE_DROP = {"本标准", "本文件", "本部分"}


def strip_org_role_tail(name: str) -> str:
    """剥掉机构名尾部误吸入的职责套话，正文前言句不在此处理。"""
    if not name:
        return ""
    s = name.strip()
    changed = True
    while changed and s:
        changed = False
        s = s.strip(" \t，,。；;：:、")
        for tail in _ORG_ROLE_TAILS:
            if s.endswith(tail) and len(s) > len(tail):
                s = s[: -len(tail)]
                changed = True
                break
    return s.strip(" \t，,。；;：:、")


def clean_org_name(name: str) -> str:
    """去掉机构名单中的职责套话。句中套话两侧机构名用顿号接上，同名只留一个。"""
    if not name:
        return ""
    parts = [name.strip()]
    for glue in _ORG_ROLE_GLUE:
        nxt = []
        for part in parts:
            nxt.extend(part.split(glue) if glue in part else [part])
        parts = nxt
    cleaned = []
    seen = set()
    for part in parts:
        part = strip_org_role_tail(part)
        part = re.sub(r"^由", "", part).strip(" \t，,。；;：:、")
        if not part or part in _ORG_GLUE_DROP:
            continue
        if part not in seen:
            seen.add(part)
            cleaned.append(part)
    return "、".join(cleaned)

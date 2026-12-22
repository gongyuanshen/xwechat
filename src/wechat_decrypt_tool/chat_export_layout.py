"""Portable member paths shared by the chat writers and incremental publisher."""

import re
from typing import Literal, get_args

DirectoryLayout = Literal["by-type", "root-by-conversation", "by-conversation"]
DIRECTORY_LAYOUTS = get_args(DirectoryLayout)
TYPE_DIRECTORIES = frozenset({"images", "emojis", "videos", "video_thumbs", "files", "voices", "remote", "misc"})
_ROOT_DOCUMENT = re.compile(r"chat-[^/]+_[0-9a-f]{10}\.(?:html|json|txt|xlsx)")


def document_path(layout: DirectoryLayout | None, conversation: str, filename: str) -> str:
    stem = conversation.rsplit("/", 1)[-1]
    extension = filename.removeprefix("messages")
    if layout == "by-type":
        return f"texts/{stem}{extension}"
    if layout == "root-by-conversation":
        return f"chat-{stem}{extension}"
    return f"{conversation}/{filename}"


def media_path(layout: DirectoryLayout | None, conversation: str, kind: str, filename: str) -> str:
    if layout == "by-type":
        return f"{kind}/{filename}"
    if layout == "root-by-conversation":
        return f"media/{kind}/{conversation.rsplit('/', 1)[-1]}/{filename}"
    if layout == "by-conversation":
        return f"{conversation}/media/{kind}/{filename}"
    return f"media/{kind}/{filename}"


def is_flat_document(path: str) -> bool:
    return bool(_ROOT_DOCUMENT.fullmatch(path) or (
        path.startswith("texts/") and _ROOT_DOCUMENT.fullmatch(f"chat-{path[6:]}")
    ))


def is_type_media(path: str) -> bool:
    directory, separator, name = path.partition("/")
    return bool(directory in TYPE_DIRECTORIES and separator and name and "/" not in name)

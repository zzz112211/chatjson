
# chatjson2md_v8_6.py
import json, re, os, sys, argparse
from pathlib import Path
from datetime import datetime
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

CITE_TOKEN_RE = re.compile(r'cite[^]+')
PUA_CITE_BLOCK_RE = re.compile(r'\ue200(?:cite|filecite)\ue202(?P<body>.*?)\ue201', re.S)
BRACKET_CITE_RE = re.compile(r'[【\[](?P<num>\d+)(?:[†+](?P<label>L\d+(?:-L\d+)?|P\d+|S\d+))?(?:】|\)|\])')
INLINE_NUM_LABEL_RE = re.compile(r"〔\d+〕")  # 兜底：形如 〔1〕〔2〕 的数字标签
FILECITE_INLINE_RE = re.compile(r'filecite(?P<payload>[^]+)')
INTERNAL_DOWNLOAD_LINK_RE = re.compile(r'(?P<prefix>!?)\[(?P<label>[^\]]*)\]\((?P<url>[^)]+)\)')
INTERNAL_DOWNLOAD_PREFIXES = (
    "sandbox:/",
    "file:/",
    "file://",
    "attachment:/",
    "attachment://",
    "workspace:/",
    "workspace://",
)
# ===== 清理 PUA/行号引用（新增） =====
_PUA_FULL_BLOCK_RE = re.compile("\ue200.*?\ue201", re.S)   # U+E200 ... U+E201（完整引用块）
_PUA_TO_SEP_RE     = re.compile("\ue200.*?\ue202", re.S)   # 以 U+E200 起始、遇 U+E202 终止
_PUA_CHAR_RE       = re.compile("[\ue200\ue201\ue202]")    # 任意残留的 PUA 字符
_BRACKET_REF_RE    = re.compile(r"【\d+†L\d+(?:-L\d+)?】")  # 形如

def _find_code_fence_spans(text: str) -> List[Tuple[int, int]]:
    spans: List[Tuple[int, int]] = []
    if not text:
        return spans

    length = len(text)
    idx = 0
    stack: List[int] = []
    at_line_start = True

    while idx < length:
        if text.startswith("```", idx) and at_line_start:
            if stack:
                start = stack.pop()
                end = idx + 3
                while end < length and text[end] not in ("\n",):
                    end += 1
                if end < length and text[end] == "\n":
                    end += 1
                spans.append((start, end))
            else:
                stack.append(idx)
            idx += 3
            at_line_start = False
            continue

        ch = text[idx]
        if ch == "\n":
            at_line_start = True
            idx += 1
            continue
        if ch == "\\" and (idx + 1) < length and text[idx + 1] == "n":
            at_line_start = True
            idx += 2
            continue

        at_line_start = False
        idx += 1

    if stack:
        spans.append((stack.pop(), length))

    return spans


def clean_text_outside_code_fences(text: str, transform: Callable[[str], str]) -> str:
    """Apply *transform* to regions that are not fenced code blocks.

    >>> clean_text_outside_code_fences('alpha\n```\ncode\n```\nbeta', lambda s: s.upper())
    'ALPHA\n```\ncode\n```\nBETA'
    """

    if not isinstance(text, str):
        return ""

    spans = _find_code_fence_spans(text)
    if not spans:
        return transform(text)

    out: List[str] = []
    last = 0
    for start, end in spans:
        if start > last:
            out.append(transform(text[last:start]))
        out.append(text[start:end])
        last = end
    if last < len(text):
        out.append(transform(text[last:]))
    return "".join(out)

def strip_internal_marks(s: str) -> str:
    if not s:
        return s
    s = _PUA_FULL_BLOCK_RE.sub("", s)  # 先清整块（U+E200 ... U+E201）
    s = _PUA_TO_SEP_RE.sub("", s)      # 再清以 U+E200 开头、以 U+E202 结尾的剩余片段
    s = _PUA_CHAR_RE.sub("", s)        # 清理任何残留的 PUA 字符
    s = _BRACKET_REF_RE.sub("", s)     # 去掉【数字†Lxxx-Lyyy】行号引用
    return s

def clean_text_basic(s: str) -> str:
    if not isinstance(s, str):
        return ""
    s = s.replace("\r\n","\n").replace("\r","\n")

    def _transform(segment: str) -> str:
        seg = segment.replace("\\n", "\n")
        for ch in ("\u200b","\u200c","\u200d","\ufeff","\u2028","\u2029"):
            seg = seg.replace(ch, " ")
        return seg

    return clean_text_outside_code_fences(s, _transform)


def _normalize_ref_token(token: str) -> str:
    if not token:
        return ""
    token = token.strip()
    if not token:
        return ""
    return token.strip("\ue200\ue201")


def _build_ref_id(ref: Dict[str, Any]) -> str:
    if not isinstance(ref, dict):
        return ""
    turn = ref.get("turn_index")
    idx = ref.get("ref_index")
    rtype = ref.get("ref_type") or ref.get("type")
    if turn is None or idx is None or rtype is None:
        return ""
    return f"turn{turn}{rtype}{idx}"


def collect_reference_ids(meta: Dict[str, Any]):
    """Return a set of reference ID tokens extracted from metadata."""
    ids = set()
    if not isinstance(meta, dict):
        return ids

    def add(token: str):
        token = _normalize_ref_token(token)
        if token:
            ids.add(token)

    for ref in meta.get("content_references") or []:
        matched = ref.get("matched_text")
        if isinstance(matched, str):
            for seg in matched.split("\ue202"):
                add(seg)
        for item in ref.get("items") or []:
            if isinstance(item, dict):
                for r in item.get("refs") or []:
                    add(_build_ref_id(r))
                for sw in item.get("supporting_websites") or []:
                    if isinstance(sw, dict):
                        for r in sw.get("refs") or []:
                            add(_build_ref_id(r))
    for group in meta.get("search_result_groups") or []:
        if not isinstance(group, dict):
            continue
        for entry in group.get("entries") or []:
            if not isinstance(entry, dict):
                continue
            add(_build_ref_id(entry.get("ref_id")))
    return ids


def _split_filecite_payload(payload: str):
    return [seg for seg in (payload or "").split("") if seg]


def _iter_filecite_tokens(text: str):
    if not isinstance(text, str) or "filecite" not in text:
        return []
    tokens = []
    for m in FILECITE_INLINE_RE.finditer(text):
        tokens.extend(_split_filecite_payload(m.group("payload")))
    return tokens


def collect_file_reference_names(meta: Dict[str, Any]) -> Dict[str, str]:
    """Collect mapping of filecite tokens to display names from metadata."""
    mapping: Dict[str, str] = {}
    if not isinstance(meta, dict):
        return mapping

    def record(token: str, name: str, fallback: str = ""):
        token = _normalize_ref_token(token)
        if not token or token in mapping:
            return
        display = (name or "").strip() or (fallback or token)
        mapping[token] = display

    for ref in meta.get("content_references") or []:
        if not isinstance(ref, dict):
            continue
        matched = ref.get("matched_text")
        tokens = _iter_filecite_tokens(matched)
        if not tokens:
            continue
        name = ref.get("name") or ref.get("title") or ref.get("display_name")
        fallback = ref.get("id") or ""
        for tok in tokens:
            record(tok, name, fallback)
    return mapping


def replace_filecite_tokens(body: str, name_map: Dict[str, str]) -> str:
    """Replace embedded filecite tokens with human-friendly attachment names."""
    if not body:
        return body

    def repl(match):
        payload = match.group("payload")
        tokens = _split_filecite_payload(payload)
        displays = []
        for raw in tokens:
            token = _normalize_ref_token(raw)
            displays.append(name_map.get(token) or token)
        if not displays:
            return ""
        if len(displays) == 1:
            return f"〔附件：{displays[0]}〕"
        return f"〔附件：{' / '.join(displays)}〕"

    return clean_text_outside_code_fences(body, lambda segment: FILECITE_INLINE_RE.sub(repl, segment))


def _iter_attachment_entries(container: Any) -> Iterable[Any]:
    if isinstance(container, list):
        return container
    if isinstance(container, dict):
        return list(container.values())
    if container:
        return [container]
    return []


def _collect_named_attachment_entries(
    meta: Optional[Dict[str, Any]],
    raw: Optional[Dict[str, Any]] = None,
) -> Tuple[List[str], Set[str]]:
    names: List[str] = []
    seen_names: Set[str] = set()
    seen_assets: Set[str] = set()

    candidates: List[Any] = []
    if isinstance(meta, dict):
        candidates.extend(_iter_attachment_entries(meta.get("attachments")))
        extra = meta.get("extra")
        if isinstance(extra, dict):
            candidates.extend(_iter_attachment_entries(extra.get("attachments")))
    if isinstance(raw, dict):
        candidates.extend(_iter_attachment_entries(raw.get("attachments")))
        raw_meta = raw.get("metadata")
        if isinstance(raw_meta, dict) and raw_meta is not meta:
            candidates.extend(_iter_attachment_entries(raw_meta.get("attachments")))

    def add_name(candidate: Optional[str]):
        if not isinstance(candidate, str):
            return
        name = candidate.strip()
        if not name or name in seen_names:
            return
        seen_names.add(name)
        names.append(name)

    def record_asset_pointer(value: Any):
        if not value:
            return
        if isinstance(value, str):
            seen_assets.add(value)
        elif isinstance(value, (list, tuple, set)):
            for item in value:
                if isinstance(item, str):
                    seen_assets.add(item)

    for item in candidates:
        if isinstance(item, dict):
            record_asset_pointer(item.get("asset_pointer") or item.get("asset_id"))
            for key in ("name", "filename", "file_name", "display_name", "title"):
                val = item.get(key)
                if isinstance(val, str) and val.strip():
                    add_name(val)
                    break
        elif isinstance(item, str):
            add_name(item)

    return names, seen_assets


@dataclass
class AttachmentSummary:
    names: List[str] = field(default_factory=list)
    image_count: int = 0

    def has_any(self) -> bool:
        return bool(self.names) or self.image_count > 0


def summarize_user_attachments(
    meta: Optional[Dict[str, Any]],
    raw: Optional[Dict[str, Any]] = None,
) -> AttachmentSummary:
    names, seen_assets = _collect_named_attachment_entries(meta, raw)
    names_copy = list(names)
    image_count = 0

    def handle_image_part(part: Dict[str, Any]):
        nonlocal image_count
        asset_pointer = part.get("asset_pointer")
        metadata = part.get("metadata") if isinstance(part.get("metadata"), dict) else {}
        display_name: Optional[str] = None
        for key in ("display_name", "title", "file_name", "filename", "name"):
            val = part.get(key)
            if isinstance(val, str) and val.strip():
                display_name = val.strip()
                break
            if isinstance(metadata, dict) and key in metadata:
                meta_val = metadata.get(key)
                if isinstance(meta_val, str) and meta_val.strip():
                    display_name = meta_val.strip()
                    break
        if not display_name and isinstance(metadata, dict):
            link_val = metadata.get("asset_pointer_link")
            if isinstance(link_val, str) and link_val.strip():
                display_name = link_val.strip()

        if display_name:
            if display_name not in names_copy:
                names_copy.append(display_name)
            if asset_pointer:
                seen_assets.add(asset_pointer)
            return

        if asset_pointer and asset_pointer in seen_assets:
            return
        if asset_pointer:
            seen_assets.add(asset_pointer)
        image_count += 1

    if isinstance(raw, dict):
        content = raw.get("content")
        if isinstance(content, dict) and content.get("content_type") == "multimodal_text":
            for part in content.get("parts") or []:
                if isinstance(part, dict) and part.get("content_type") == "image_asset_pointer":
                    handle_image_part(part)

    return AttachmentSummary(names=names_copy, image_count=image_count)


def collect_attachment_names(meta: Optional[Dict[str, Any]], raw: Optional[Dict[str, Any]] = None) -> List[str]:
    """Collect attachment display names from metadata/raw message payloads."""
    summary = summarize_user_attachments(meta, raw)
    return summary.names


def format_user_attachment_note(names: Iterable[str], image_count: int = 0) -> str:
    normalized = [str(name).strip() for name in names if str(name).strip()]
    normalized = list(dict.fromkeys(normalized))
    entries: List[str] = normalized[:]
    if image_count:
        entries.append(f"{image_count} 张图片" if image_count > 1 else "1 张图片")
    if not entries:
        return ""
    return f"（用户上传：{', '.join(entries)}）"


def normalize_embed_hint_options(embed_hint: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    opts = {
        "enabled": True,
        "mode": "folded-branches",
        "metric": "chars",
    }
    if isinstance(embed_hint, dict):
        if "enabled" in embed_hint:
            opts["enabled"] = bool(embed_hint["enabled"])
        mode = embed_hint.get("mode")
        if isinstance(mode, str) and mode in {"mainline", "folded-branches", "flattened", "dual"}:
            opts["mode"] = mode
        metric = embed_hint.get("metric")
        if isinstance(metric, str) and metric in {"messages", "chars"}:
            opts["metric"] = metric
    return opts


def compute_display_flags(messages: List[Dict[str, Any]], tool_images_by_idx: Dict[int, Any],
                          skip_assistant_idx: set, mainline_only: bool, main_ids: set,
                          allow_empty_assistant: bool = False,
                          force_display_assistant_idx: Optional[Set[int]] = None) -> List[bool]:
    flags: List[bool] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        text = (msg.get("text") or "").strip()
        has_user_attachments = False
        if role == "user":
            has_user_attachments = summarize_user_attachments(
                msg.get("meta"),
                msg.get("raw"),
            ).has_any()
        if role == "assistant" and idx in skip_assistant_idx:
            flags.append(False)
            continue
        if role not in ("user", "assistant") and not (role == "tool" and idx in tool_images_by_idx):
            flags.append(False)
            continue
        if role in ("user", "assistant"):
            if role == "assistant":
                allow_empty = allow_empty_assistant or (
                    force_display_assistant_idx is not None and idx in force_display_assistant_idx
                )
                if not text and not (idx in tool_images_by_idx) and not allow_empty:
                    flags.append(False)
                    continue
            else:
                if not text and not has_user_attachments:
                    flags.append(False)
                    continue
        if mainline_only:
            mid = msg.get("id")
            if role in ("user", "assistant") and (mid is None or mid not in main_ids):
                flags.append(False)
                continue
        flags.append(True)
    return flags


def find_chain_of_thought_assistants(messages: List[Dict[str, Any]],
                                     display_flags: List[bool]) -> Set[int]:
    """Return indices of assistant messages that are *not* the last reply before the next user.

    The input ``display_flags`` should reflect which user/assistant messages would be rendered
    under the current visibility settings. Any assistant entries flagged ``True`` will be
    considered part of the current dialogue segment. Whenever a new user message appears, the
    existing assistant block is flushed and all but its final member are marked as belonging to
    the visible chain-of-thought sequence.
    """

    cot_indices: Set[int] = set()
    block: List[int] = []

    for idx, msg in enumerate(messages):
        role = msg.get("role")
        if role == "user":
            if len(block) > 1:
                cot_indices.update(block[:-1])
            block.clear()
            continue
        if role != "assistant":
            continue
        if idx >= len(display_flags) or not display_flags[idx]:
            continue
        block.append(idx)

    if len(block) > 1:
        cot_indices.update(block[:-1])

    return cot_indices


def _convert_cot_heading_line(line: str) -> str:
    """Demote a heading line to level 3 while stripping the leading ``#`` run."""

    content = line.lstrip("#")
    # Preserve the original spacing between the ``#`` prefix and the text body.
    if content:
        if not content.startswith(" "):
            content = " " + content.lstrip()
    return "###" + content


def _wrap_text_block(lines: List[str]) -> str:
    """Wrap ``lines`` in a ```text fenced block preserving blank lines."""

    text = "\n".join(lines)
    return f"```text\n{text}\n```\n"


def apply_cot_body_formatting(body: str) -> str:
    """Apply the Chain-of-Thought markdown constraints to *body*."""

    if not body:
        return _wrap_text_block([""])

    lines = body.split("\n")
    first_hash_idx = None
    for idx, line in enumerate(lines):
        if line.startswith("#"):
            first_hash_idx = idx
            break

    if first_hash_idx is None:
        return _wrap_text_block(lines)

    heading_end = first_hash_idx
    while heading_end < len(lines) and lines[heading_end].startswith("#"):
        heading_end += 1

    parts: List[str] = []

    before = lines[:first_hash_idx]
    if before:
        parts.append(_wrap_text_block(before))

    heading_lines = lines[first_hash_idx:heading_end]
    if heading_lines:
        converted = [
            _convert_cot_heading_line(line)
            for line in heading_lines
        ]
        parts.append("\n".join(converted) + "\n")

    after = lines[heading_end:]
    if after:
        parts.append(_wrap_text_block(after))

    return "".join(parts)


def _find_display_mainline_ancestor(idx: int, messages: List[Dict[str, Any]], id_to_index: Dict[str, int],
                                    display_infos: List[Dict[str, Any]], main_ids: set) -> Optional[int]:
    guard = 0
    cur = idx
    while guard < len(messages):
        parent_id = messages[cur].get("parent")
        if not parent_id:
            return None
        pidx = id_to_index.get(parent_id)
        if pidx is None:
            return None
        info = display_infos[pidx]
        if info.get("display") and info.get("is_mainline"):
            return pidx
        cur = pidx
        guard += 1
    return None


def _find_branch_head(idx: int, anchor_idx: Optional[int], messages: List[Dict[str, Any]],
                      id_to_index: Dict[str, int], display_infos: List[Dict[str, Any]], main_ids: set) -> int:
    guard = 0
    cur = idx
    head = idx
    while guard < len(messages):
        parent_id = messages[cur].get("parent")
        if not parent_id:
            return head
        pidx = id_to_index.get(parent_id)
        if pidx is None:
            return head
        pinfo = display_infos[pidx]
        if anchor_idx is not None and pidx == anchor_idx:
            return head
        if pinfo.get("is_mainline"):
            return head
        head = pidx
        cur = pidx
        guard += 1
    return head


def compute_embed_hint_context(messages: List[Dict[str, Any]], display_flags: List[bool], main_ids: set,
                               metric: str) -> Dict[str, Any]:
    n = len(messages)
    id_to_index = {}
    for idx, msg in enumerate(messages):
        mid = msg.get("id")
        if mid:
            id_to_index[mid] = idx

    infos: List[Dict[str, Any]] = []
    for idx, msg in enumerate(messages):
        role = msg.get("role")
        is_user_assistant = role in ("user", "assistant")
        display = bool(display_flags[idx] if idx < len(display_flags) else False) and is_user_assistant
        raw_text = clean_text_basic(msg.get("text") or "")
        text_len = len(raw_text)
        if display:
            metric_value = 1.0 if metric == "messages" else float(text_len)
        else:
            metric_value = 0.0
        is_mainline = True if not main_ids else (msg.get("id") in main_ids)
        info = {
            "display": display,
            "is_mainline": is_mainline and display,
            "metric_value": metric_value,
            "text_len": text_len,
            "render_length": text_len,
            "role": role,
            "anchor_idx": None,
            "branch_id": None,
        }
        infos.append(info)

    # Prefix sums (global)
    global_prefix = {}
    global_cum = 0.0
    for idx in range(n):
        info = infos[idx]
        if not info["display"]:
            continue
        global_prefix[idx] = global_cum
        global_cum += info["metric_value"]

    # Mainline prefix and end value
    mainline_prefix = {}
    mainline_end = {}
    mainline_cum = 0.0
    for idx in range(n):
        info = infos[idx]
        if not info["display"] or not info["is_mainline"]:
            continue
        mainline_prefix[idx] = mainline_cum
        mainline_cum += info["metric_value"]
        mainline_end[idx] = mainline_cum

    # Branch metadata
    branch_prefix = {}
    branch_totals: Dict[Any, float] = {}
    for idx in range(n):
        info = infos[idx]
        if not info["display"] or info["is_mainline"]:
            continue
        anchor_idx = _find_display_mainline_ancestor(idx, messages, id_to_index, infos, main_ids)
        info["anchor_idx"] = anchor_idx
        head_idx = _find_branch_head(idx, anchor_idx, messages, id_to_index, infos, main_ids)
        head_msg = messages[head_idx] if 0 <= head_idx < n else {}
        head_key = head_msg.get("id") or f"idx:{head_idx}"
        branch_key = (anchor_idx, head_key)
        info["branch_id"] = branch_key
        prefix_val = branch_totals.get(branch_key, 0.0)
        branch_prefix[idx] = prefix_val
        branch_totals[branch_key] = prefix_val + info["metric_value"]

    anchor_main_values: Dict[int, float] = {}
    for idx in range(n):
        info = infos[idx]
        if not info["display"] or info["is_mainline"]:
            continue
        anchor_idx = info.get("anchor_idx")
        if anchor_idx is None:
            continue
        anchor_end = mainline_end.get(anchor_idx)
        if anchor_end is not None:
            anchor_main_values[idx] = anchor_end

    return {
        "messages": infos,
        "global_prefix": global_prefix,
        "global_total": global_cum,
        "mainline_prefix": mainline_prefix,
        "mainline_end": mainline_end,
        "mainline_total": mainline_cum,
        "branch_prefix": branch_prefix,
        "branch_totals": branch_totals,
        "anchor_main_values": anchor_main_values,
        "metric": metric,
    }


def _compute_offset_value(info: Dict[str, Any], char_offset: int) -> float:
    metric_value = float(info.get("metric_value") or 0.0)
    if metric_value <= 0:
        return 0.0
    base_len = info.get("render_length")
    if not isinstance(base_len, int) or base_len <= 0:
        base_len = info.get("text_len") or 0
    if not isinstance(base_len, int) or base_len <= 0:
        return 0.0
    offset = max(0, min(char_offset, base_len))
    if base_len == 0:
        return 0.0
    return metric_value * (offset / base_len)


def calculate_embed_hint(embed_ctx: Dict[str, Any], msg_idx: int, char_offset: int) -> Dict[str, Optional[float]]:
    infos = embed_ctx.get("messages") or []
    if not (0 <= msg_idx < len(infos)):
        return {"mainline_pct": None, "branch_pct": None, "flattened_pct": None}
    info = infos[msg_idx]
    if not info.get("display"):
        return {"mainline_pct": None, "branch_pct": None, "flattened_pct": None}

    offset_value = _compute_offset_value(info, char_offset)

    mainline_total = float(embed_ctx.get("mainline_total") or 0.0)
    mainline_pct = None
    if info.get("is_mainline"):
        prefix = float(embed_ctx.get("mainline_prefix", {}).get(msg_idx, 0.0))
        if mainline_total > 0:
            mainline_pct = (prefix + offset_value) / mainline_total * 100
    else:
        anchor_val = embed_ctx.get("anchor_main_values", {}).get(msg_idx)
        if anchor_val is not None and mainline_total > 0:
            mainline_pct = anchor_val / mainline_total * 100

    branch_pct = None
    branch_id = info.get("branch_id")
    if branch_id is not None:
        branch_total = float(embed_ctx.get("branch_totals", {}).get(branch_id) or 0.0)
        if branch_total > 0:
            branch_prefix = float(embed_ctx.get("branch_prefix", {}).get(msg_idx, 0.0))
            branch_pct = (branch_prefix + offset_value) / branch_total * 100

    global_total = float(embed_ctx.get("global_total") or 0.0)
    flattened_pct = None
    if global_total > 0:
        global_prefix = float(embed_ctx.get("global_prefix", {}).get(msg_idx, 0.0))
        flattened_pct = (global_prefix + offset_value) / global_total * 100

    return {
        "mainline_pct": mainline_pct,
        "branch_pct": branch_pct,
        "flattened_pct": flattened_pct,
    }


def _format_percent(value: Optional[float]) -> Optional[str]:
    if value is None:
        return None
    try:
        val = max(0.0, min(100.0, float(value)))
    except Exception:
        return None
    text = f"{val:.1f}"
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def format_embed_hint_text(hints: Dict[str, Optional[float]], mode: str) -> str:
    main_pct = _format_percent(hints.get("mainline_pct"))
    branch_pct = _format_percent(hints.get("branch_pct"))
    flat_pct = _format_percent(hints.get("flattened_pct"))

    location: Optional[str] = None

    if mode == "mainline":
        if main_pct:
            location = f"位置≈ {main_pct}%"
    elif mode == "folded-branches":
        if main_pct and branch_pct:
            location = f"位置≈ {main_pct}%（分支内 {branch_pct}%）"
        elif main_pct:
            location = f"位置≈ {main_pct}%"
        elif branch_pct:
            location = f"分支内位置≈ {branch_pct}%"
    elif mode == "flattened":
        if flat_pct:
            location = f"位置≈ {flat_pct}%（展开序列）"
    elif mode == "dual":
        segments: List[str] = []
        if main_pct:
            part = f"主线 {main_pct}%"
            if branch_pct:
                part += f"（分支 {branch_pct}%）"
            segments.append(part)
        if flat_pct:
            segments.append(f"展开 {flat_pct}%")
        if segments:
            location = "位置≈ " + " / ".join(segments)
    if location is None:
        if main_pct:
            location = f"位置≈ {main_pct}%"
        elif branch_pct:
            location = f"分支内位置≈ {branch_pct}%"
        elif flat_pct:
            location = f"位置≈ {flat_pct}%"
    if location is None:
        location = "位置≈ ?"

    return f"（内部链接，不可直接访问 · {location}）"


def _ensure_normalized_embed_opts(embed_opts: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if isinstance(embed_opts, dict) and {"enabled", "mode", "metric"}.issubset(embed_opts.keys()):
        return embed_opts  # Already normalized
    return normalize_embed_hint_options(embed_opts)


def build_embed_hint_text(message_index: Optional[int], char_offset: int, embed_opts: Optional[Dict[str, Any]],
                          embed_ctx: Optional[Dict[str, Any]]) -> str:
    opts = _ensure_normalized_embed_opts(embed_opts)
    if not opts.get("enabled", True):
        return ""
    hints = {"mainline_pct": None, "branch_pct": None, "flattened_pct": None}
    if embed_ctx is not None and message_index is not None:
        hints = calculate_embed_hint(embed_ctx, message_index, char_offset)
    return format_embed_hint_text(hints, opts.get("mode", "folded-branches"))


def resolve_tool_anchor_index(tool_idx: int, messages: List[Dict[str, Any]], embed_ctx: Optional[Dict[str, Any]],
                              id_lookup: Optional[Dict[str, int]] = None) -> Optional[int]:
    if embed_ctx is None:
        return None
    infos = embed_ctx.get("messages") or []
    if not infos or not (0 <= tool_idx < len(messages)):
        return None

    if id_lookup is None:
        id_lookup = {m.get("id"): idx for idx, m in enumerate(messages) if m.get("id")}

    tool_msg = messages[tool_idx]
    parent_id = tool_msg.get("parent")
    if parent_id:
        parent_idx = id_lookup.get(parent_id)
        if parent_idx is not None and parent_idx < len(infos):
            if infos[parent_idx].get("display") and messages[parent_idx].get("role") in ("assistant", "user"):
                return parent_idx

    for j in range(tool_idx - 1, -1, -1):
        if j >= len(infos):
            continue
        if infos[j].get("display") and messages[j].get("role") in ("assistant", "user"):
            return j

    for j in range(tool_idx + 1, len(messages)):
        if j >= len(infos):
            continue
        if infos[j].get("display") and messages[j].get("role") in ("assistant", "user"):
            return j

    return None


def get_message_render_length(embed_ctx: Optional[Dict[str, Any]], msg_idx: Optional[int]) -> int:
    if embed_ctx is None or msg_idx is None:
        return 0
    infos = embed_ctx.get("messages") or []
    if not (0 <= msg_idx < len(infos)):
        return 0
    info = infos[msg_idx]
    val = info.get("render_length")
    if isinstance(val, int) and val >= 0:
        return val
    val = info.get("text_len")
    if isinstance(val, int) and val >= 0:
        return val
    return 0


def annotate_internal_download_links(body: str, *, message_index: Optional[int] = None,
                                     embed_opts: Optional[Dict[str, Any]] = None,
                                     embed_ctx: Optional[Dict[str, Any]] = None) -> str:
    """Append warnings (and optional position hints) after internal download links."""
    if not body:
        return body

    opts = _ensure_normalized_embed_opts(embed_opts)

    def repl(match):
        raw_url = (match.group("url") or "").strip()
        url = raw_url.split()[0] if raw_url else ""
        low = url.lower()
        if any(low.startswith(prefix) for prefix in INTERNAL_DOWNLOAD_PREFIXES):
            hint_text = build_embed_hint_text(message_index, match.start(), opts, embed_ctx)
            return match.group(0) + hint_text
        return match.group(0)

    return clean_text_outside_code_fences(body, lambda segment: INTERNAL_DOWNLOAD_LINK_RE.sub(repl, segment))


def strip_reference_marks(body: str, known_ids: set, cite_count: int) -> str:
    """Remove residual citation tokens tied to known reference IDs.

    Parameters
    ----------
    body: str
        Text block to clean.
    known_ids: set
        Reference identifiers that we have matched via metadata. Only
        tokens mentioning these identifiers are removed.
    cite_count: int
        Number of citation groups rendered for this message. Inline
        numeric labels within this range will be cleared.
    """
    if not body:
        return body

    known_ids = set(known_ids or [])
    cite_count = max(0, int(cite_count or 0))

    def has_known(tokens: Iterable[str]) -> bool:
        return any(t in known_ids for t in tokens)

    def _clean_segment(segment: str) -> str:
        if not segment:
            return segment

        seg = segment

        if known_ids:
            def strip_pua(match: re.Match[str]) -> str:
                inner = match.group("body") or ""
                tokens = [_normalize_ref_token(piece) for piece in inner.split("")]
                tokens = [t for t in tokens if t]
                if tokens and has_known(tokens):
                    return ""
                return match.group(0)

            seg = PUA_CITE_BLOCK_RE.sub(strip_pua, seg)

            def strip_inline(match: re.Match[str]) -> str:
                raw = match.group(0)
                inner = raw[len("cite"):-1]
                tokens = [piece for piece in inner.split("") if piece]
                if tokens and has_known(tokens):
                    return ""
                return raw

            seg = CITE_TOKEN_RE.sub(strip_inline, seg)

        if cite_count:
            def strip_bracket(match: re.Match[str]) -> str:
                num = match.group("num")
                if num:
                    try:
                        if 1 <= int(num) <= cite_count:
                            return ""
                    except Exception:
                        pass
                return match.group(0)

            seg = BRACKET_CITE_RE.sub(strip_bracket, seg)

            def strip_inline_label(match: re.Match[str]) -> str:
                token = match.group(0)
                try:
                    if 1 <= int(token.strip("〔〕")) <= cite_count:
                        return ""
                except Exception:
                    pass
                return token

            seg = INLINE_NUM_LABEL_RE.sub(strip_inline_label, seg)

        return seg

    return clean_text_outside_code_fences(body, _clean_segment)


def flatten_mapping(data: Dict[str, Any]):
    mapping = data.get("mapping") or {}
    out=[]
    for node_id, node in mapping.items():
        msg = node.get("message")
        if not msg: 
            continue
        author = (msg.get("author") or {})
        role = author.get("role")
        name = author.get("name")
        content = msg.get("content") or {}
        ctype = content.get("content_type")
        parts = content.get("parts")
        text=None; code=None; multimodal=None
        if ctype == "text":
            text = "\n".join(parts or [])
        elif ctype == "code":
            code = content.get("text") or ""
        elif ctype == "multimodal_text":
            multimodal = parts or []
            text_lines = [p for p in multimodal if isinstance(p, str) and p]
            if text_lines:
                text = "\n".join(text_lines)
        else:
            if isinstance(parts, list):
                text = "\n".join(parts)
        t = msg.get("create_time")
        t = float(t) if isinstance(t, (int,float)) else None
        out.append({
            "node_id": node_id,
            "id": msg.get("id"),
            "role": role,
            "name": name,
            "ctype": ctype,
            "text": text,
            "code": code,
            "multimodal": multimodal,
            "thoughts": content.get("thoughts") if ctype == "thoughts" else None,
            "meta": msg.get("metadata") or {},
            "time": t,
            "parent": node.get("parent"),
            "children": node.get("children") or [],
            "raw": msg
        })
    by_id = {m.get("id"): m for m in out if m.get("id")}
    effective_time_cache: Dict[str, float] = {}

    def _base_time(msg: Dict[str, Any]) -> float:
        t = msg.get("time")
        return float(t) if isinstance(t, (int, float)) else -9e18

    sys.setrecursionlimit(max(1000, len(by_id) * 5))

    def _compute_effective_time(mid: str, depth: int = 0) -> float:
        if mid in effective_time_cache:
            return effective_time_cache[mid]
        if depth > len(by_id) + 5:
            val = _base_time(by_id.get(mid, {}))
            effective_time_cache[mid] = val
            return val
        msg = by_id.get(mid)
        if not msg:
            val = -9e18
            effective_time_cache[mid] = val
            return val
        val = _base_time(msg)
        parent_id = msg.get("parent")
        if parent_id and parent_id in by_id:
            parent_val = _compute_effective_time(parent_id, depth + 1)
            if val <= parent_val:
                val = parent_val + 1e-6
        effective_time_cache[mid] = val
        return val

    for msg in out:
        mid = msg.get("id")
        if mid:
            msg["_order_time"] = _compute_effective_time(mid)
        else:
            msg["_order_time"] = _base_time(msg)

    out.sort(key=lambda m: (m.get("_order_time", -9e18), m["node_id"]))

    for msg in out:
        msg.pop("_order_time", None)
    return out

def extract_search_queries_from_code(code_text):
    """
    兼容多种形态的“代码型”消息载荷：
    - code_text: 可能是 JSON 字符串、普通字符串（非 JSON）、或已经是 dict/list（保险兜底）
    提取 keys: search_query / image_query / product_query 下的 q 字段；
    也兼容这些键直接是列表[str|dict] 或单个字符串。
    """
    if code_text is None:
        return []
    payload = code_text

    # 若传入是字符串，尝试把它当 JSON 解析；解析失败则视为普通文本，直接返回空（不报错）
    if isinstance(payload, str):
        s = payload.strip()
        try:
            payload = json.loads(s)
        except Exception:
            return []

    # 若已经是列表：尽量从其中收集字符串项或带 q 的对象
    if isinstance(payload, list):
        qs = []
        for item in payload:
            if isinstance(item, (str, int, float)):
                q = str(item).strip()
                if q:
                    qs.append(q)
            elif isinstance(item, dict) and 'q' in item:
                q = str(item.get('q') or '').strip()
                if q:
                    qs.append(q)
        return list(dict.fromkeys(qs))

    # 若是字典：读取常见键
    if isinstance(payload, dict):
        qs = []
        for key in ("search_query","image_query","product_query","queries","search_queries","search_model_queries","query"):
            if key not in payload:
                continue
            arr = payload.get(key)
            if isinstance(arr, list):
                for q in arr:
                    if isinstance(q, dict) and 'q' in q:
                        s = str(q.get('q') or '').strip()
                        if s:
                            qs.append(s)
                    elif isinstance(q, (str, int, float)):
                        s = str(q).strip()
                        if s:
                            qs.append(s)
            elif isinstance(arr, dict):
                if 'q' in arr:
                    s = str(arr.get('q') or '').strip()
                    if s:
                        qs.append(s)
            elif isinstance(arr, (str, int, float)):
                s = str(arr).strip()
                if s:
                    qs.append(s)
        # 去重并保持顺序
        return list(dict.fromkeys(qs))

    # 其它类型：不支持
    return []

def collect_tool_links(meta: Dict[str, Any]):
    srg = meta.get("search_result_groups") or []
    items=[]
    for g in srg:
        domain = g.get("domain") or ""
        for e in g.get("entries") or []:
            url = e.get("url")
            if not url: continue
            title = (e.get("title") or "").strip() or url
            items.append((title,url,domain))
    seen=set(); out=[]
    for t,u,d in items:
        if u in seen: 
            continue
        seen.add(u); out.append((t,u,d))
    return out


def format_search_result_groups(grouped_entries: List[Tuple[int, Iterable[Tuple[str, str, str]]]]) -> str:
    """Format grouped search results with counts for each message."""

    blocks: List[str] = []
    for seq_no, entries in grouped_entries:
        seen: Set[str] = set()
        lines: List[str] = []
        for title, url, domain in entries:
            if not url or url in seen:
                continue
            seen.add(url)
            label = title or url
            suffix = f" — {domain}" if domain else ""
            lines.append(f"[{label}]({url}){suffix}")
        if not lines:
            continue
        count = len(lines)
        header_left = f"第 {seq_no} 条信息"
        header_right = f"{count} Link"
        header_line = f"{header_left}{' ' * 5}{header_right}"
        block = "\n".join([header_line, *lines])
        blocks.append(block)

    if not blocks:
        return ""
    return "\n\n".join(blocks) + "\n"


def extract_citation_groups(meta: Dict[str,Any]):
    """Collect citation URL groups for an assistant message.
    Supports two schemas:
    - content_references: {start_idx, safe_urls, items[].url, items[].supporting_websites[].url}
    - citations: list of {start_ix, end_ix, metadata: {url, extra: {start_line_num,end_line_num}}}
    Returns: sorted list of {"start_idx": int|None, "urls": [str, ...]}
    """
    if not isinstance(meta, dict):
        return []
    groups=[]

    cites = meta.get("citations") or []
    if isinstance(cites, list) and cites:
        for c in cites:
            if not isinstance(c, dict):
                continue
            sidx = c.get("start_ix") if isinstance(c.get("start_ix"), (int,float)) else c.get("start_idx")
            md = c.get("metadata") or {}
            url = None
            if isinstance(md, dict):
                url = md.get("url") or md.get("source_url") or md.get("permalink")
            if not url:
                url = c.get("url")
            if url:
                groups.append({"start_idx": sidx, "urls": [url]})
        groups.sort(key=lambda g: (g.get("start_idx") if isinstance(g.get("start_idx"), (int,float)) else 9e18))
        return groups

    refs = meta.get("content_references") or []
    for r in refs:
        urls=[]
        for u in (r.get("safe_urls") or []):
            if u: urls.append(u)
        for it in (r.get("items") or []):
            if not isinstance(it, dict): 
                continue
            u = it.get("url")
            if u: urls.append(u)
            for sw in (it.get("supporting_websites") or []):
                if isinstance(sw, dict) and sw.get("url"):
                    urls.append(sw["url"])
        seen=set(); urls2=[]
        for u in urls:
            if u not in seen:
                seen.add(u); urls2.append(u)
        if urls2:
            groups.append({"start_idx": r.get("start_idx"), "urls": urls2})
    groups.sort(key=lambda g: (g.get("start_idx") if isinstance(g.get("start_idx"), (int,float)) else 9e18))
    return groups


def group_nearby_context(messages, window_sec=240):
    ctx={}
    for i,m in enumerate(messages):
        if not (m["role"]=="assistant" and (m.get("text") or "").strip()):
            continue
        t = m["time"]
        queries=[]; results=[]
        for j in range(i-1,-1,-1):
            prev = messages[j]
            if t is not None and prev["time"] is not None and (t - prev["time"] > window_sec):
                break
            if prev["role"]=="assistant" and prev.get("code"):
                try:
                    queries += extract_search_queries_from_code(prev.get("code"))
                except Exception:
                    pass
            if prev["role"]=="tool" and (prev.get("name") in ("web.run","web") or (prev["raw"].get("author",{}).get("name") in ("web.run","web"))):
                results += collect_tool_links(prev["meta"])
        # dedupe
        seen=set(); q2=[]
        for q in queries:
            if q not in seen:
                seen.add(q); q2.append(q)
        ctx[m["id"]] = {"queries": q2, "tool_links": results}
    return ctx

def format_ts(ts: float):
    if ts is None: return None
    try:
        return datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
    except Exception:
        return None

def letter_labels(n:int):
    return [chr(ord('a')+i) for i in range(n)]

def detect_branches(messages):
    """
    Return a set of message ids that lie on the *mainline*:
    - Prefer the chain formed by the latest 'assistant' with end_turn==True or channel=='final'
    - Fallback: latest 'assistant' by time
    Trace back via 'parent' pointers until root.
    """
    # Build id-indexed lookup
    by_id = {m.get("id"): m for m in messages if m.get("id")}
    # 1) pick latest assistant with strong signal
    cand=None
    for m in messages:
        if m.get("role")=="assistant" and (m.get("raw") or {}).get("end_turn") is True:
            if cand is None or (m.get("time") or -1) > (cand.get("time") or -1):
                cand=m
    # 2) fallback to assistant with channel='final'
    if cand is None:
        for m in messages:
            if m.get("role")=="assistant" and ((m.get("raw") or {}).get("channel")=="final"):
                if cand is None or (m.get("time") or -1) > (cand.get("time") or -1):
                    cand=m
    # 3) fallback to latest assistant by time
    if cand is None:
        for m in messages:
            if m.get("role")=="assistant":
                if cand is None or (m.get("time") or -1) > (cand.get("time") or -1):
                    cand=m
    # 4) last resort: latest by time regardless of role
    if cand is None:
        for m in messages:
            if cand is None or (m.get("time") or -1) > (cand.get("time") or -1):
                cand=m
    # Walk up parent pointers
    main=set(); cur=cand; steps=0
    while cur and steps<10000:
        mid = cur.get("id")
        if mid: main.add(mid)
        pid = cur.get("parent")
        cur = by_id.get(pid)
        steps+=1
    return main

def detect_images_from_tool_msg(m: Dict[str,Any]):
    out=[]
    if m.get("ctype")=="multimodal_text":
        for p in (m.get("multimodal") or []):
            if isinstance(p, dict) and p.get("content_type")=="image_asset_pointer":
                out.append({
                    "asset_pointer": p.get("asset_pointer"),
                    "width": p.get("width"),
                    "height": p.get("height"),
                    "size_bytes": p.get("size_bytes"),
                    "title": (m.get("meta") or {}).get("image_gen_title") or "生成的图像"
                })
    return out


def replace_cites_global(body_text: str, msg_key: str, msg_seq: int, groups: List[Dict[str,Any]], global_cite_entries: List[Dict[str,Any]], inline_direct: bool=False, map_bracket_num_to_group: bool=False, inline_max_links: int=6):
    """Replace inline cites with clickable links and insert per-cite anchors.
       - If inline_direct=True: 方括号本身直链到第 1 个 URL，并在 <sup> 内渲染其余 URL 的 (b)(c)…；仍保留跳到文末的“链接合集”。
       - 若 map_bracket_num_to_group=True 且匹配到方括号编号，则优先用编号定位组（1-based），否则按出现次序落组。
       - 不生成死链：没有对应组则原样输出标记文本。
    """
    out=[]; pos=0; occ_idx=0
    while True:
        m1 = CITE_TOKEN_RE.search(body_text, pos)
        m2 = BRACKET_CITE_RE.search(body_text, pos)
        if not m1 and not m2:
            out.append(body_text[pos:]); break
        use = m1 if (m1 and (not m2 or m1.start()<m2.start())) else m2
        start, end = use.start(), use.end()
        out.append(body_text[pos:start])
        occ_idx += 1

        is_star = (use.re.pattern == CITE_TOKEN_RE.pattern)
        label_text = f"〔{occ_idx}〕" if is_star else use.group(0)

        # 选择组索引：默认按出现次序；可选用方括号数字直接映射
        gidx = occ_idx - 1
        if (not is_star) and map_bracket_num_to_group:
            try:
                n = int(use.groupdict().get("num") or "")
                if 1 <= n <= len(groups):
                    gidx = n - 1
            except Exception:
                pass

        if 0 <= gidx < len(groups):
            urls = groups[gidx]["urls"] or []
            anchor = f"cite-{msg_key}-{occ_idx}"
            global_index = len(global_cite_entries) + 1
            # 先记录文末引用表项
            global_cite_entries.append({
                "label": label_text,
                "urls": urls,
                "msg_seq": msg_seq,
                "anchor": anchor
            })
            # 渲染行内
            if inline_direct and urls:
                first = urls[0]
                # 其余 URL 作为 (b)(c)…，数量可控
                extras = urls[1:]
                tail = ""
                if extras:
                    # 生成 (b)(c)… 从 'b' 开始（因为 a 已由方括号本身占用）
                    letters = [chr(ord('a')+i+1) for i in range(len(extras))]
                    if inline_max_links is not None and inline_max_links > 0 and len(extras) > (inline_max_links-1):
                        show = extras[:inline_max_links-1]
                        letters = letters[:inline_max_links-1]
                        more = True
                    else:
                        show = extras; more=False
                    sup_parts = [f'({ch})' if not u else f'([{ch}])({u})' for ch,u in zip(letters, show)]
                    if more:
                        sup_parts.append('…')
                    sup_parts.append(f'[链接合集](#global-cite-{global_index})')
                    tail = "<sup> " + " ".join(sup_parts) + "</sup>"
                out.append(f'<a id="{anchor}"></a>[{label_text}]({first}){tail}')
            else:
                # 链到文末引用组
                out.append(f'<a id="{anchor}"></a>[{label_text}](#global-cite-{global_index})')
        else:
            # 没有对应组：保持文本，避免死链
            out.append(label_text)
        pos = end
    return "".join(out)



def replace_cites_per_answer(body_text: str, msg_key: str, groups: List[Dict[str,Any]], inline_direct: bool=False, map_bracket_num_to_group: bool=False, inline_max_links: int=6):
    """Per-answer mode with optional inline direct and bracket-number mapping."""
    out=[]; pos=0; occ_idx=0
    while True:
        m1 = CITE_TOKEN_RE.search(body_text, pos)
        m2 = BRACKET_CITE_RE.search(body_text, pos)
        if not m1 and not m2:
            out.append(body_text[pos:]); break
        use = m1 if (m1 and (not m2 or m1.start()<m2.start())) else m2
        start,end = use.start(), use.end()
        out.append(body_text[pos:start])
        occ_idx += 1
        is_star = (use.re.pattern == CITE_TOKEN_RE.pattern)
        label_text = f"〔{occ_idx}〕" if is_star else use.group(0)

        gidx = occ_idx-1
        if (not is_star) and map_bracket_num_to_group:
            try:
                n = int(use.groupdict().get("num") or "")
                if 1 <= n <= len(groups):
                    gidx = n - 1
            except Exception:
                pass

        if 0 <= gidx < len(groups):
            urls = groups[gidx]["urls"] or []
            if inline_direct and urls:
                first = urls[0]
                extras = urls[1:]
                tail = ""
                if extras:
                    letters = [chr(ord('a')+i+1) for i in range(len(extras))]
                    if inline_max_links is not None and inline_max_links > 0 and len(extras) > (inline_max_links-1):
                        show = extras[:inline_max_links-1]
                        letters = letters[:inline_max_links-1]
                        more = True
                    else:
                        show = extras; more=False
                    sup_parts = [f'({ch})' if not u else f'([{ch}])({u})' for ch,u in zip(letters, show)]
                    if more:
                        sup_parts.append('…')
                    sup_parts.append(f'[链接合集](#{msg_key}-ref-{(gidx+1)})')
                    tail = "<sup> " + " ".join(sup_parts) + "</sup>"
                out.append(f'<a id="{msg_key}-cite-{occ_idx}"></a>[{label_text}]({first}){tail}')
            else:
                out.append(f'<a id="{msg_key}-cite-{occ_idx}"></a>[{label_text}](#{msg_key}-ref-{(gidx+1)})')
        else:
            out.append(label_text)
        pos = end
    return "".join(out)


def render_citation_groups_per_answer(groups, msg_key: str):
    if not groups: return ""
    lines = ["#### 🔗 【引用来源】\n"]
    for i,g in enumerate(groups,1):
        lines.append(f'<a id="{msg_key}-ref-{i}"></a>**〔{i}〕** 该处引用：\n')
        labs = [chr(ord("a")+k) for k in range(len(g["urls"]))]
        for a,u in zip(labs, g["urls"]):
            lines.append(f"- ({a}) {u}\n")
        lines.append(f"[↑ 返回引用处](#{msg_key}-cite-{i})\n\n")
    return "".join(lines)


_CHINESE_DIGITS = "零一二三四五六七八九"


def chinese_branch_number(n: int) -> str:
    if n <= 0:
        return str(n)
    if n < 10:
        return _CHINESE_DIGITS[n]
    if n == 10:
        return "十"
    if n < 20:
        return "十" + _CHINESE_DIGITS[n - 10]
    if n < 100:
        tens, ones = divmod(n, 10)
        tens_part = (_CHINESE_DIGITS[tens] if tens > 1 else "") + "十"
        ones_part = _CHINESE_DIGITS[ones] if ones else ""
        return tens_part + ones_part
    return str(n)


def compute_branch_number_lookup(messages: List[Dict[str, Any]], main_ids: Set[str]) -> Dict[str, int]:
    """Return mapping of message id to sequential branch number."""
    by_id = {m.get("id"): m for m in messages if m.get("id")}
    branch_numbers: Dict[str, int] = {}
    root_to_number: Dict[str, int] = {}
    counter = 0

    def find_branch_root(mid: Optional[str]) -> Optional[str]:
        current_id = mid
        last_non_main: Optional[str] = None
        guard = 0
        while current_id and guard < 10000:
            node = by_id.get(current_id)
            if not node:
                break
            if current_id in main_ids:
                return last_non_main or None
            last_non_main = current_id
            current_id = node.get("parent")
            guard += 1
        return last_non_main

    for msg in messages:
        mid = msg.get("id")
        if not mid or mid in main_ids:
            continue
        if msg.get("parent") is None:
            continue
        root_id = find_branch_root(mid) or mid
        if root_id not in root_to_number:
            counter += 1
            root_to_number[root_id] = counter
        branch_numbers[mid] = root_to_number[root_id]

    return branch_numbers


def convert_one_json(in_path: Path, out_dir: Path,
                     refs_at_end=True, show_queries=True, show_results=True, show_citations=True,
                     show_time=False, mark_branches=False, mainline_only=False,
                     inline_direct=False, map_bracket_num_to_group=False, inline_max_links=6,
                     strip_marks=False, keep_last_assistant_only=False, show_prompt_layers=False,
                     embed_hint: Optional[Dict[str, Any]] = None):
    data = json.loads(in_path.read_text(encoding="utf-8"))
    title = data.get("title") or in_path.stem
    messages = flatten_mapping(data)
    message_id_to_index = {m.get("id"): idx for idx, m in enumerate(messages) if m.get("id")}
    ctx = group_nearby_context(messages, window_sec=240)
    main_ids = detect_branches(messages) if (mark_branches or mainline_only) else set()
    branch_number_lookup = compute_branch_number_lookup(messages, main_ids) if mark_branches else {}
    embed_opts = normalize_embed_hint_options(embed_hint)
    allow_prompt_layers = (not keep_last_assistant_only) and bool(show_prompt_layers)

    file_token_names: Dict[str, str] = {}
    for _msg in messages:
        meta = _msg.get("meta") or {}
        for token, name in collect_file_reference_names(meta).items():
            if token not in file_token_names:
                file_token_names[token] = name

    
    # —— 主线兜底：若侦测不到主线（缺少 id/parent/time 等字段），
    #    则以“时间最新的一条 assistant”向上追溯 parent 形成一条近似主线。
    if mainline_only and not main_ids:
        by_id = {m.get("id"): m for m in messages if m.get("id")}
        latest = None
        for _m in messages:
            if _m.get("role")=="assistant" and _m.get("time") is not None:
                if latest is None or _m["time"] > latest["time"]:
                    latest = _m
        cur = latest; guard=0
        while cur and guard<10000:
            mid = cur.get("id")
            if mid: main_ids.add(mid)
            pid = cur.get("parent")
            cur = by_id.get(pid)
            guard += 1
    global_cite_entries=[]  # each: {label, urls, msg_seq, anchor}
    global_results_by_seq: Dict[int, List[Tuple[str, str, str]]] = {}
    global_results_order: List[int] = []
    seen_result=set()
    global_query_blocks: List[Dict[str, Any]] = []
    out=[f"# {clean_text_basic(title)}\n"]
    seq=0; last_role=None

    # Pre-scan: tool images（需在任何可视化判定前完成）
    tool_images_by_idx = {}
    for i, m in enumerate(messages):
        if m.get("role") == "tool":
            imgs = detect_images_from_tool_msg(m)
            if imgs:
                tool_images_by_idx[i] = imgs

    # ===== 思考链路折叠：仅保留每个连续 Assistant 区段的最后一条 =====
    base_flags = compute_display_flags(
        messages,
        tool_images_by_idx,
        set(),
        mainline_only,
        main_ids,
    )

    skip_assistant_idx = set()
    if keep_last_assistant_only:
        skip_assistant_idx = find_chain_of_thought_assistants(messages, base_flags)

    cot_assistant_idx: Set[int] = set()
    if not keep_last_assistant_only:
        flags_with_cot = compute_display_flags(
            messages,
            tool_images_by_idx,
            skip_assistant_idx,
            mainline_only,
            main_ids,
        )
        cot_assistant_idx = find_chain_of_thought_assistants(messages, flags_with_cot)

    embed_ctx = None
    if embed_opts.get("enabled"):
        display_flags = compute_display_flags(
            messages,
            tool_images_by_idx,
            skip_assistant_idx,
            mainline_only,
            main_ids,
            force_display_assistant_idx=cot_assistant_idx if not keep_last_assistant_only else None,
        )
        embed_ctx = compute_embed_hint_context(messages, display_flags, main_ids, embed_opts.get("metric", "chars"))

    for i,m in enumerate(messages):
        role=m["role"]
        ctype = m.get("ctype")
        text=(m.get("text") or "").strip()
        attachment_summary = AttachmentSummary()
        if role == "user":
            attachment_summary = summarize_user_attachments(m.get("meta"), m.get("raw"))

        if allow_prompt_layers and role == "assistant" and ctype == "thoughts":
            thought_blocks: List[str] = []
            def _format_content_block(body: str, *, prefix_newline: bool) -> str:
                body = body.replace("\r\n", "\n").replace("\r", "\n")
                lines = body.split("\n")
                if not lines or all(line == "" for line in lines):
                    return ""
                if prefix_newline:
                    return "\n  " + "\n  ".join(lines)
                first, *rest = lines
                if not rest:
                    return first
                return first + "".join(f"\n  {line}" for line in rest)
            for thought in m.get("thoughts") or []:
                if not isinstance(thought, dict):
                    continue
                summary_raw = str(thought.get("summary") or "")
                summary_clean = clean_text_basic(summary_raw).strip()
                summary_clean = summary_clean.replace("\n", " ") if summary_clean else ""
                content_raw = str(thought.get("content") or "")
                content_clean = clean_text_basic(content_raw).strip()
                if not summary_clean and not content_clean:
                    continue
                if summary_clean and content_clean:
                    entry = f"- **{summary_clean}**{_format_content_block(content_clean, prefix_newline=True)}"
                elif summary_clean:
                    entry = f"- {summary_clean}"
                else:
                    entry = "- " + _format_content_block(content_clean, prefix_newline=False)
                thought_blocks.append(entry)
            if not thought_blocks:
                continue
            is_main = (m.get("id") in main_ids) if (mark_branches or mainline_only) else True
            if mainline_only and not is_main:
                continue
            header = "## 🤖 Assistant (Reasoning Recap)"
            extras: List[str] = []
            if mark_branches:
                if is_main:
                    extras.append("⛳主线")
                else:
                    branch_no = branch_number_lookup.get(m.get("id"))
                    if branch_no:
                        extras.append(f"🌿分支{chinese_branch_number(branch_no)} / Branch {branch_no}")
                    else:
                        extras.append("🌿分支")
            if extras:
                header += " " + " ".join(extras)
            if last_role and last_role != "assistant":
                out.append("\n---\n\n")
            out.append(header + "  \n")
            if show_time:
                ts = format_ts(m.get("time"))
                if ts:
                    out.append(f"> 🕒 {ts}\n\n")
            seq += 1
            body = "\n".join(thought_blocks)
            out.append(body + "\n\n")
            last_role = "assistant"
            continue

        if allow_prompt_layers and role == "tool":
            tool_name = str(m.get("name") or m.get("raw", {}).get("author", {}).get("name") or "")
            if tool_name == "a8km123":
                finished_text = str((m.get("meta") or {}).get("finished_text") or "")
                finished_text = clean_text_basic(finished_text).strip()
                prompt_text = clean_text_basic(m.get("text") or "").strip()
                segments: List[str] = []
                if finished_text:
                    segments.append(f"### {finished_text}")
                if prompt_text:
                    segments.append(prompt_text)
                if not segments:
                    continue
                is_main = (m.get("id") in main_ids) if (mark_branches or mainline_only) else True
                if mainline_only and not is_main:
                    continue
                header = "## 🤖 Assistant (Chain of Thought-prompt)"
                extras = []
                if mark_branches:
                    if is_main:
                        extras.append("⛳主线")
                    else:
                        branch_no = branch_number_lookup.get(m.get("id"))
                        if branch_no:
                            extras.append(f"🌿分支{chinese_branch_number(branch_no)} / Branch {branch_no}")
                        else:
                            extras.append("🌿分支")
                if extras:
                    header += " " + " ".join(extras)
                if last_role and last_role != "assistant":
                    out.append("\n---\n\n")
                out.append(header + "  \n")
                if show_time:
                    ts = format_ts(m.get("time"))
                    if ts:
                        out.append(f"> 🕒 {ts}\n\n")
                seq += 1
                out.append("\n\n".join(segments) + "\n\n")
                last_role = "assistant"
                continue

        # 折叠思考链路：若启用并且该 assistant 位于“中间”，则跳过它
        if keep_last_assistant_only and role == "assistant" and i in skip_assistant_idx:
            last_role = role
            continue

        if role not in ("user","assistant") and not (role=="tool" and i in tool_images_by_idx):
            continue
        is_cot_assistant = (not keep_last_assistant_only and role == "assistant" and i in cot_assistant_idx)
        if role in ("user","assistant") and not text and not (
            (role=="assistant" and (i in tool_images_by_idx or is_cot_assistant))
            or (role=="user" and attachment_summary.has_any())
        ):
            continue

        is_main = (m.get("id") in main_ids) if (mark_branches or mainline_only) else True
        if mainline_only and not is_main:
            continue
        # Strict enforcement: if running in mainline_only, drop any user/assistant not on main_ids
        if mainline_only:
            _mid = m.get("id")
            if role in ("user","assistant") and (_mid is None or _mid not in main_ids):
                last_role = role
                continue
        # —— 强过滤：仅输出主线（保险起见再按 id 过滤一次）
        if mainline_only:
            _mid = m.get("id")
            # tool 图像在下方工具分支里特殊处理；这里只约束 user/assistant
            if role in ("user","assistant") and (_mid is None or _mid not in main_ids):
                last_role = role
                continue


        header = "## 👤 User" if role=="user" else ("## 🤖 Assistant" if role=="assistant" else "## 🤖 Assistant（图像生成结果）")
        extras: List[str] = []
        if is_cot_assistant:
            extras.append("(Chain of Thought)")
        if mark_branches:
            if is_main:
                extras.append("⛳主线")
            else:
                branch_no = branch_number_lookup.get(m.get("id"))
                if branch_no:
                    extras.append(f"🌿分支{chinese_branch_number(branch_no)} / Branch {branch_no}")
                else:
                    extras.append("🌿分支")
        if extras:
            header += " " + " ".join(extras)
        if last_role and last_role != role:
            out.append("\n---\n\n")
        out.append(header + "  \n")

        if show_time:
            ts = format_ts(m.get("time"))
            if ts: out.append(f"> 🕒 {ts}\n\n")

        seq += 1
        msg_key=f"msg{seq}"

        groups_all = extract_citation_groups(m["meta"])
        groups = groups_all if show_citations else []
        cite_count = len(groups_all)
        near = ctx.get(m["id"]) or {"queries": [], "tool_links": []}

        if role=="tool":
            imgs = tool_images_by_idx.get(i, [])
            if imgs:
                anchor_idx = resolve_tool_anchor_index(i, messages, embed_ctx, message_id_to_index)
                char_offset = get_message_render_length(embed_ctx, anchor_idx)
                for im in imgs:
                    ap = im.get("asset_pointer") or ""
                    title_im = im.get("title") or "生成的图像"
                    if isinstance(ap, str) and ap.startswith("http"):
                        out.append(f'![{title_im}]({ap} "{title_im}")\n\n')
                    else:
                        hint_text = build_embed_hint_text(anchor_idx, char_offset, embed_opts, embed_ctx)
                        out.append(f'![{title_im}](# "无法嵌入：内部资源 {ap}"){hint_text}\n\n')
            last_role=role
            continue

        search_request_top_anchor = None
        search_request_block_anchor = None
        if refs_at_end and show_queries and role == "assistant":
            seen_queries_local: Set[str] = set()
            collected_queries: List[str] = []
            for q in near["queries"]:
                if q is None:
                    continue
                q_text = str(q).strip()
                if not q_text or q_text in seen_queries_local:
                    continue
                seen_queries_local.add(q_text)
                collected_queries.append(q_text)
            if collected_queries:
                search_request_top_anchor = f"search-request-msg{seq}"
                search_request_block_anchor = f"global-search-request-msg{seq}"
                out.append(
                    f'<a id="{search_request_top_anchor}"></a>'
                    f'[搜索请求 (Search Request)](#{search_request_block_anchor})\n\n'
                )
                global_query_blocks.append({
                    "seq": seq,
                    "queries": collected_queries,
                    "top_anchor": search_request_top_anchor,
                    "block_anchor": search_request_block_anchor,
                })

     # Body
        body = clean_text_basic(text)
        if file_token_names:
            body = replace_filecite_tokens(body, file_token_names)

        # 规则：
        # 1) suppress_labels：只要“展示【引用来源】”没开，就不要生成任何 〔数字〕，直接去掉内联标记
        # 2) all_hidden：三项都关 -> 额外做 PUA/行号清理
        suppress_labels = (not show_citations)
        all_hidden = suppress_labels and (not show_queries and not show_results)
        need_ids = suppress_labels or strip_marks
        ref_ids = collect_reference_ids(m["meta"]) if need_ids else set()

        if suppress_labels:
            # 不显示引用来源 → 精准移除引用残留（仅在匹配 ID 时清理）
            body = strip_reference_marks(body, ref_ids, cite_count)
        else:
            # 显示引用来源 → 按原流程渲染
            if refs_at_end:
                body = replace_cites_global(
                    body, msg_key, seq, groups, global_cite_entries,
                    inline_direct=inline_direct,
                    map_bracket_num_to_group=map_bracket_num_to_group,
                    inline_max_links=inline_max_links
                )
            else:
                body = replace_cites_per_answer(
                    body, msg_key, groups,
                    inline_direct=inline_direct,
                    map_bracket_num_to_group=map_bracket_num_to_group,
                    inline_max_links=inline_max_links
                )
            if strip_marks:
                body = strip_reference_marks(body, ref_ids, 0)

        # 三项都关 → 再做一次 PUA/行号清理（深度清扫）
        if all_hidden and strip_marks:
            body = strip_reference_marks(body, ref_ids, cite_count)

        if role in ("assistant", "user") and embed_ctx:
            infos = embed_ctx.get("messages") or []
            if 0 <= i < len(infos) and infos[i].get("display"):
                infos[i]["render_length"] = len(body)

        if role in ("assistant", "user"):
            body = annotate_internal_download_links(
                body,
                message_index=i,
                embed_opts=embed_opts,
                embed_ctx=embed_ctx,
            )

        if is_cot_assistant:
            body = apply_cot_body_formatting(body)

        if role == "user":
            note = format_user_attachment_note(
                attachment_summary.names,
                attachment_summary.image_count,
            )
            if note:
                sep = "\n\n" if body else ""
                body = f"{body}{sep}{note}"

        out.append(body + "\n\n")
        
        # Per-answer mode extra blocks
        if not refs_at_end:
            if show_queries and near["queries"]:
                out.append("#### 🧭 搜索请求\n")
                for q in near["queries"]:
                    out.append(f"- {q}\n")
                out.append("\n")
            if show_results and near["tool_links"]:
                grouped_text = format_search_result_groups([(seq, near["tool_links"])])
                if grouped_text:
                    out.append("#### 🔗 【搜索结果】\n")
                    out.append(grouped_text)
                    out.append("\n")
            if show_citations and groups:
                out.append(render_citation_groups_per_answer(groups, msg_key))

        # Global accumulators
        if refs_at_end:
            if show_results and near["tool_links"]:
                added = False
                for t,u,d in near["tool_links"]:
                    if u in seen_result:
                        continue
                    seen_result.add(u)
                    if seq not in global_results_by_seq:
                        global_results_by_seq[seq] = []
                    global_results_by_seq[seq].append((t,u,d))
                    added = True
                if added and seq not in global_results_order:
                    global_results_order.append(seq)

        last_role=role

    # Global sections at end
    if refs_at_end:
        out.append("\n---\n\n")
        if show_citations and global_cite_entries:
            out.append("## 📚 引用与出处（文末汇总）\n")
            for i,entry in enumerate(global_cite_entries,1):
                label = entry["label"]; urls = entry["urls"]; msg_seq = entry["msg_seq"]; anchor=entry["anchor"]
                out.append(f'<a id="global-cite-{i}"></a>**{label}** —— 来自第 {msg_seq} 条消息：\n')
                labs = [chr(ord("a")+k) for k in range(len(urls))]
                for a,u in zip(labs, urls):
                    out.append(f"- ({a}) {u}\n")
                out.append(f"[↑ 返回引用处](#{anchor})\n\n")
        if show_queries and global_query_blocks:
            out.append("## 🧭 搜索请求（文末汇总）\n")
            for block in global_query_blocks:
                block_anchor = block["block_anchor"]
                seq_no = block["seq"]
                top_anchor = block["top_anchor"]
                out.append(f'<a id="{block_anchor}"></a>**第 {seq_no} 条消息**\n')
                for q_text in block["queries"]:
                    out.append(f"- {q_text}\n")
                out.append(f"[返回 (Back)](#{top_anchor})\n\n")
        if show_results and global_results_order:
            grouped_entries = [
                (seq_no, global_results_by_seq.get(seq_no, []))
                for seq_no in global_results_order
            ]
            grouped_text = format_search_result_groups(grouped_entries)
            if grouped_text:
                out.append("## 🔗 搜索结果（文末汇总）\n")
                out.append(grouped_text)
                out.append("\n")
    
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"{in_path.stem}.md"
    out_path.write_text("".join(out), encoding="utf-8")
    return out_path

def convert_recursive(input_root: Path, out_root: Path, **opts):
    outs=[]
    for dp,_,fns in os.walk(input_root):
        rel = Path(dp).relative_to(input_root)
        out_dir = out_root / rel
        for fn in fns:
            if fn.lower().endswith(".json"):
                ip = Path(dp)/fn
                outs.append(convert_one_json(ip, out_dir, **opts))
    return outs

def main():
    ap = argparse.ArgumentParser(description="ChatJSON → Markdown v8.6: 行内多链接 + 兼容【20+…】 + 可选方括号数字映射")
    ap.add_argument("input", help="JSON file or folder (recursive)")
    ap.add_argument("-o", "--outdir", default="out_md", help="Output directory")
    ap.add_argument("--per-answer-refs", action="store_true", help="使用逐条消息引用块（保留返回引用处），而不是文末汇总")
    ap.add_argument("--no-queries", action="store_true")
    ap.add_argument("--no-results", action="store_true")
    ap.add_argument("--no-citations", action="store_true")
    ap.add_argument("--show-time", action="store_true")
    ap.add_argument("--mark-branches", action="store_true")
    ap.add_argument("--mainline-only", action="store_true")
    ap.add_argument("--inline-direct", action="store_true", help="方括号/星标引用在正文直链到来源（仍保留引用块跳转）")
    ap.add_argument("--map-bracket-num", action="store_true", help="方括号数字直接映射到第 N 个引用组（否则按出现次序配对）")
    ap.add_argument("--inline-max-links", type=int, default=6, help="行内最多展示多少个链接（含首个）。超出用‘…’并引导到引用块")
    # --- 新增的 V7 风格引用选项 ---
    ap.add_argument("--v7-cite-mode", action="store_true",
                    help="一键启用 V7 风格引用跳转：按消息列出引用块，正文〔n〕只作跳转按钮（不直链）")
    ap.add_argument("--show-prompt", action="store_true",
                    help="显示 Prompt 类扩展思考链路（需先关闭“关闭思考链路”主开关）")
    ap.add_argument("--mode", choices=["mainline", "full"], default=None, help="快捷模式：mainline=仅保留主线且不显示主/支线标注；full=输出全部并标注主/支线")
    ap.add_argument("--strip-marks", action="store_true",
                help="在输出中去除 PUA 引用块与【数字†Lxxx-Lyyy】行号引用")
    ap.add_argument("--no-embed-hint", action="store_true", help="关闭内嵌文件/图片的位置提示")
    args = ap.parse_args()

    # --- 构造选项字典 ---
    embed_hint_cli = {
        "enabled": not args.no_embed_hint,
    }

    opts = dict(
        refs_at_end=(not args.per_answer_refs),
        show_queries=(not args.no_queries),
        show_results=(not args.no_results),
        show_citations=(not args.no_citations),
        show_time=args.show_time,
        mark_branches=(args.mark_branches and not args.mainline_only),
        mainline_only=args.mainline_only,
        inline_direct=args.inline_direct,
        map_bracket_num_to_group=args.map_bracket_num,
        inline_max_links=args.inline_max_links,
        strip_marks=args.strip_marks,
        show_prompt_layers=args.show_prompt,
        embed_hint=embed_hint_cli,
    )

    # --- Mode presets (takes precedence over individual flags) ---
    if args.mode == 'mainline':
        opts['mainline_only'] = True
        opts['mark_branches'] = False
    elif args.mode == 'full':
        opts['mainline_only'] = False
        opts['mark_branches'] = True

    # --- V7 cite mode overrides ---
    if args.v7_cite_mode:
        # 按消息显示引用块（而非文末汇总）
        opts["refs_at_end"] = False
        # 正文只留跳转，不直链
        opts["inline_direct"] = False
        # 关闭数字映射（与 V7 习惯一致）
        opts["map_bracket_num_to_group"] = False
        # （其余开关维持用户选择：是否展示【搜索请求】【搜索结果】等）

    # 后续处理逻辑...
    # convert_one_json(args.input, outdir=args.outdir, **opts)

    opts = dict(
        refs_at_end=(not args.per_answer_refs),
        show_queries=(not args.no_queries),
        show_results=(not args.no_results),
        show_citations=(not args.no_citations),
        show_time=args.show_time,
        mark_branches=(args.mark_branches and not args.mainline_only),
        mainline_only=args.mainline_only,
        inline_direct=args.inline_direct,
        map_bracket_num_to_group=args.map_bracket_num,
        inline_max_links=args.inline_max_links,
        strip_marks=args.strip_marks,
        show_prompt_layers=args.show_prompt,
        embed_hint=embed_hint_cli,
    )

    inp = Path(args.input); outdir = Path(args.outdir)
    if inp.is_dir():
        outs = convert_recursive(inp, outdir, **opts)
    else:
        outs = [convert_one_json(inp, outdir, **opts)]
    print("Converted:")
    for p in outs:
        print(" -", p)

if __name__ == "__main__":
    main()

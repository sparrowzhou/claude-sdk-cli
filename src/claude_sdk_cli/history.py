"""Show the last exchanges of a resumed session, read from its SDK transcript."""

from dataclasses import dataclass, field
import re

from claude_agent_sdk import get_session_messages

RESUME_EXCHANGES = 3
PROMPT_LINES, PROMPT_CHARS = 4, 300
REPLY_LINES, REPLY_CHARS = 8, 800

# Text that the engine records as a user message but the user did not type.
NOT_TYPED = re.compile(
    r"^(?:<command-name>|<command-message>|<command-args>|<local-command-stdout>|"
    r"<local-command-stderr>|<local-command-caveat>|<session-start-hook>|<system-reminder>|"
    r"\[Request interrupted by user)"
)
COMPACT_SUMMARY = "This session is being continued from a previous conversation"
# Attachment blocks added by attachments.Attachment.blocks().
ATTACHMENT = ('<file path="', '<image path="')


@dataclass
class Exchange:
    prompt: str
    attachments: int = 0
    replies: list = field(default_factory=list)
    tools: int = 0
    # Text written before the last tool call, usually narration such as "Let me check".
    narration: list = field(default_factory=list)

    def reply(self):
        return "\n\n".join(self.replies or self.narration)


def blocks(content):
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    if isinstance(content, list):
        return [block for block in content if isinstance(block, dict)]
    return []


def user_prompt(content):
    """Return (text, attachment count) for a typed prompt, or None for anything else."""
    items = blocks(content)
    if any(block.get("type") == "tool_result" for block in items):
        return None
    texts = [str(block.get("text") or "") for block in items if block.get("type") == "text"]
    markers = sum(text.startswith(ATTACHMENT) for text in texts)
    images = sum(block.get("type") == "image" for block in items)
    typed = "\n".join(text for text in texts if not text.startswith(ATTACHMENT)).strip()
    if typed and NOT_TYPED.match(typed):
        return None
    attachments = markers or images
    if not typed and not attachments:
        return None
    return typed, attachments


def recent_exchanges(messages, count=RESUME_EXCHANGES):
    """Group transcript messages into exchanges and return (compacted, last count exchanges)."""
    exchanges = []
    compacted = False
    for message in messages:
        payload = message.message if isinstance(message.message, dict) else {}
        content = payload.get("content")
        if message.type == "user":
            text = content if isinstance(content, str) else " ".join(
                str(block.get("text") or "") for block in blocks(content) if block.get("type") == "text")
            if text.lstrip().startswith(COMPACT_SUMMARY):
                # Everything before the summary is no longer in the conversation chain.
                exchanges.clear()
                compacted = True
                continue
            prompt = user_prompt(content)
            if prompt is not None:
                exchanges.append(Exchange(*prompt))
        elif message.type == "assistant" and exchanges:
            current = exchanges[-1]
            for block in blocks(content):
                if block.get("type") == "text" and str(block.get("text") or "").strip():
                    current.replies.append(str(block["text"]).strip())
                elif block.get("type") == "tool_use":
                    current.tools += 1
                    current.narration.extend(current.replies)
                    current.replies.clear()
    count = max(0, count)
    shown = exchanges[-count:] if count else []
    return compacted and len(shown) == len(exchanges), shown


def trim(text, lines, chars):
    """Shorten text to whole lines within the limits; return (text, hidden line count, cut)."""
    rows = re.sub(r"\n{3,}", "\n\n", text.strip()).splitlines()
    kept = rows[:lines]
    shown = "\n".join(kept)
    cut = len(kept) < len(rows)
    if len(shown) > chars:
        shown = shown[:chars].rstrip()
        cut = True
    hidden = len(rows) - len(shown.splitlines())
    return shown, max(0, hidden), cut


def more(hidden):
    return f"… ({hidden} more line{'s' if hidden != 1 else ''})" if hidden else "…"


def show_recent(render, root, identifier, *, count=RESUME_EXCHANGES, show_tools=True):
    """Print the last exchanges of a session. History is a courtesy, so read errors are silent."""
    try:
        messages = get_session_messages(identifier, directory=str(root))
    except Exception:
        return 0
    compacted, exchanges = recent_exchanges(messages, count)
    if not exchanges:
        return 0
    label = "Last exchange" if len(exchanges) == 1 else f"Last {len(exchanges)} exchanges"
    render.line(f"── {label} ──", "dim")
    if compacted:
        render.line("Earlier messages were compacted.", "dim")
    for exchange in exchanges:
        render.line()
        prompt, hidden, cut = trim(exchange.prompt, PROMPT_LINES, PROMPT_CHARS)
        if prompt:
            first, *rest = prompt.splitlines()
            render.line("\n".join([f"❯ {first}", *(f"  {row}" for row in rest)]), "bold")
            if cut:
                render.line(f"  {more(hidden)}", "dim")
        if exchange.attachments:
            plural = "s" if exchange.attachments != 1 else ""
            note = f"(+{exchange.attachments} attachment{plural})"
            render.line(f"  {note}" if prompt else f"❯ {note}", "dim")
        if show_tools and exchange.tools:
            plural = "s" if exchange.tools != 1 else ""
            render.line(f"● {exchange.tools} tool call{plural}", "dim cyan")
        if exchange.reply():
            reply, hidden, cut = trim(exchange.reply(), REPLY_LINES, REPLY_CHARS)
            render.line(reply, "dim")
            if cut:
                render.line(more(hidden), "dim")
        else:
            render.line("(no reply)", "dim")
    render.line()
    render.line("── End of history ──", "dim")
    return len(exchanges)

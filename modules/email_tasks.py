import html as _html
import imaplib
import os
import re
import smtplib
from email import message_from_bytes
from email.header import decode_header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import parseaddr

from config import CONTACTS


def resolve_recipient(recipient_input: str) -> str:
    """
    Resolves email aliases ('myself', 'me', 'my self') or contact names from config.py 
    to an actual email address.
    """
    sender_email = os.getenv("EMAIL_USER") or os.getenv("SENDER_EMAIL") or ""
    clean_input = recipient_input.strip().lower()

    if clean_input in ["myself", "me", "my self", "my email"]:
        return sender_email

    if clean_input in CONTACTS:
        contact_info = CONTACTS[clean_input]
        # Extract email string from nested dictionary structure
        if isinstance(contact_info, dict) and "email" in contact_info:
            return contact_info["email"]
        elif isinstance(contact_info, str):
            return contact_info

    return recipient_input


def _credentials() -> tuple[str | None, str | None]:
    email_user = os.getenv("EMAIL_USER") or os.getenv("SENDER_EMAIL")
    email_pass = os.getenv("EMAIL_PASS") or os.getenv("SENDER_PASSWORD")
    return email_user, email_pass


def send_real_email(to_email: str, subject: str, body: str) -> str:
    """Sends an actual email using SMTP credentials stored in .env."""
    sender_email, sender_password = _credentials()

    if not sender_email or not sender_password:
        return "Email credentials missing. Please configure EMAIL_USER and EMAIL_PASS in your .env file."

    # Resolve recipient via resolve_recipient helper function
    resolved_to = resolve_recipient(to_email)
    if not resolved_to:
        resolved_to = sender_email

    try:
        msg = MIMEMultipart()
        msg["From"] = sender_email
        msg["To"] = resolved_to
        msg["Subject"] = subject
        msg.attach(MIMEText(body, "plain"))

        server = smtplib.SMTP("smtp.gmail.com", 587)
        server.starttls()
        server.login(sender_email, sender_password)
        server.send_message(msg)
        server.quit()
        return f"Email successfully sent to {resolved_to}."
    except Exception as e:
        return f"Failed to send email. Error: {str(e)}"


# Alias for backward compatibility
send_email = send_real_email


# =====================================================================
# READING EMAILS (IMAP)
# =====================================================================

def _decode(value) -> str:
    """Decodes an encoded email header ('=?utf-8?...?=') into plain text. Never crashes."""
    if not value:
        return ""
    parts = []
    try:
        for text, enc in decode_header(str(value)):
            if isinstance(text, bytes):
                try:
                    parts.append(text.decode(enc or "utf-8", errors="replace"))
                except LookupError:
                    parts.append(text.decode("utf-8", errors="replace"))
            else:
                parts.append(text)
    except Exception:
        return str(value).strip()
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _part_text(part) -> str:
    payload = part.get_payload(decode=True)
    if not payload:
        return ""
    try:
        return payload.decode(part.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        return payload.decode("utf-8", errors="replace")


def _html_to_text(markup: str) -> str:
    markup = re.sub(r"(?is)<(script|style).*?</\1>", " ", markup)
    markup = re.sub(r"(?s)<[^>]+>", " ", markup)
    return _html.unescape(markup)


def _extract_body(msg) -> str:
    """Readable text of an email: plain text if present, otherwise the HTML with tags removed."""
    plain, markup = "", ""
    for part in msg.walk():
        if part.get_content_maintype() == "multipart":
            continue
        if part.get_content_disposition() == "attachment":
            continue
        ctype = part.get_content_type()
        if ctype == "text/plain" and not plain:
            plain = _part_text(part)
        elif ctype == "text/html" and not markup:
            markup = _part_text(part)
    text = plain or _html_to_text(markup)
    text = re.sub(r"https?://\S+", " ", text)  # links are useless when spoken
    return re.sub(r"\s+", " ", text).strip()


def _connect():
    user, password = _credentials()
    if not user or not password:
        raise RuntimeError("Email credentials missing in .env file.")
    mail = imaplib.IMAP4_SSL("imap.gmail.com", timeout=30)
    mail.login(user, password)
    mail.select("inbox")
    return mail


def _parse_fetch(data) -> tuple[bytes | None, bool]:
    """Returns (raw_message_bytes, is_seen) from an IMAP FETCH response."""
    raw, blob = None, b""
    for item in data or []:
        if isinstance(item, tuple):
            blob += b" " + item[0]
            if raw is None:
                raw = item[1]
        elif isinstance(item, bytes):
            blob += b" " + item
    return raw, b"\\Seen" in blob


_HEADER_ONLY = "(FLAGS BODY.PEEK[HEADER.FIELDS (FROM SUBJECT DATE REPLY-TO MESSAGE-ID REFERENCES)])"
# BODY.PEEK never sets the "read" flag. The partial fetch (first 80 KB) avoids
# downloading huge attachments just to read the text.
_BODY_PARTIAL = "(FLAGS BODY.PEEK[]<0.80000>)"
_BODY_FULL = "(FLAGS BODY.PEEK[])"


def _fetch_one(mail, uid: bytes, with_body: bool) -> dict | None:
    _, data = mail.uid("FETCH", uid, _BODY_PARTIAL if with_body else _HEADER_ONLY)
    raw, seen = _parse_fetch(data)
    if raw is None and with_body:  # server refused the partial fetch
        _, data = mail.uid("FETCH", uid, _BODY_FULL)
        raw, seen = _parse_fetch(data)
    if not raw:
        return None

    msg = message_from_bytes(raw)
    from_name, from_addr = parseaddr(_decode(msg.get("From")))
    _, reply_addr = parseaddr(_decode(msg.get("Reply-To")))
    return {
        "uid": uid.decode() if isinstance(uid, bytes) else str(uid),
        "from_name": from_name or from_addr,
        "from_addr": from_addr,
        "reply_to": reply_addr or from_addr,
        "subject": _decode(msg.get("Subject")) or "no subject",
        "date": _decode(msg.get("Date")),
        "message_id": (msg.get("Message-ID") or "").strip(),
        "references": (msg.get("References") or "").strip(),
        "body": _extract_body(msg) if with_body else "",
        "unread": not seen,
    }


def _search_uids(mail, unread_only=True, sender=None):
    criteria = ["UNSEEN"] if unread_only else []
    if sender:
        safe = re.sub(r'["\\\r\n]', "", sender).strip().strip("“”")
        if not safe:
            raise ValueError("Please provide a sender name or address.")
        if not safe.isascii():
            # IMAP literals allow UTF-8 names without ASCII encoding errors.
            mail.literal = safe.encode("utf-8")
            status, data = mail.uid("SEARCH", "CHARSET", "UTF-8", *criteria, "FROM")
        else:
            status, data = mail.uid("SEARCH", None, *criteria, "FROM", f'"{safe}"')
    else:
        status, data = mail.uid("SEARCH", None, *(criteria or ["ALL"]))
    if status != "OK":
        raise RuntimeError("The email server could not search that sender. Try an email address.")
    return data[0].split() if data and data[0] else []


def fetch_emails(
    limit: int = 3,
    unread_only: bool = True,
    sender: str | None = None,
    with_body: bool = True,
) -> tuple[list[dict], int]:
    """
    Newest-first list of emails plus the total number that matched.
    Reading never marks anything as read. Raises on connection problems.
    sender: a name or address; Gmail matches it against the From header.
    """
    mail = _connect()
    try:
        uids = _search_uids(mail, unread_only, sender)
        emails = []
        for uid in reversed(uids[-limit:]):
            item = _fetch_one(mail, uid, with_body)
            if item:
                emails.append(item)
        return emails, len(uids)
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def mark_email(uid: str, read: bool = True, answered: bool = False) -> bool:
    """Sets the Seen and/or Answered flag on one email."""
    flags = []
    if read:
        flags.append("\\Seen")
    if answered:
        flags.append("\\Answered")
    if not flags:
        return True
    try:
        mail = _connect()
        try:
            mail.uid("STORE", uid, "+FLAGS", "(" + " ".join(flags) + ")")
        finally:
            try:
                mail.logout()
            except Exception:
                pass
        return True
    except Exception as e:
        print(f"[Email Flag Error]: {e}")
        return False


def _unread_uids(mail, sender: str | None = None) -> list:
    """UIDs of unread emails, optionally only those whose From header contains `sender`."""
    return _search_uids(mail, True, sender)


def count_unread(sender: str | None = None) -> int:
    """How many unread emails match (all unread when sender is empty). Raises on connection problems."""
    mail = _connect()
    try:
        return len(_unread_uids(mail, sender))
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def mark_all_read(sender: str | None = None, chunk: int = 300) -> int:
    """Marks every matching unread email as read. Never deletes anything. Returns how many were marked."""
    mail = _connect()
    try:
        uids = _unread_uids(mail, sender)
        done = 0
        for i in range(0, len(uids), chunk):
            part = uids[i:i + chunk]
            status, _ = mail.uid("STORE", b",".join(part).decode(), "+FLAGS", "(\\Seen)")
            if status == "OK":
                done += len(part)
        return done
    finally:
        try:
            mail.logout()
        except Exception:
            pass


def read_unread_emails(limit: int = 3) -> str:
    """
    Short spoken summary of the newest unread emails.
    The wording 'You have N unread email(s)' is parsed by the email alert in proactive.py,
    so keep it. Unlike before, this no longer marks the emails as read.
    """
    try:
        emails, total = fetch_emails(limit=limit, unread_only=True, with_body=False)
    except RuntimeError as e:
        return str(e)
    except Exception as e:
        return f"Could not read unread emails. Error: {str(e)}"

    if not total:
        return "You have no unread emails, Sir."
    summary = ". ".join(f"From {em['from_name']}: '{em['subject']}'" for em in emails)
    return f"You have {total} unread email(s). Recent messages: {summary}"


# =====================================================================
# REPLYING TO EMAILS (SMTP)
# =====================================================================

def is_noreply_address(address: str) -> bool:
    return bool(re.search(r"(?:^|[._\-+])(?:no[-_.]?reply|do[-_.]?not[-_.]?reply|mailer-daemon)(?:[._\-+@]|$)", (address or "").lower()))


def send_reply(
    to_addr: str,
    subject: str,
    body: str,
    in_reply_to: str | None = None,
    references: str | None = None,
) -> tuple[bool, str]:
    """
    Sends a reply that Gmail files in the same conversation
    (Re: subject plus In-Reply-To and References headers).
    Returns (success, message).
    """
    sender_email, sender_password = _credentials()
    if not sender_email or not sender_password:
        return False, "Email credentials missing. Please configure them in your .env file."
    if not to_addr:
        return False, "There is no address to reply to."

    if not re.match(r"(?i)^\s*re\s*:", subject or ""):
        subject = f"Re: {subject or ''}".strip()

    try:
        msg = MIMEMultipart()
        msg["From"] = sender_email
        msg["To"] = to_addr
        msg["Subject"] = subject
        if in_reply_to:
            msg["In-Reply-To"] = in_reply_to
            msg["References"] = f"{references or ''} {in_reply_to}".strip()
        msg.attach(MIMEText(body, "plain"))

        with smtplib.SMTP("smtp.gmail.com", 587, timeout=30) as server:
            server.starttls()
            server.login(sender_email, sender_password)
            server.send_message(msg)
        return True, f"Reply sent to {to_addr}."
    except Exception as e:
        print(f"[Email Reply Error]: {e}")
        return False, f"Failed to send the reply. Error: {str(e)}"


def process_email_command(query: str) -> str | None:
    """Parses voice directives like 'send email to myself with subject test and body hello' or 'check emails'."""
    query_lower = query.lower()

    if any(k in query_lower for k in ["check email", "read email", "unread email", "check my inbox"]):
        return read_unread_emails()

    if "send email" in query_lower or "send an email" in query_lower:
        # 1. Parse Recipient
        to_email = "myself"
        if "to " in query_lower:
            to_match = re.search(r"to\s+([a-zA-Z0-9@._]+)", query_lower)
            if to_match:
                to_email = to_match.group(1).strip()

        # 2. Parse Subject
        subject = "JARVIS Automated Message"
        if "subject" in query_lower:
            subj_match = re.search(r"subject\s+(.*?)(?=\s+and\s+body|\s+body|$)", query_lower)
            if subj_match:
                subject = subj_match.group(1).strip()

        # 3. Parse Body
        body = "This message was generated and dispatched by JARVIS AI Assistant."
        if "body" in query_lower:
            body_match = re.search(r"body\s+(.*)", query_lower)
            if body_match:
                body = body_match.group(1).strip()

        return send_real_email(to_email, subject, body)

    return None

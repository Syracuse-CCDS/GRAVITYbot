"""
talk_history.py

Prepares one week of Gravity Spy Talk comments for the science-team summary:
    - keeps numbers, #tags, subject IDs and comment links, which the old text cleaning removed;
    - builds a TAG HISTORY list: for every #tag used this week, when it was first used,
      when it was last used before this week, and how often, so the model can tell
      a first-time tag from one that has come back after a gap.
"""
import re

import pandas as pd

TALK_URL = "https://www.zooniverse.org/projects/zooniverse/gravity-spy/talk"
RETURN_GAP_DAYS = 90                 # a tag unused for this long counts as "returning"
MAX_COMMENT_CHARS = 1500             # very long comments are cut
TAG = re.compile(r"#([A-Za-z][\w-]+)")


def prepare(df):
    """Add timestamp, url (link to the exact comment) and tags columns to the raw Talk export."""
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["comment_created_at"], utc=True, format="mixed")
    df["comment_body"] = df["comment_body"].fillna("").str.replace("This comment has been deleted", "", regex=False)
    df["board_title"] = df["board_title"].fillna("")
    df["discussion_title"] = df["discussion_title"].fillna("")
    df["url"] = [f"{TALK_URL}/{b}/{d}?comment={c}"
                 for b, d, c in zip(df["board_id"], df["discussion_id"], df["comment_id"])]
    df["tags"] = df["comment_body"].apply(lambda t: [m.lower() for m in TAG.findall(t)])
    return df.sort_values("timestamp")


def _normalizer(all_tags):
    """Fold plurals into the singular when the singular is also used (blips -> blip)."""
    vocab = set(all_tags)
    return lambda t: t[:-1] if t.endswith("s") and t[:-1] in vocab else t


def tag_history(df, current, start):
    """One line per #tag used this week: uses, volunteers and NEW / RETURNING / ONGOING status."""
    norm = _normalizer(t for ts in df["tags"] for t in ts)
    rows = df[["timestamp", "tags", "url", "comment_user_id"]].explode("tags").dropna(subset=["tags"])
    rows["tag"] = rows["tags"].map(norm)
    before = rows[rows.timestamp < start]
    now = rows[rows.index.isin(current.index)]

    lines = []
    for tag, g in now.groupby("tag"):
        b = before[before.tag == tag]
        recent = b[b.timestamp >= start - pd.Timedelta(days=RETURN_GAP_DAYS)]
        if b.empty:
            status = "NEW: first use ever"
        elif recent.empty:
            gap = (start - b.timestamp.max()).days
            status = f"RETURNING: last used {b.timestamp.max():%Y-%m-%d} ({gap} days before this week), e.g. {b.url.iloc[-1]}"
        else:
            status = f"ONGOING: {len(recent)} uses in the previous {RETURN_GAP_DAYS} days"
        first = f", first used {b.timestamp.min():%Y-%m-%d}" if not b.empty else ""
        line = f"- #{tag}: {len(g)} uses by {g.comment_user_id.nunique()} volunteers this week; {status}{first}"
        lines.append((0 if status.startswith("NEW") else 1 if status.startswith("RET") else 2, -len(g), line))
    return "\n".join(l for *_, l in sorted(lines)) or "(no tags this week)"


def format_comments(d, labels):
    """One block per comment (cut at MAX_COMMENT_CHARS). Commenters get anonymous labels (V1, V2, ...) so volunteers can be counted without names."""
    out = []
    for r in d.itertuples():
        who = labels.setdefault(r.comment_user_id, f"V{len(labels) + 1}")
        body = re.sub(r"\s+", " ", r.comment_body).strip()
        if len(body) > MAX_COMMENT_CHARS:
            body = body[:MAX_COMMENT_CHARS] + " [...]"
        out.append(f"[{r.timestamp:%Y-%m-%d}] {who} | {r.board_title} | {r.discussion_title} | {r.url}\n{body}")
    return "\n\n".join(out)

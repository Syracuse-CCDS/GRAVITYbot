"""
talk_history.py

Prepares one week of Gravity Spy Talk comments for the science-team summary:
    - keeps numbers, #tags, subject IDs and comment links, which the old text cleaning removed;
    - builds a TAG HISTORY list: for every #tag used this week, when it was first used,
      when it was last used before this week, and how often, so the model can tell
      a first-time tag from one that has come back after a gap;
    - estimates when each subject was uploaded, so old subjects re-tagged this week
      are not reported as new or returning.
"""
import re

import pandas as pd

TALK_URL = "https://www.zooniverse.org/projects/zooniverse/gravity-spy/talk"
RETURN_GAP_DAYS = 90                 # a tag unused for this long counts as "returning"
TAG = re.compile(r"#([A-Za-z][\w-]+)")
SUBJECT_ID = re.compile(r"(?:^Subject |/subjects/)(\d{6,})")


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


def upload_dates(df, week_end):
    """Estimated upload month for each subject ID, using only comments before week_end.

    Zooniverse numbers subjects in upload order, so a subject was uploaded no later than the
    first Talk discussion of any subject with the same or a higher ID. This gives an upper bound
    for the upload date (and so the data date) of every subject ID."""
    d = df[df.timestamp < week_end]
    sid = d.discussion_title.str.extract(r"^Subject (\d+)$")[0].dropna().astype(int)
    first = d.loc[sid.index].assign(sid=sid).groupby("sid").timestamp.min().sort_index()
    bound = first[::-1].cummin()[::-1]

    def lookup(x):
        i = bound.index.searchsorted(x)
        return None if i >= len(bound) else bound.iloc[i]
    return lookup


def subjects_in(text):
    return sorted({int(m) for m in SUBJECT_ID.findall(text)}
                  | {int(m) for m in re.findall(r"\bsubject\s+(\d{8,9})\b", text, re.I)})


def latest_upload(current, lookup):
    """Upload month of the newest subject discussed this week, or "unknown"."""
    dates = [lookup(s) for s in subjects_in(" ".join(current.discussion_title))]
    dates = [d for d in dates if d is not None]
    return f"{max(dates):%Y-%m}" if dates else "unknown"


def tag_history(df, current, start, lookup):
    """One line per #tag used this week: uses, volunteers, NEW / RETURNING / ONGOING status,
    and the upload months of the subjects tagged this week."""
    norm = _normalizer(t for ts in df["tags"] for t in ts)
    rows = df[["timestamp", "tags", "url", "comment_user_id"]].explode("tags").dropna(subset=["tags"])
    rows["tag"] = rows["tags"].map(norm)
    before = rows[rows.timestamp < start]
    now = rows[rows.index.isin(current.index)]

    subs = {}
    for r in current.itertuples():
        ids = subjects_in(r.discussion_title + " " + r.comment_body)
        for t in {norm(x) for x in r.tags}:
            subs.setdefault(t, set()).update(ids)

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
        months = sorted({f"{lookup(s):%Y-%m}" for s in subs.get(tag, ()) if lookup(s) is not None})
        if months:
            line += f"; subjects tagged this week uploaded {months[0]}" + (f" to {months[-1]}" if len(months) > 1 else "")
        lines.append((0 if status.startswith("NEW") else 1 if status.startswith("RET") else 2, -len(g), line))
    return "\n".join(l for *_, l in sorted(lines)) or "(no tags this week)"


def format_comments(d, lookup, labels):
    """One block per comment, with the full text and the estimated upload month of each subject
    it is about. Commenters get anonymous labels (V1, V2, ...) so volunteers can be counted without names."""
    out = []
    for r in d.itertuples():
        who = labels.setdefault(r.comment_user_id, f"V{len(labels) + 1}")
        body = re.sub(r"\s+", " ", r.comment_body).strip()
        subs = subjects_in(r.discussion_title + " " + r.comment_body)
        dates = [f"{s}: uploaded by about {lookup(s):%Y-%m}" for s in subs if lookup(s) is not None]
        note = f"\n(subject upload estimate: {'; '.join(dates)})" if dates else ""
        out.append(f"[{r.timestamp:%Y-%m-%d}] {who} | {r.board_title} | {r.discussion_title} | {r.url}{note}\n{body}")
    return "\n\n".join(out)


def fix_links(summary, d):
    """Correct comment links whose comment number exists in the input but whose path is wrong.
    Returns the corrected summary and the number of links fixed."""
    url = {int(c): u for c, u in zip(d.comment_id, d.url)}
    n = 0

    def repl(m):
        nonlocal n
        cid = int(m.group(2))
        if cid in url and m.group(0) != url[cid]:
            n += 1
            return url[cid]
        return m.group(0)
    out = re.sub(r"https://www\.zooniverse\.org/projects/zooniverse/gravity-spy/talk/(\d+/\d+)\?comment=(\d+)", repl, summary)
    return out, n

#!/usr/bin/env python3
"""Link credit-card mentions in blog posts to their /cards/ pages, and point
"Apply Now" buttons at the card they follow.

    python3 link_cards.py            # dry run: report only, writes nothing
    python3 link_cards.py --apply    # write the changes

Only the post body is scanned: the text between <article class="post-content"
and the next </article> in posts/*.html. The site header, sidebar
and footer are never touched. The raw HTML is scanned tag by tag (no
re-serializing parser); only matched spans are edited and every other byte is
left as is.

Rules
- Terms match case-insensitively on whole words, longest first across all
  cards. A span taken by a longer term can't be matched again by a shorter one
  (so "Scotiabank Gold Amex" is never read as "Scotiabank Amex").
- Trademark marks between or after words (™ ® * †, or as entities) and &nbsp;
  are allowed, so "Scotiabank Passport™ Visa Infinite*" matches.
- New links: the first body mention of each card, plus every mention inside an
  h1-h6 heading. Mentions already inside any <a> are never wrapped.
- Existing links whose whole anchor text is one of a card's terms get that
  card's URL (all of them in the file).
- Apply buttons: an <a> whose text is "Apply now" (or a button-classed <a> with
  "Apply" CTA text) gets the URL of the last card mentioned above it. If none,
  it's flagged and left alone. An Apply "button" that isn't a link (a button
  div with no <a>) gets its text wrapped in a wp-block-button__link <a> to that
  card, opening in a new tab; with no card above it, it's flagged.
- The post's own title (h1.post-title) is never linked.
- Apply-CTA links: a card name in a block that has an apply call-to-action
  ("click here/below to apply", "apply here/now/below", "... to apply"), or in
  the block just before or after it, is linked too, on top of first-mention and
  heading links. Blocks are the direct children of the post's article-body;
  empty ones (spacers, empty <p>) are skipped when finding the neighbour, but a
  <hr> stops the search. A card-like name there with no page in the map is
  FLAGGED and left unlinked.
- A trademark mark in its own <sup> (Marriott Bonvoy<sup>®</sup> American
  Express) doesn't break a name; any other tag does.
- Section openers: a bold (<strong>/<b>) card name that opens a per-card
  section is linked like a mini-heading. All of these must hold:
    * it is at the start of a top-level <p> (not in a list item), after at most
      a short non-bold lead-in ("The ", "With the ", up to 3 words / 20
      characters) with no bullet glyph;
    * real sentence text follows it in the same <p> (no bold-only paragraphs,
      no "Card Name:" labels);
    * the <p> starts a section: the previous block is a heading, an image or an
      image caption, not a body paragraph;
    * that previous block isn't a heading that already links the same card, or
      a closing/summary heading ("My Thoughts", "The Bottom Line", "Final
      Thoughts", "Conclusion", "Summary", "The Verdict", "Wrapping Up").
  At most once per card per post, and never a mention another rule already
  links.
- Image-anchored sections: in a <p> that directly follows an image (or an
  image plus its caption), the first card mention in the paragraph is linked,
  bold or not, wherever it sits. Skipped when the nearest heading above is a
  closing/summary heading or already names that card; at most once per card
  per post.
- List items: in an <li>, or a <p> that starts with a bullet glyph (•), the
  first mention of each card per list is linked. A "list" is the enclosing
  <ul>/<ol>, or a run of consecutive bullet paragraphs.
- No mention is ever linked twice; every rule skips mentions already linked.
- Miss check: every card-like mention left outside a card link is listed under
  "UNLINKED card-like mentions".
"""
import glob
import html
import os
import re
import sys

BASE = "https://thecanadianjetsetter.com/cards/"
CARD_MAP = [
    ("amex-aeroplan-reserve", ["American Express Aeroplan Reserve Card", "American Express Aeroplan Reserve",
                               "Amex Aeroplan Reserve", "Aeroplan Reserve Card", "Aeroplan Reserve"]),
    ("amex-aeroplan", ["American Express Aeroplan Card", "Amex Aeroplan Card", "American Express Aeroplan",
                       "Amex Aeroplan"]),
    # "The Platinum Card" is left out on purpose: posts use it for the Scotiabank Platinum too
    ("amex-platinum", ["American Express Platinum", "Amex Platinum"]),
    ("amex-cobalt", ["American Express Cobalt Card", "American Express Cobalt", "Amex Cobalt",
                     "Cobalt Card", "Cobalt"]),
    # no bare "Gold" / "Gold Card": too generic, and it collides with Scotiabank Gold
    ("amex-gold-rewards", ["American Express Gold Rewards Card", "American Express Gold Rewards",
                           "Amex Gold Rewards", "Gold Rewards Card", "Gold Rewards",
                           "American Express Gold Card", "American Express Gold", "Amex Gold Card", "Amex Gold"]),
    ("marriott-bonvoy-amex", ["Marriott Bonvoy American Express Card", "Marriott Bonvoy American Express",
                              "Marriott Bonvoy Amex", "Marriott Bonvoy Card", "Bonvoy Amex"]),
    ("hilton-honors-amex", ["Hilton Honors American Express Card", "Hilton Honors American Express",
                            "Hilton Honors Amex", "Hilton Honors Card", "Hilton Amex", "Amex Hilton"]),
    ("scotiabank-passport-visa-infinite-privilege", ["Scotiabank Passport Visa Infinite Privilege",
                                                     "Passport Visa Infinite Privilege"]),
    ("scotiabank-passport-visa-infinite-plus", ["Scotiabank Passport Visa Infinite Plus",
                                                "Scotiabank Passport Visa Infinite +", "Passport Visa Infinite +",
                                                "Scotiabank Passport Visa Infinite", "Passport Visa Infinite",
                                                "Scotiabank Passport"]),
    # no "Gold Amex": ambiguous between Scotiabank Gold and Amex Gold Rewards
    ("scotiabank-gold-amex", ["Scotiabank Gold American Express", "Scotia Gold Amex", "Scotiabank Gold Amex",
                              "Scotiabank Gold", "Scotia Gold"]),
    ("scotiabank-platinum-amex", ["Scotiabank Platinum American Express", "Scotia Platinum Amex",
                                  "Scotiabank Platinum Amex", "Scotiabank Platinum"]),
    ("scotiabank-amex", ["Scotiabank American Express Card", "Scotiabank Amex", "Scotia Amex"]),
]
URL = {slug: BASE + slug + "/" for slug, _ in CARD_MAP}

# Terms that must not match when the next word names a different card:
# "American Express Aeroplan Business Reserve Card" / "Amex Aeroplan Reserve" are
# not the base Aeroplan card. The next word is checked across spaces and marks.
NOT_FOLLOWED_BY = {
    "American Express Aeroplan": ("Reserve", "Business"),
    "Amex Aeroplan": ("Reserve", "Business"),
    # the Aeroplan Reserve Business card has no page
    "Aeroplan Reserve": ("Business",),
    "Amex Aeroplan Reserve": ("Business",),
    "American Express Aeroplan Reserve": ("Business",),
}

SYMC = r"(?:[™®*†]|&reg;|&trade;|&#174;|&#8482;|&#x[aA][eE];)"
# a mark alone in a <sup>: <sup>®</sup>
SUPMARK = r"<sup\b[^>]*>\s*" + SYMC + r"+\s*</sup>"
SYM = r"(?:" + SYMC + "|" + SUPMARK + ")"
SPACE = r"(?:\s|&nbsp;|&#160;| )+"


def term_regex(term):
    words = term.split()
    # words are separated by spaces, or by a mark with no space ("Bonvoy®American")
    body = ("(?:" + SYM + "*" + SPACE + "|" + SYM + "+)").join(re.escape(w) for w in words)
    return body + SYM + "*"


# (pattern, slug, term), longest term first across all cards
def guard(term):
    words = NOT_FOLLOWED_BY.get(term)
    if not words:
        return ""
    return r"(?!(?:" + SYM + "|" + SPACE + r")*(?:" + "|".join(words) + r")(?![\w]))"


TERMS = sorted(((re.compile(r"(?<![\w])" + term_regex(t) + r"(?![\w])" + guard(t), re.I), slug, t)
                for slug, terms in CARD_MAP for t in terms), key=lambda x: -len(x[2]))

START_MARK = 'class="post-content"'
END_MARK = "</article>"  # first </article> after the body start
TOKEN = re.compile(r"(?P<mark>" + SUPMARK + r")|<!--.*?-->|<[^>]*>", re.S)
VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}
CTA = re.compile(r"\bto\s+apply\b|\bapply\s+(?:here|now|below)\b", re.I)
TAGNAME = re.compile(r"<\s*(/?)\s*([a-zA-Z0-9]+)")
ATTR = lambda name: re.compile(r'\b' + name + r'\s*=\s*("([^"]*)"|\'([^\']*)\')', re.I)
HREF, CLASS = ATTR("href"), ATTR("class")
APPLY_TEXT = re.compile(r"apply\s*now", re.I)
APPLY_CTA = re.compile(r"^\W*apply(\s+(now|today|here|for\s+(the|this)\s+card))?\W*$", re.I)
DEFAULT_ATTRS = 'style="font-weight:bold;text-decoration:underline;" target="_blank" rel="noopener"'


def attr(tag, rx):
    m = rx.search(tag)
    return None if not m else (m.group(2) if m.group(2) is not None else m.group(3))


def plain(s):
    """Visible text of an HTML fragment, normalized."""
    t = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\s+", " ", t).strip()


def card_of_anchor_text(text):
    """Slug if the whole anchor text is one of a card's terms, else None."""
    t = text.strip(" \t\n.,:;!? ")
    for rx, slug, _ in TERMS:
        m = rx.fullmatch(t)
        if m:
            return slug
    return None


# Qualifiers pulled into a link from the same text node, with only spaces or
# &nbsp; between them and the card name (never across a tag or punctuation).
GAP = r"(?:[ \t\n]|&nbsp;|&#160;|\u00a0)+"
BEFORE = re.compile(r"(?<![\w&#;])(amex|american" + GAP + r"express)" + GAP + r"$", re.I)
AFTER = re.compile(r"^" + GAP + r"card(?![\w])", re.I)
ENDS_WITH_CARD = re.compile(r"card" + SYM + r"*$", re.I)
# right after a trademark mark, "Card" may follow with no space ("Express®Card")
ENDS_WITH_MARK = re.compile(SYM + r"$")
AFTER_MARK = re.compile(r"^(?:" + GAP + r")?card(?![\w])", re.I)


def expand(src, mt):
    """Widen a match to the full natural name: a leading "Amex"/"American
    Express" and a trailing "Card", taken only from the same text node."""
    s, e = mt["start"], mt["end"]
    b = BEFORE.search(src[mt["run_start"]:s])
    if b:
        s = mt["run_start"] + b.start()
    if not ENDS_WITH_CARD.search(src[mt["start"]:mt["end"]]):
        after = AFTER_MARK if ENDS_WITH_MARK.search(src[mt["start"]:mt["end"]]) else AFTER
        a = after.match(src[e:mt["run_end"]])
        if a:
            e += a.end()
    return s, e


OPENER_LEAD_CHARS, OPENER_LEAD_WORDS = 20, 3
BULLETS = re.compile(r"[•·‣◦▪●\-–—*]")
SECTION_START = re.compile(r"^(h[1-6]|img|figure|picture)$")
CLOSING_HEADING = re.compile(r"my thoughts|bottom line|final thoughts|conclusion|summary|the verdict|wrapping up",
                             re.I)
CAPTION_CLASS = re.compile(r'class="[^"]*\b(article-img-caption|wp-element-caption)\b')


def is_section_opener(src, r, mt, s):
    """Bold card name opening a per-card section (see the Rules above)."""
    para, bold = mt["para"], mt["bold"]
    if not para or not bold or para[2] != "p" or mt["in_li"] or bold[0] < para[0]:
        return False
    p_el = r["elems"].get(para[0])
    if p_el is None or p_el.get("end") is None:
        return False
    # 1. short lead-in, no bullet, no earlier bold run
    lead_html = src[para[1]:bold[0]]
    lead = plain(lead_html)
    if len(lead) > OPENER_LEAD_CHARS or len(lead.split()) > OPENER_LEAD_WORDS or BULLETS.search(lead):
        return False
    if re.search(r"<(strong|b)\b", lead_html, re.I):
        return False
    if plain(src[bold[1]:s]) != "":
        return False  # the name must open the bold text
    # 2. real sentence text after the bold run, and not a "Name:" label
    bold_close = src.find("</" + bold[2], s)
    para_close = src.find("</p>", s)
    if bold_close < 0 or para_close < 0 or bold_close > para_close:
        return False
    bold_text = plain(src[bold[1]:bold_close])
    after = plain(src[src.find(">", bold_close) + 1:para_close])
    if bold_text.endswith(":") or after.startswith(":") or len(re.findall(r"[A-Za-z]{2,}", after)) < 3:
        return False
    # 3. the previous sibling element (skipping empty spacers, not images) starts a section
    sibs = p_el["parent"]["children"]
    j = next(k for k, c in enumerate(sibs) if c is p_el) - 1
    while j >= 0:
        c = sibs[j]
        inner = src[c["start"]:c["end"]] if c.get("end") else ""
        if plain(inner) or SECTION_START.match(c["name"]) or "<img" in inner.lower() or c["name"] == "hr":
            break
        j -= 1
    if j < 0:
        return False
    prev = sibs[j]
    prev_html = src[prev["start"]:prev["end"]]
    is_caption = prev["name"] in ("p", "figcaption") and CAPTION_CLASS.search(prev["tag"])
    is_image = prev["name"] in ("img", "figure", "picture") or (not plain(prev_html) and "<img" in prev_html.lower())
    is_heading = re.fullmatch(r"h[1-6]", prev["name"]) is not None
    if not (is_heading or is_caption or is_image):
        return False
    # 4. not under a closing/summary heading (a conclusion isn't a per-card section)
    if is_heading and CLOSING_HEADING.search(plain(prev_html)):
        return False
    # 5. not right under a heading that already links this card
    if is_heading and any(prev["start"] <= m["start"] < prev["end"] and m["slug"] == mt["slug"]
                          for m in r["mentions"]):
        return False
    return True


def prev_sibling(src, el):
    """Previous non-empty sibling element (spacers skipped; images count)."""
    sibs = el["parent"]["children"]
    j = next(k for k, c in enumerate(sibs) if c is el) - 1
    while j >= 0:
        c = sibs[j]
        inner = src[c["start"]:c["end"]] if c.get("end") else ""
        if plain(inner) or SECTION_START.match(c["name"]) or "<img" in inner.lower() or c["name"] == "hr":
            return c
        j -= 1
    return None


def is_image(src, el):
    if el is None or el.get("end") is None:
        return False
    inner = src[el["start"]:el["end"]]
    return el["name"] in ("img", "figure", "picture") or (not plain(inner) and "<img" in inner.lower())


def is_caption(el):
    return el is not None and el["name"] in ("p", "figcaption") and CAPTION_CLASS.search(el["tag"]) is not None


def follows_image(src, r, mt):
    """The mention's <p> directly follows an image, or an image plus its caption."""
    para = mt["para"]
    if not para or para[2] != "p" or mt["in_li"]:
        return False
    el = r["elems"].get(para[0])
    if el is None or el.get("end") is None:
        return False
    prev = prev_sibling(src, el)
    if is_caption(prev):
        prev = prev_sibling(src, prev)
    return is_image(src, prev)


BULLET_START = re.compile(r"^[\s\u00a0]*[•▪●◦]")


def list_key(src, r, mt):
    """(kind, id) of the list the mention sits in, or None."""
    para = mt["para"]
    if not para:
        return None
    el = r["elems"].get(para[0])
    if el is None:
        return None
    if mt["in_li"]:
        while el is not None and el.get("name") not in ("ul", "ol", "#root"):
            el = el.get("parent")
        return ("li", el["start"]) if el is not None and el.get("name") in ("ul", "ol") else None
    if para[2] != "p" or not BULLET_START.match(html.unescape(re.sub(r"<[^>]+>", "", src[para[1]:mt["start"]]))):
        return None
    # group consecutive bullet paragraphs into one list
    sibs = el["parent"]["children"]
    k = next(i for i, c in enumerate(sibs) if c is el)
    while k > 0:
        c = prev_sibling(src, sibs[k])
        if c is None or c["name"] != "p" or not BULLET_START.match(plain(src[c["start"]:c["end"]]) or ""):
            break
        k = next(i for i, x in enumerate(sibs) if x is c)
    return ("bullet-p", sibs[k]["start"])


def find_mentions(text):
    """Longest-first, non-overlapping card matches in one text run."""
    taken, out = [], []
    for rx, slug, term in TERMS:
        for m in rx.finditer(text):
            s, e = m.span()
            if any(s < te and ts < e for ts, te in taken):
                continue
            taken.append((s, e))
            out.append((s, e, slug, term))
    return sorted(out)


def scan(src):
    """Walk the post body; return mentions, anchors and non-link apply buttons."""
    a0 = src.find(START_MARK)
    a1 = src.find(END_MARK, a0) if a0 >= 0 else -1
    if a0 >= 0 and a1 < 0:
        a1 = src.find("</article>", a0)
    if a0 < 0 or a1 < 0:
        return None
    a0 = src.find(">", a0) + 1
    mentions, anchors, fake_buttons = [], [], []
    heading = None      # (tag, start) while inside h1-h6
    anchor = None       # dict while inside <a>
    skip = 0            # inside script/style
    block_stack = []    # open divs/p with button-ish classes: (start, class)
    # top-level blocks: direct children of the article-body container
    cb = src.find('class="article-body"', a0, a1)
    body_open = src.find(">", cb) + 1 if cb >= 0 else a0
    blocks, depth, body_done = [], 0, False
    para_stack, bold_stack = [], []   # open <p>/<li> and <strong>/<b>: (start, open_end)
    # light element tree, so a paragraph's previous sibling can be found
    root = dict(name="#root", children=[])
    open_elems, elems = [root], {}
    pos = a0
    for m in TOKEN.finditer(src, a0, a1):
        if m.group("mark"):
            continue  # <sup>®</sup> stays part of the text run
        # text run before this tag
        if m.start() > pos and not skip:
            text = src[pos:m.start()]
            blk = len(blocks) - 1 if depth > 0 and not body_done else None
            for s, e, slug, term in find_mentions(text):
                mentions.append(dict(start=pos + s, end=pos + e, slug=slug, term=term,
                                     heading=heading, in_anchor=anchor is not None,
                                     run_start=pos, run_end=m.start(), block=blk,
                                     para=para_stack[-1] if para_stack else None,
                                     bold=bold_stack[-1] if bold_stack else None,
                                     in_li=any(x[2] == "li" for x in para_stack)))
        pos = m.end()
        tag = m.group(0)
        if tag.startswith("<!--"):
            continue
        tm = TAGNAME.match(tag)
        if not tm:
            continue
        closing, name = tm.group(1) == "/", tm.group(2).lower()
        if name in VOID or tag.endswith("/>"):
            if not closing:
                rec = dict(start=m.start(), end=m.end(), name=name, tag=tag, parent=open_elems[-1], children=[])
                open_elems[-1]["children"].append(rec)
        elif closing:
            for k in range(len(open_elems) - 1, 0, -1):
                if open_elems[k]["name"] == name:
                    for rec in open_elems[k:]:
                        rec["end"] = m.end() if rec is open_elems[k] else m.start()
                    del open_elems[k:]
                    break
        else:
            rec = dict(start=m.start(), end=None, name=name, tag=tag, parent=open_elems[-1], children=[])
            open_elems[-1]["children"].append(rec)
            open_elems.append(rec)
            elems[m.start()] = rec
        if m.start() >= body_open and not body_done:
            if name in VOID or tag.endswith("/>"):
                if depth == 0 and not closing:
                    blocks.append(dict(start=m.start(), end=m.end(), name=name, tag=tag))
            elif closing:
                depth -= 1
                if depth == 0:
                    blocks[-1]["end"] = m.end()
                elif depth < 0:
                    body_done = True
            else:
                if depth == 0:
                    blocks.append(dict(start=m.start(), end=None, name=name, tag=tag))
                depth += 1
        if name in ("p", "li"):
            if closing:
                para_stack.pop() if para_stack else None
            else:
                para_stack.append((m.start(), m.end(), name))
        elif name in ("strong", "b"):
            if closing:
                bold_stack.pop() if bold_stack else None
            else:
                bold_stack.append((m.start(), m.end(), name))
        if name in ("script", "style"):
            skip += -1 if closing else 1
            skip = max(skip, 0)
        elif re.fullmatch(r"h[1-6]", name):
            # the post's own title (h1.post-title) is never linked
            is_title = name == "h1" and re.search(r"\bpost-title\b", attr(tag, CLASS) or "")
            heading = None if closing else (name, m.start(), bool(is_title))
        elif name == "a":
            if not closing:
                anchor = dict(start=m.start(), open_end=m.end(), tag=tag, heading=heading)
            elif anchor:
                anchor["inner"] = src[anchor["open_end"]:m.start()]
                anchor["end"] = m.end()
                anchors.append(anchor)
                anchor = None
        elif name in ("div", "p", "span", "button"):
            if not closing:
                cls = attr(tag, CLASS) or ""
                block_stack.append((m.start(), name, cls, m.end()))
            else:
                while block_stack:
                    s, n, cls, open_end = block_stack.pop()
                    if n == name:
                        inner = src[s:m.end()]
                        if (name == "button" or re.search(r"btn|button|apply", cls, re.I)) \
                                and "<a" not in inner.lower() and APPLY_TEXT.search(plain(inner)):
                            # nested button wrappers: keep only the innermost
                            if not any(s <= b["start"] and b["end"] <= m.end() for b in fake_buttons):
                                fake_buttons.append(dict(start=s, end=m.end(), html=inner,
                                                         text_start=open_end, text_end=m.start()))
                        break
    blocks = [b for b in blocks if b["end"] is not None]
    for b in blocks:
        b["text"] = plain(src[b["start"]:b["end"]])
    return dict(a0=a0, a1=a1, mentions=mentions, anchors=anchors, fake_buttons=fake_buttons, blocks=blocks,
                elems=elems)


def cta_blocks(blocks):
    """Block index -> the apply CTA text that makes it linkable."""
    out = {}

    def neighbour(i, step):
        j = i + step
        while 0 <= j < len(blocks) and not blocks[j]["text"] and blocks[j]["name"] != "hr":
            j += step
        return j if 0 <= j < len(blocks) and blocks[j]["name"] != "hr" else None

    def is_buttons(j):
        return re.search(r'class="[^"]*wp-block-buttons', blocks[j]["tag"]) is not None

    for i, b in enumerate(blocks):
        m = CTA.search(b["text"])
        if not m:
            continue
        for j in (i, neighbour(i, -1), neighbour(i, 1)):
            if j is not None:
                out.setdefault(j, b["text"][:60])
        # a CTA followed by a row of button groups covers the whole row
        j = neighbour(i, 1)
        while j is not None and is_buttons(j):
            out.setdefault(j, b["text"][:60])
            j = neighbour(j, 1)
            if j is not None and not is_buttons(j):
                break
    return out


# Miss check: card-like mentions outside our card links
_B = r"(?:American[ \u00a0]+Express|(?i:amex)|Scotiabank|Scotia)"
_P = r"(?:Platinum|Gold|Cobalt|Aeroplan|Reserve|Passport|Visa[ \u00a0]+Infinite|Bonvoy|Hilton)"
_SEP = r"[\s®™*†]+"
_W = r"[A-Za-z][\w'’+&-]*"
_NEAR = r"(?:" + _SEP + _W + r"){0,2}?" + _SEP          # up to 2 words between
_CARD = r"(?:(?:" + _SEP + _W + r"){0,3}?" + _SEP + r"(?i:card)\b)?"  # run on to "Card" if close
_ALONE = (r"(?:Cobalt|Passport|Visa[ \u00a0]+Infinite|Aeroplan[ \u00a0]+Reserve|Gold[ \u00a0]+Rewards|"
          r"(?:Platinum|Gold|Aeroplan|Bonvoy|Hilton[ \u00a0]+Honors)[ \u00a0®™*†]*(?i:card))")
# keep reading the rest of a card name, so "American Express Aeroplan Business
# Reserve Card" is reported whole, not cut off at "Aeroplan"
_EXT = (r"(?:" + _SEP + r"(?:Aeroplan|Reserve|Business|Privilege|Plus|\+|Visa|Infinite|Gold|Platinum|"
        r"Rewards|Honors|Bonvoy|Passport|Cobalt|Card|Cards)(?![\w]))*")
_PRE = r"(?:(?:Marriott|Hilton)" + _SEP + r")?"
CARD_LIKE = re.compile(r"(?<!\w)(?:" + _B + _NEAR + _P + _EXT + _CARD + "|" + _PRE + _P + _NEAR + _B + _EXT + _CARD
                       + "|" + _PRE + _ALONE + _EXT + r")(?!\w)")


def mapped_slug(phrase):
    for rx, slug, _ in TERMS:
        if rx.search(phrase):
            return slug
    return None
CARD_LINK = re.compile(r'<a\b[^>]*href="' + re.escape(BASE) + r'[^"]*"[^>]*>.*?</a>', re.S)
INLINE = re.compile(r"</?(?:strong|b|em|i|u|sup|sub|span|a|mark|small)\b[^>]*>", re.I)


def card_like(fragment):
    t = CARD_LINK.sub(" \u27c2 ", fragment)   # linked names can't be counted
    t = INLINE.sub("", t)
    t = html.unescape(re.sub(r"<[^>]+>", "\n", t))
    return [re.sub(r"\s+", " ", m.group(0)) for m in CARD_LIKE.finditer(t)]


def link_attrs(src, anchors):
    """Styling copied from a representative in-body text link, else the default."""
    for a in anchors:
        cls = attr(a["tag"], CLASS) or ""
        if a["heading"] or re.search(r"btn|button", cls, re.I):
            continue
        if not plain(a["inner"]) or "<img" in a["inner"].lower():
            continue
        keep = []
        for name in ("class", "style", "target", "rel"):
            v = attr(a["tag"], ATTR(name))
            if v is not None:
                keep.append(f'{name}="{v}"')
        if keep:
            return " ".join(keep), f'copied from {a["tag"]}'
    return DEFAULT_ATTRS, "default (no in-body link to copy)"


def process(path, apply, examples):
    src = open(path, encoding="utf-8").read()
    r = scan(src)
    name = os.path.basename(path)
    if r is None:
        return dict(file=name, error="post-content markers not found", lines=[], counts={})
    edits, lines = [], []
    counts = dict(new_body=0, new_heading=0, href_swap=0, href_ok=0, apply_set=0, apply_ok=0, apply_wrapped=0, flagged=0, new_cta=0,
                  unlinked=0, unmapped=0, cta_unmapped=0, new_opener=0,
                  new_image=0, new_list_li=0, new_list_p=0)
    attrs, attrs_src = link_attrs(src, r["anchors"])

    # existing card links
    card_anchor_spans = []
    for a in r["anchors"]:
        slug = card_of_anchor_text(plain(a["inner"]))
        if not slug:
            continue
        card_anchor_spans.append((a["start"], a["end"]))
        href = attr(a["tag"], HREF)
        where = "heading" if a["heading"] else "body"
        if examples.get("body_link") is None and not a["heading"]:
            examples["body_link"] = (name, a["start"], a["tag"] + a["inner"] + "</a>")
        if href == URL[slug]:
            counts["href_ok"] += 1
            lines.append(f'  [existing link, {where}] "{plain(a["inner"])}" href already {URL[slug]}')
            continue
        hm = HREF.search(a["tag"])
        if hm:
            new_tag = a["tag"][:hm.start()] + f'href="{URL[slug]}"' + a["tag"][hm.end():]
        else:
            new_tag = a["tag"][:-1].rstrip() + f' href="{URL[slug]}">'
        edits.append((a["start"], a["start"] + len(a["tag"]), new_tag))
        counts["href_swap"] += 1
        lines.append(f'  [existing link -> href swap, {where}] "{plain(a["inner"])}": {href} -> {URL[slug]}')

    # new links around plain-text mentions
    ctas = cta_blocks(r["blocks"])
    linked_body, opened = set(), set()
    first_in_para = {}
    for m_ in r["mentions"]:
        if m_["para"] and not (m_["heading"] and m_["heading"][2]):
            first_in_para.setdefault(m_["para"][0], m_["start"])
    list_seen = set()   # (list key, slug) already handled
    image_linked = set()  # cards already linked by the image-anchored rule
    # section headings in the body (the post title excluded), for the image guards
    headings = [h for h in re.finditer(r"<(h[1-6])\b[^>]*>(.*?)</\1>", src[r["a0"]:r["a1"]], re.S | re.I)
                if "post-title" not in h.group(0)[:120]]
    heading_spans = [(r["a0"] + h.start(), r["a0"] + h.end(), plain(h.group(2))) for h in headings]

    def image_guard_ok(mt):
        above = [h for h in heading_spans if h[1] <= mt["start"]]
        if above:
            hs, he, htext = above[-1]
            if CLOSING_HEADING.search(htext):
                return False
            if any(hs <= m_["start"] < he and m_["slug"] == mt["slug"] for m_ in r["mentions"]):
                return False
        return mt["slug"] not in image_linked
    for mt in r["mentions"]:
        matched = src[mt["start"]:mt["end"]]
        if mt["heading"] and not mt["heading"][2] and examples.get("heading") is None:
            hs = mt["heading"][1]
            he = src.find("</" + mt["heading"][0], hs)
            examples["heading"] = (name, hs, src[hs:src.find(">", he) + 1])
        lk = list_key(src, r, mt) if not mt["heading"] else None
        if mt["in_anchor"] or (mt["heading"] and mt["heading"][2]):
            if lk:
                list_seen.add((lk, mt["slug"]))
            continue
        if mt["heading"]:
            kind, key = f'heading <{mt["heading"][0]}>', "new_heading"
        elif mt["slug"] not in linked_body:
            linked_body.add(mt["slug"])
            kind, key = "body, first mention", "new_body"
            if examples.get("body_mention") is None:
                ctx = src[max(0, mt["start"] - 120):mt["end"] + 60]
                examples["body_mention"] = (name, mt["start"], ctx)
        elif mt["block"] in ctas:
            kind, key = f'APPLY-CTA (near "{ctas[mt["block"]]}")', "new_cta"
        elif mt["slug"] not in opened and is_section_opener(src, r, mt, expand(src, mt)[0]):
            kind, key = "SECTION OPENER", "new_opener"
        elif mt["para"] and first_in_para.get(mt["para"][0]) == mt["start"] and follows_image(src, r, mt) \
                and image_guard_ok(mt):
            kind, key = "IMAGE-ANCHORED", "new_image"
            image_linked.add(mt["slug"])
        elif lk and (lk, mt["slug"]) not in list_seen:
            kind, key = f"LIST ITEM <{'li' if lk[0] == 'li' else 'bullet p'}>", \
                "new_list_li" if lk[0] == "li" else "new_list_p"
        else:
            if lk:
                list_seen.add((lk, mt["slug"]))
            continue
        if lk:
            list_seen.add((lk, mt["slug"]))
        if key == "new_opener":
            opened.add(mt["slug"])   # at most one section-opener link per card
        s, e = expand(src, mt)
        text = src[s:e]
        edits.append((s, e, f'<a href="{URL[mt["slug"]]}" {attrs}>{text}</a>'))
        counts[key] += 1
        grown = f' (matched "{plain(matched)}")' if (s, e) != (mt["start"], mt["end"]) else ""
        lines.append(f'  [new link, {kind}] link text: "{plain(text)}"{grown} -> {URL[mt["slug"]]}')

    # apply buttons: link-type
    def card_above(pos):
        prev = [m for m in r["mentions"] if m["end"] <= pos]
        return prev[-1]["slug"] if prev else None

    for a in r["anchors"]:
        text = plain(a["inner"])
        cls = attr(a["tag"], CLASS) or ""
        is_btn = APPLY_TEXT.search(text) or (re.search(r"btn|button|apply", cls, re.I) and APPLY_CTA.match(text))
        if not is_btn:
            continue
        if examples.get("apply") is None:
            examples["apply"] = (name, a["start"], a["tag"] + a["inner"] + "</a>")
        href = attr(a["tag"], HREF)
        slug = card_above(a["start"])
        if not slug:
            counts["flagged"] += 1
            lines.append(f'  [APPLY BUTTON] "{text}" href={href} -> FLAGGED: no card above it, unchanged')
            continue
        if href == URL[slug]:
            counts["apply_ok"] += 1
            lines.append(f'  [APPLY BUTTON] "{text}" href already {URL[slug]} (card: {slug})')
            continue
        hm = HREF.search(a["tag"])
        new_tag = (a["tag"][:hm.start()] + f'href="{URL[slug]}"' + a["tag"][hm.end():]) if hm \
            else a["tag"][:-1].rstrip() + f' href="{URL[slug]}">'
        edits.append((a["start"], a["start"] + len(a["tag"]), new_tag))
        counts["apply_set"] += 1
        lines.append(f'  [APPLY BUTTON] "{text}" href={href} -> card: {slug} -> {URL[slug]}')

    # apply "buttons" that aren't links
    for b in r["fake_buttons"]:
        if examples.get("apply") is None:
            examples["apply"] = (name, b["start"], b["html"])
        slug = card_above(b["start"])
        if not slug:
            counts["flagged"] += 1
            lines.append(f'  [APPLY BUTTON, NOT A LINK] "{plain(b["html"])}" -> FLAGGED: no card above it, unchanged')
            continue
        # wrap the button's text in a WordPress button link, inside the existing wrapper
        inner = src[b["text_start"]:b["text_end"]]
        lead = len(inner) - len(inner.lstrip())
        ts, te = b["text_start"] + lead, b["text_start"] + len(inner.rstrip())
        edits.append((ts, te, f'<a class="wp-block-button__link wp-element-button" href="{URL[slug]}" '
                              f'target="_blank" rel="noreferrer noopener">{src[ts:te]}</a>'))
        counts["apply_wrapped"] += 1
        lines.append(f'  [APPLY BUTTON, NOT A LINK -> wrap in <a>] "{plain(b["html"])}" card: {slug} -> {URL[slug]} (new tab)')

    if edits and lines:
        lines.insert(0, f"  link styling: {attrs_src}")
    edits.sort()
    for i in range(1, len(edits)):
        if edits[i][0] < edits[i - 1][1]:
            raise SystemExit(f"{name}: overlapping edits at {edits[i - 1][:2]} / {edits[i][:2]}")
    # miss check: card-like mentions left outside card links, block by block
    misses = {}
    for i, b in enumerate(r["blocks"]):
        frag = src[b["start"]:b["end"]]
        for s0, e0, rep_ in sorted((e for e in edits if b["start"] <= e[0] and e[1] <= b["end"]), reverse=True):
            frag = frag[:s0 - b["start"]] + rep_ + frag[e0 - b["start"]:]
        for phrase in card_like(frag):
            key = (phrase, i in ctas)
            misses[key] = misses.get(key, 0) + 1
    if misses:
        lines.append("  UNLINKED card-like mentions:")
        for (phrase, near_cta), n in misses.items():
            counts["unlinked"] += n
            slug = mapped_slug(phrase)
            if slug:
                flag = f"  [in map: {slug}; later mention, not linked by the rules]"
            else:
                counts["unmapped"] += n
                flag = "  [NOT IN MAP]"
            if near_cta and not slug:
                counts["cta_unmapped"] += n
                flag += "  <- FLAGGED: next to an apply CTA, no card page"
            lines.append(f'    - "{phrase}"' + (f" x{n}" if n > 1 else "") + flag)

    if apply and edits:
        out = src
        for s, e, rep in reversed(edits):
            out = out[:s] + rep + out[e:]
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(out)
    return dict(file=name, lines=lines, counts=counts)


def main():
    apply = "--apply" in sys.argv[1:]
    root = os.path.dirname(os.path.abspath(__file__))
    files = sorted(glob.glob(os.path.join(root, "posts", "*.html")))
    print(("APPLY" if apply else "DRY RUN (nothing written)") + f": {len(files)} posts\n")
    examples, totals, touched = {}, {}, 0
    for p in files:
        res = process(p, apply, examples)
        if res.get("error"):
            print(f"{res['file']}: SKIPPED ({res['error']})")
            continue
        if res["lines"]:
            touched += any("[new link" in l or "APPLY BUTTON" in l or "existing link" in l for l in res["lines"])
            print(res["file"])
            print("\n".join(res["lines"]))
        for k, v in res["counts"].items():
            totals[k] = totals.get(k, 0) + v

    if not apply:
        print("\n=== Real examples from the posts ===")
        labels = [("heading", "Card heading"), ("body_link", "In-body card link (existing <a>)"),
                  ("body_mention", "In-body card mention (plain text, would be wrapped)"),
                  ("apply", "Apply button")]
        for key, label in labels:
            ex = examples.get(key)
            print(f"\n-- {label}:")
            print(f"   {ex[0]} @ char {ex[1]}\n   {ex[2].strip()}" if ex else "   none found in any post")

    print("\n=== Summary ===")
    print(f"posts with matches:            {touched} of {len(files)}")
    print(f"new links, body (first):       {totals.get('new_body', 0)}")
    print(f"new links, headings:           {totals.get('new_heading', 0)}")
    print(f"new links, apply-CTA rule:     {totals.get('new_cta', 0)}")
    print(f"new links, section openers:    {totals.get('new_opener', 0)}")
    print(f"new links, image-anchored:     {totals.get('new_image', 0)}")
    print(f"new links, list items <li>:    {totals.get('new_list_li', 0)}")
    print(f"new links, list items bullet-p:{totals.get('new_list_p', 0):>2}")
    print(f"existing links, href swapped:  {totals.get('href_swap', 0)}")
    print(f"existing links, already right: {totals.get('href_ok', 0)}")
    print(f"apply buttons, href set:       {totals.get('apply_set', 0)}")
    print(f"apply buttons, already right:  {totals.get('apply_ok', 0)}")
    print(f"dead apply buttons, linked:    {totals.get('apply_wrapped', 0)}")
    print(f"apply buttons, FLAGGED:        {totals.get('flagged', 0)}")
    print(f"card-like near CTA, FLAGGED:   {totals.get('cta_unmapped', 0)}")
    print(f"UNLINKED card-like mentions:   {totals.get('unlinked', 0)}"
          f"  ({totals.get('unmapped', 0)} not in the map)")


if __name__ == "__main__":
    main()

"""Conservative English diagnostic rules, not automated fact verification."""
import re

TOPICS = {
    "election": r"\b(midterms?|senate|congressional|election results|democratic control|republican control)\b",
    "iran_military": r"\b(iran(?:ian)?|ceasefire|retaliation|military escalation|u\.?s\.? military)\b",
    "oil_supply": r"\b(hormuz|tankers?|oil supply|shipping|crude oil|oil exports?|sanctions)\b",
    "political_transmission": r"\b(trump|congressional pressure|post-election)\b",
}
OPINION = re.compile(r"\b(i think|i believe|in my opinion|rumou?r|unconfirmed|maybe|could|might|opinion|analysis)\b", re.I)
EVENT = re.compile(r"\b(announc\w*|confirm\w*|launch\w*|attack\w*|strikes?|order\w*|says|said|report\w*|close[sd]?|halt\w*|win[s]?|won|vote[s]?|polls? open|impose\w*|lift\w*)\b", re.I)


def classify(text, trusted=False, links=()):
    topics = [name for name, pattern in TOPICS.items() if re.search(pattern, text, re.I)]
    if not topics:
        return {"relevance": "IRRELEVANT", "topics": [], "reason": "no_topic_match"}
    if not trusted:
        label, reason = "UNVERIFIED", "author_not_in_verified_allowlist"
    elif OPINION.search(text):
        label, reason = "RELEVANT_INDIRECT", "opinion_analysis_or_uncertain_language"
    elif EVENT.search(text) and links:
        label, reason = "RELEVANT_DIRECT", "trusted_source_link_and_event_language_requires_manual_audit"
    else:
        label, reason = "RELEVANT_INDIRECT", "topic_context_without_verified_new_event"
    return {"relevance": label, "topics": topics, "reason": reason}

"""Tech-stack extraction for job postings.

How the share of each technology is worked out:
  1. The posting is split into sections by its headings. Each section has a weight:
       title 3.0 · requirements / qualifications / "what you bring" 2.0 · responsibilities 1.5 ·
       plain body 1.0 · nice-to-have / bonus / preferred 0.6 ·
       about-the-company, benefits, equal-opportunity text 0 (ignored, it never names the stack).
     A line that says "nice to have", "a plus" or "bonus" counts as nice-to-have even inside requirements.
  2. Each technology gets the weight of its strongest mention plus a smaller amount for repeats
     (35% of each further mention, at most five), so one word repeated ten times cannot dominate.
  3. Scores become percentages that add up to exactly 100.
  4. Each technology is labelled required, preferred or mentioned, so the bars show what really matters.

Ambiguous words (React, Go, Spring, Swift, Rust, Spark, Ruby, Express ...) only count when written the
way the technology is written, so "react quickly", "go-to-market" or "spring 2026" are not counted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

REQUIRED = "required"
PREFERRED = "preferred"
MENTIONED = "mentioned"

TITLE_WEIGHT = 3.0
REQUIRED_WEIGHT = 2.0
DUTIES_WEIGHT = 1.5
BODY_WEIGHT = 1.0
PREFERRED_WEIGHT = 0.6
REPEAT_FACTOR = 0.35
MAX_REPEATS = 5
DEFAULT_LIMIT = 12


@dataclass(frozen=True)
class TechShare:
    name: str
    mentions: int
    percent: float
    level: str = MENTIONED


_I = re.IGNORECASE
# (name, pattern, flags). Longer phrases first so "React Native" is not also counted as React.
_RULES: tuple[tuple[str, str, int], ...] = (
    ("React Native", r"react[\s.-]?native", _I),
    ("Ruby on Rails", r"ruby on rails|\bRails\b|\bRoR\b", 0),
    ("Node.js", r"\bnode\.?\s?js\b|\bnodejs\b|\bNode\b(?=\s*(?:\(|/|,|and|or|\.js|backend|services|APIs?))", _I),
    ("Next.js", r"\bnext\.?\s?js\b|\bnextjs\b", _I),
    ("Nest.js", r"\bnest\.?\s?js\b|\bnestjs\b", _I),
    ("Nuxt", r"\bnuxt(?:\.?js)?\b", _I),
    ("Express.js", r"\bexpress\.?\s?js\b|\bexpressjs\b|\bExpress\b(?=\s*(?:\(|/|,|and|or|framework|server))", 0),
    ("Vue.js", r"\bvue(?:\.?js)?\b", _I),
    ("Angular", r"\bangular(?:js)?\b", _I),
    ("Svelte", r"\bsvelte(?:kit)?\b", _I),
    ("React", r"\bReact(?:\.?js)?\b|\bReactJS\b|\breact\.js\b", 0),
    ("Redux", r"\bredux\b", _I),
    ("Tailwind CSS", r"\btailwind(?:\s?css)?\b", _I),
    ("TypeScript", r"\btypescript\b|\bTS\b(?=/|,)", _I),
    ("JavaScript", r"\bjavascript\b|\bJS\b|\bES6\b", _I),
    ("Python", r"\bpython\b", _I),
    ("Django", r"\bdjango\b", _I),
    ("FastAPI", r"\bfastapi\b", _I),
    ("Flask", r"\bFlask\b", 0),
    ("Java", r"\bjava\b(?!\s*script)", _I),
    ("Spring", r"\bspring\s?boot\b|\bSpring(?:\s(?:Framework|MVC|Cloud|Data))?\b(?!\s+(?:\d{2,4}|semester|break|term|internship))", 0),
    ("Kotlin", r"\bkotlin\b", _I),
    ("Scala", r"\bscala\b", _I),
    ("Go", r"\bgolang\b|\bGo\b(?=\s*(?:\(|/|,|\)|developer|engineer|services|microservices|programming|language|and|or|\.|$))", 0),
    ("Rust", r"\bRust\b", 0),
    ("C++", r"(?<![\w+])c\+\+(?![\w+])", _I),
    ("C#", r"(?<!\w)c#(?!\w)", _I),
    (".NET", r"(?<!\w)\.net\b(?!\s*(?:income|revenue|new|worth))|\bdotnet\b|\basp\.net\b", _I),
    ("Ruby", r"\bRuby\b(?!\s+on\s+rails)", 0),
    ("PHP", r"\bphp\b", _I),
    ("Laravel", r"\blaravel\b", _I),
    ("Elixir", r"\belixir\b", _I),
    ("Swift", r"\bSwift(?:UI)?\b", 0),
    ("Objective-C", r"\bobjective[\s-]?c\b", _I),
    ("iOS", r"\biOS\b", 0),
    ("Android", r"\bandroid\b", _I),
    ("Flutter", r"\bflutter\b", _I),
    ("Machine Learning", r"\bmachine learning\b|\bML\b|\bMLOps\b", 0),
    ("Deep Learning", r"\bdeep learning\b", _I),
    ("LLMs", r"\bLLMs?\b|\blarge language models?\b", 0),
    ("Generative AI", r"\bgenerative ai\b|\bgen\s?ai\b", _I),
    ("RAG", r"\bRAG\b|retrieval[- ]augmented generation", 0),
    ("LangChain", r"\blangchain\b|\blanggraph\b", _I),
    ("OpenAI API", r"\bopenai\b", _I),
    ("NLP", r"\bNLP\b|natural language processing", 0),
    ("Computer Vision", r"\bcomputer vision\b", _I),
    ("PyTorch", r"\bpytorch\b", _I),
    ("TensorFlow", r"\btensorflow\b", _I),
    ("scikit-learn", r"\bscikit[- ]learn\b|\bsklearn\b", _I),
    ("Pandas", r"\bpandas\b", _I),
    ("Spark", r"\bSpark\b|\bpyspark\b", 0),
    ("Hadoop", r"\bhadoop\b", _I),
    ("Kafka", r"\bkafka\b", _I),
    ("Airflow", r"\bairflow\b", _I),
    ("dbt", r"\bdbt\b", _I),
    ("Snowflake", r"\bSnowflake\b", 0),
    ("Databricks", r"\bdatabricks\b", _I),
    ("BigQuery", r"\bbigquery\b", _I),
    ("Redshift", r"\bredshift\b", _I),
    ("PostgreSQL", r"\bpostgre(?:s|sql)\b", _I),
    ("MySQL", r"\bmysql\b", _I),
    ("MongoDB", r"\bmongo(?:db)?\b", _I),
    ("Redis", r"\bredis\b", _I),
    ("Elasticsearch", r"\belastic\s?search\b|\bopensearch\b", _I),
    ("DynamoDB", r"\bdynamodb\b", _I),
    ("Cassandra", r"\bcassandra\b", _I),
    ("SQL", r"\bSQL\b", 0),
    ("GraphQL", r"\bgraphql\b", _I),
    ("gRPC", r"\bgrpc\b", _I),
    ("REST APIs", r"\brest(?:ful)?\s?apis?\b", _I),
    ("AWS", r"\baws\b|amazon web services", _I),
    ("GCP", r"\bgcp\b|google cloud", _I),
    ("Azure", r"\bazure\b", _I),
    ("Docker", r"\bdocker\b", _I),
    ("Kubernetes", r"\bkubernetes\b|\bk8s\b", _I),
    ("Terraform", r"\bterraform\b", _I),
    ("Ansible", r"\bansible\b", _I),
    ("Helm", r"\bHelm\b", 0),
    ("CI/CD", r"\bci\s?/\s?cd\b", _I),
    ("GitHub Actions", r"\bgithub actions\b", _I),
    ("Jenkins", r"\bjenkins\b", _I),
    ("Linux", r"\blinux\b", _I),
    ("Prometheus", r"\bprometheus\b", _I),
    ("Grafana", r"\bgrafana\b", _I),
    ("Datadog", r"\bdatadog\b", _I),
    ("RabbitMQ", r"\brabbitmq\b", _I),
    ("Selenium", r"\bselenium\b", _I),
    ("Playwright", r"\bplaywright\b", _I),
    ("Cypress", r"\bcypress\b", _I),
    ("Jest", r"\bJest\b", 0),
    ("Shopify", r"\bshopify\b", _I),
    ("WordPress", r"\bwordpress\b", _I),
    ("Salesforce", r"\bsalesforce\b|\bapex\b", _I),
    ("Solidity", r"\bsolidity\b", _I),
    ("Unity", r"\bUnity(?:3D)?\b(?=\s*(?:engine|3d|developer|,|/|and|or|\.|$))", 0),
    ("HTML", r"\bhtml5?\b", _I),
    ("CSS", r"\bcss3?\b", _I),
)
_COMPILED = tuple((name, re.compile(pattern, flags | re.MULTILINE)) for name, pattern, flags in _RULES)

_HEAD_IGNORE = re.compile(
    r"^(about( (us|the (company|team)|[A-Z][\w&.\- ]{1,40}))?|who we are|our (company|mission|story|values|culture)|"
    r"benefits?|perks|what we offer|we offer|why (join|work)|compensation|salary|pay (range|transparency)|"
    r"equal (employment )?opportunit|eeo|diversity|accommodat|privacy|life at|our commitment|location|"
    r"how to apply|application process|interview process|e-?verify)",
    re.I,
)
_HEAD_PREFERRED = re.compile(r"(nice[- ]to[- ]haves?|bonus( points)?|preferred|pluses|extra credit|desirable|good to have|would be great)", re.I)
_HEAD_REQUIRED = re.compile(
    r"(requirements?|qualifications?|what you('| wi)ll (need|bring)|what you bring|must[- ]haves?|you (have|bring|are)|"
    r"skills|experience|tech(nical)? stack|our stack|technolog|tools we use|what we('re| are)? looking for|about you|who you are|"
    r"you should have|you'?ll need|minimum)",
    re.I,
)
_HEAD_DUTIES = re.compile(r"(responsibilit|what you('| wi)ll (do|work on|build)|the role|your role|day to day|in this role|duties|you will)", re.I)
_LINE_PREFERRED = re.compile(r"(nice[- ]to[- ]have|is a (big )?plus|a plus\b|bonus|preferred|familiarity with|exposure to)", re.I)
_LINE_REQUIRED = re.compile(r"(\brequired\b|\bmust\b|\bstrong\b|\bexpert|\bproficien|\d\+? years)", re.I)


def _heading_weight(line: str) -> float | None:
    """A section weight when the line looks like a heading, otherwise None."""
    text = line.strip().strip("*#:-•· ").strip()
    if not text or len(text) > 70 or text.count(" ") > 9:
        return None
    ends_with_colon = line.rstrip().endswith(":")
    # A short line that names a technology is a bullet ("Experience with React"), not a heading.
    if not ends_with_colon and _mentions(text):
        return None
    looks_like_heading = ends_with_colon or text.istitle() or text.isupper() or len(text.split()) <= 4
    if not looks_like_heading:
        return None
    if _HEAD_PREFERRED.search(text):
        return PREFERRED_WEIGHT
    if _HEAD_IGNORE.search(text):
        return 0.0
    if _HEAD_REQUIRED.search(text):
        return REQUIRED_WEIGHT
    if _HEAD_DUTIES.search(text):
        return DUTIES_WEIGHT
    return None


def _weighted_lines(title: str, body: str) -> list[tuple[str, float]]:
    out: list[tuple[str, float]] = []
    if title.strip():
        out.append((title.strip(), TITLE_WEIGHT))
    weight = BODY_WEIGHT
    for raw in re.split(r"\n+|(?<=[.;])\s+(?=[A-Z•\-*])", body or ""):
        line = raw.strip()
        if not line:
            continue
        heading = _heading_weight(line)
        if heading is not None:
            weight = heading
            # A heading like "Tech stack: Python, Django" also names technologies.
            if ":" in line and len(line.split(":", 1)[1].strip()) > 1:
                out.append((line.split(":", 1)[1], weight))
            continue
        if weight == 0.0:
            continue
        line_weight = weight
        if _LINE_PREFERRED.search(line):
            line_weight = min(line_weight, PREFERRED_WEIGHT)
        elif _LINE_REQUIRED.search(line) and weight >= BODY_WEIGHT:
            line_weight = max(line_weight, REQUIRED_WEIGHT)
        out.append((line, line_weight))
    return out


def _mentions(text: str) -> list[str]:
    """Technology names in reading order, with overlapping matches resolved to the longest phrase."""
    return [name for _, _, name in _spans(text)]


def matched_terms(title: str, body: str) -> list[str]:
    """The exact words in the posting that were read as technologies (for highlighting), longest first.

    Only lines that count towards the stack are used, so a word in the company intro or benefits
    (ignored sections) is not highlighted.
    """
    found: set[str] = set()
    for line, _ in _weighted_lines(title, body):
        for start, end, _ in _spans(line):
            term = line[start:end].strip()
            if term:
                found.add(term)
    return sorted(found, key=lambda term: (-len(term), term))


def _spans(text: str) -> list[tuple[int, int, str]]:
    spans: list[tuple[int, int, str]] = []
    for name, pattern in _COMPILED:
        for match in pattern.finditer(text):
            spans.append((match.start(), match.end(), name))
    spans.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    taken: list[tuple[int, int, str]] = []
    for start, end, name in spans:
        if any(start < stop and end > begin for begin, stop, _ in taken):
            continue
        taken.append((start, end, name))
    return taken


def analyse(title: str, body: str, limit: int = DEFAULT_LIMIT) -> list[TechShare]:
    """Weighted tech stack for a posting. Percentages add up to 100."""
    weights: dict[str, list[float]] = {}
    for line, weight in _weighted_lines(title, body):
        for name in _mentions(line):
            weights.setdefault(name, []).append(weight)
    if not weights:
        return []
    scores: dict[str, float] = {}
    levels: dict[str, str] = {}
    counts: dict[str, int] = {}
    for name, found in weights.items():
        ordered = sorted(found, reverse=True)
        scores[name] = ordered[0] + REPEAT_FACTOR * sum(ordered[1 : 1 + MAX_REPEATS])
        counts[name] = len(found)
        top = ordered[0]
        levels[name] = REQUIRED if top >= DUTIES_WEIGHT else PREFERRED if top <= PREFERRED_WEIGHT else MENTIONED
    return shares_from_scores(scores, counts, levels, limit)


def shares_from_scores(
    scores: dict[str, float], counts: dict[str, int], levels: dict[str, str] | None = None, limit: int = DEFAULT_LIMIT
) -> list[TechShare]:
    """Largest-remainder rounding to one decimal, so the shown percentages add up to exactly 100."""
    levels = levels or {}
    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0].lower()))
    if len(ordered) > limit:
        shown = ordered[: limit - 1]
        rest = ordered[limit - 1 :]
        ordered = shown + [("Other", sum(score for _, score in rest))]
        counts = {**counts, "Other": sum(counts.get(name, 0) for name, _ in rest)}
    total = sum(score for _, score in ordered)
    if total <= 0:
        return []
    rows: list[list] = []
    assigned = 0
    for name, score in ordered:
        exact = score / total * 1000
        base = int(exact)
        rows.append([name, base, exact - base])
        assigned += base
    for index in sorted(range(len(rows)), key=lambda i: (-rows[i][2], rows[i][0].lower()))[: 1000 - assigned]:
        rows[index][1] += 1
    rows.sort(key=lambda item: (-item[1], item[0].lower()))
    return [TechShare(name, counts.get(name, 0), base / 10, levels.get(name, MENTIONED)) for name, base, _ in rows]


def detect(title: str, body: str = "", limit: int = DEFAULT_LIMIT) -> list[str]:
    """Technology names for a posting, most important first."""
    return [item.name for item in analyse(title, body, limit) if item.name != "Other"]

"""Role classification and lead quality.

The pipeline exists to find jobs a development team can win, so every stored job gets:
  * role_family   backend, frontend, full_stack, mobile, data, ml_ai, devops, qa, security, embedded, other
  * role_level    intern, junior, mid, senior, lead, manager, executive
  * quality       0-100 score with the reasons behind it

Some postings are never leads and are rejected outright: internships, executive roles (VP, Head of,
Director, Chief), product/program/project management, AI-training gig work, and "build your own
startup" schemes that are not jobs.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

_FAMILIES: tuple[tuple[str, re.Pattern], ...] = tuple(
    (name, re.compile(pattern, re.I))
    for name, pattern in (
        ("ml_ai", r"\b(machine learning|ml|mlops|ai|artificial intelligence|llm|genai|gen ai|deep learning|nlp|computer vision|data scientist|research (engineer|scientist)|applied scientist)\b"),
        ("data", r"\b(data (engineer|engineering|platform|infrastructure|warehouse|architect)|analytics engineer|etl|big data|database|dba|bi engineer)\b"),
        ("devops", r"\b(devops|dev ops|sre|site reliability|platform engineer|infrastructure|cloud (engineer|architect)|kubernetes|systems engineer|release engineer|build engineer|production engineer|network engineer)\b"),
        ("security", r"\b(security|appsec|devsecops|detection|threat|penetration|pentest|cyber)\b"),
        ("mobile", r"\b(ios|android|mobile|react native|flutter|swift|kotlin)\b"),
        ("qa", r"\b(qa|quality assurance|sdet|test(ing)? engineer|automation engineer|test automation)\b"),
        ("embedded", r"\b(embedded|firmware|fpga|asic|hardware|robotics|eda|kernel|drivers?)\b"),
        ("full_stack", r"\b(full[- ]?stack|fullstack)\b"),
        ("frontend", r"\b(front[- ]?end|frontend|ui engineer|web developer|react|angular|vue|javascript developer)\b"),
        ("backend", r"\b(back[- ]?end|backend|api|server|python|java|golang|go developer|ruby|rails|node|php|\.net|c#|scala|elixir|distributed systems|microservices)\b"),
    )
)
FAMILY_LABELS = {
    "backend": "Backend", "frontend": "Frontend", "full_stack": "Full-stack", "mobile": "Mobile", "data": "Data",
    "ml_ai": "AI / ML", "devops": "DevOps / Cloud", "qa": "QA / Test", "security": "Security", "embedded": "Embedded / Hardware",
    "other": "Other engineering",
}
LEVEL_LABELS = {
    "intern": "Intern", "junior": "Junior", "mid": "Mid-level", "senior": "Senior", "lead": "Lead / Staff / Principal",
    "manager": "Engineering manager", "executive": "Executive",
}

_INTERN = re.compile(r"\b(intern|internship|co-?op|apprentice(ship)?|trainee|working student|werkstudent)\b", re.I)
_EXECUTIVE = re.compile(r"\b(vp|vice president|svp|evp|chief|cto|cio|ciso|head of|director|founder)\b", re.I)
_MANAGER = re.compile(r"\b(manager|management)\b", re.I)
_LEAD = re.compile(r"\b(lead|staff|principal|distinguished|fellow|architect)\b", re.I)
_SENIOR = re.compile(r"\b(senior|sr\.?|iii|iv|level (3|4|5)|l[4-6])\b", re.I)
_JUNIOR = re.compile(r"\b(junior|jr\.?|entry[- ]level|graduate|new grad|associate|level (1)|i)\b", re.I)

# Never leads for a development team.
_NOT_A_LEAD_TITLE = re.compile(
    r"\b(product manager|program manager|project manager|product owner|scrum master|delivery manager|"
    r"solutions? engineer|pre-?sales|sales|gtm|go-to-market|demo engineer|technical support|support engineer|"
    r"customer (success|support)|technical account manager|developer advocate|developer relations|devrel|"
    r"evangelist|knowledge engineer|customer education|"
    r"phd|launch your own|start your own|build your own (startup|company|business)|founder in residence|"
    r"ai trainer|ai tutor|rater|annotator|evaluator|subject matter expert|freelance expert)\b",
    re.I,
)
_GIG_TEXT = re.compile(
    r"(short-term (pilot|project|engagement)|training (ai|llm|large language) models?|ai training (data|project)|"
    r"evaluate (ai|model) (responses|outputs)|rlhf|monthly allowance|equity-free funding|pay: \$\d+[–-]\d+/hour)",
    re.I,
)
# Talent marketplaces and AI-training platforms: the lead is not a direct hire with the end client.
AGENCY_COMPANIES = re.compile(
    r"\b(micro1|mercor|outlier|alignerr|dataannotation|data annotation|turing|toptal|crossover|g2i|lemon\.io|proxify|"
    r"arc\.dev|braintrust|andela|x-team|gun\.io|terminal\.io|revelo|bairesdev|jobgether|hired|dice|robert half|"
    r"teksystems|insight global|randstad|kforce|cybercoders|apex systems|motion recruitment)\b",
    re.I,
)
# Customer-facing architect roles are sometimes delivery work and sometimes pre-sales: kept, ranked lower.
_CUSTOMER_FACING = re.compile(r"\b(solutions?|enterprise|integration|cloud solutions) architect\b|\bfield (engineer|cto)\b|\bimplementation (engineer|consultant)\b|\bconsultant\b", re.I)
_CONTRACT = re.compile(r"\b(contract|contractor|freelance|part[- ]time|temporary|hourly|1099|c2c|corp[- ]to[- ]corp)\b", re.I)

_REPOST = re.compile(r"bebee|jobleads|jobrapido|talent\.com|jooble|simplyhired|careerbuilder|lensa|jobilize|ladders|learn4good|recruit\.net|whatjobs", re.I)

ATS_SOURCES = {"greenhouse", "lever", "ashby", "workable", "recruitee", "smartrecruiters"}


def role_family(title: str) -> str:
    for name, pattern in _FAMILIES:
        if pattern.search(title or ""):
            return name
    return "other"


_BACKEND_TECH = {"Python", "Java", "Go", "Node.js", "Ruby", "Ruby on Rails", "PHP", ".NET", "C#", "Scala", "Elixir", "Django", "FastAPI", "Spring", "Kotlin", "Rust", "Laravel", "Flask", "Express.js", "Nest.js"}
_FRONTEND_TECH = {"React", "Angular", "Vue.js", "Next.js", "Svelte", "TypeScript", "JavaScript", "Redux", "Nuxt", "Tailwind CSS"}
_MOBILE_TECH = {"iOS", "Android", "Swift", "React Native", "Flutter", "Objective-C"}
_DATA_TECH = {"Spark", "Airflow", "dbt", "Snowflake", "Databricks", "BigQuery", "Redshift", "Kafka", "Hadoop"}
_ML_TECH = {"Machine Learning", "PyTorch", "TensorFlow", "LLMs", "Generative AI", "RAG", "LangChain", "NLP", "Computer Vision", "Deep Learning", "OpenAI API", "scikit-learn"}
_OPS_TECH = {"Kubernetes", "Terraform", "AWS", "GCP", "Azure", "Docker", "Ansible", "Helm", "CI/CD", "Linux"}


def role_family_with_stack(title: str, technologies: list[str]) -> str:
    """Role family from the title; a generic title ("Software Engineer") falls back to the tech stack."""
    family = role_family(title)
    if family != "other":
        return family
    top = set(technologies[:6])
    if top & _ML_TECH:
        return "ml_ai"
    if top & _MOBILE_TECH:
        return "mobile"
    backend, frontend = bool(top & _BACKEND_TECH), bool(top & _FRONTEND_TECH - {"TypeScript", "JavaScript"})
    if backend and frontend:
        return "full_stack"
    if frontend:
        return "frontend"
    if top & _DATA_TECH:
        return "data"
    if backend:
        return "backend"
    if top & _OPS_TECH:
        return "devops"
    return "other"


def role_level(title: str) -> str:
    text = title or ""
    if _INTERN.search(text):
        return "intern"
    if _EXECUTIVE.search(text):
        return "executive"
    if _MANAGER.search(text):
        return "manager"
    if _LEAD.search(text):
        return "lead"
    if _SENIOR.search(text):
        return "senior"
    if _JUNIOR.search(text):
        return "junior"
    return "mid"


def not_a_lead(title: str, company: str, description: str) -> str | None:
    """A reason when the posting is not a lead for a development team, else None."""
    level = role_level(title)
    if level == "intern":
        return "internship"
    if level == "executive":
        return "executive role"
    if _NOT_A_LEAD_TITLE.search(title or ""):
        return "not an engineering job"
    if _GIG_TEXT.search((description or "")[:3000]):
        return "gig or AI-training work, not a job"
    return None


@dataclass
class Quality:
    score: int
    notes: list[str] = field(default_factory=list)

    @property
    def band(self) -> str:
        return "high" if self.score >= 70 else "medium" if self.score >= 45 else "low"


def score_job(
    *,
    title: str,
    company: str,
    ats: str | None,
    scope: str | None,
    description: str,
    technologies: list[str],
    salary: str | None,
    posted_at: date | None,
    today: date | None = None,
    open_roles: int | None = None,
    startup: str | None = None,
    publisher: str | None = None,
    applicants: int | None = None,
) -> Quality:
    """0-100: how good a lead this posting is. Each point source is listed in the notes."""
    today = today or date.today()
    score = 0
    notes: list[str] = []
    text = description or ""

    if AGENCY_COMPANIES.search(company or ""):
        notes.append("-20 staffing agency or talent marketplace")
        score -= 20
    elif (ats or "") in ATS_SOURCES:
        score += 20
        notes.append("+20 posted on the employer's own job board")
    else:
        score += 10
        notes.append("+10 employer posting on a remote-job site")

    if scope in ("us", "us_canada"):
        score += 20
        notes.append("+20 clearly open to US residents")
    elif scope in ("worldwide", "americas", "europe_us"):
        score += 14
        notes.append("+14 open to US residents (wider region)")
    else:
        score += 4
        notes.append("+4 remote, location not stated")

    length = len(text)
    if length >= 2000:
        score += 15
        notes.append("+15 detailed description")
    elif length >= 800:
        score += 9
        notes.append("+9 reasonable description")
    else:
        notes.append("+0 thin description")

    if len(technologies) >= 3:
        score += 15
        notes.append("+15 clear tech stack")
    elif technologies:
        score += 7
        notes.append("+7 some technologies named")
    else:
        notes.append("+0 no tech stack named")

    if salary:
        score += 10
        notes.append("+10 salary stated")

    if posted_at:
        age = max(0, (today - posted_at).days)
        fresh = 20 if age <= 1 else 17 if age <= 3 else 13 if age <= 7 else 8 if age <= 14 else 4 if age <= 21 else 1
        score += fresh
        notes.append(f"+{fresh} posted {age} day{'s' if age != 1 else ''} ago")

    level = role_level(title)
    if level in ("mid", "senior", "lead"):
        score += 5
        notes.append("+5 hands-on engineering role")
    elif level == "manager":
        score -= 10
        notes.append("-10 people-management role")

    if _CUSTOMER_FACING.search(title or ""):
        score -= 20
        notes.append("-20 customer-facing or pre-sales role")

    # Competition: a company advertising many roles at once is usually large and heavily applied to.
    if open_roles is not None:
        if open_roles >= 20:
            score -= 15
            notes.append(f"-15 {open_roles} open roles at this company (high competition)")
        elif open_roles >= 8:
            score -= 7
            notes.append(f"-7 {open_roles} open roles at this company (medium competition)")
        elif open_roles <= 3:
            score += 5
            notes.append(f"+5 only {open_roles} open role{'s' if open_roles != 1 else ''} here (low competition)")
    if startup:
        score += 8
        notes.append(f"+8 startup ({startup})")

    # Real applicant counts (LinkedIn) beat the open-roles guess.
    if applicants is not None:
        if applicants <= 25:
            score += 8
            notes.append(f"+8 only {applicants} applicants so far")
        elif applicants >= 200:
            score -= 10
            notes.append(f"-10 {applicants}+ applicants already")
        elif applicants >= 100:
            score -= 5
            notes.append(f"-5 {applicants} applicants already")

    if publisher and _REPOST.search(publisher):
        score -= 8
        notes.append(f"-8 repost on {publisher} (employer link not given)")

    if _CONTRACT.search(title or "") or _CONTRACT.search(text[:600]):
        score -= 5
        notes.append("-5 contract or part-time")

    return Quality(max(0, min(100, score)), notes)

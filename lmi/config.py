"""Static configuration: industries, locations, field lists and tuning constants."""
import os
import re
import sys
import tempfile
from pathlib import Path

from . import __version__

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0 Safari/537.36 ZeroPocketLMI/" + __version__
)
API_USER_AGENT = (
    "ZeroPocketLMICollector/" + __version__
    + " (https://github.com/Meraz531/ZeroPocket-LMI-Collector; public-data research tool)"
)
ROBOTS_AGENT = "ZeroPocketLMI"

REQUEST_TIMEOUT = 15
MAX_BODY_BYTES = 3 * 1024 * 1024
MIN_INTERVAL_SITE = 1.5      # seconds between requests to the same company site
MIN_INTERVAL_SEARCH = 3.0    # seconds between requests to the same search engine
MAX_CRAWL_DELAY = 10.0


def data_dir() -> Path:
    override = os.environ.get("ZP_LMI_DATA_DIR")
    if override:
        p = Path(override)
    else:
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or str(Path.home())
        p = Path(base) / "ZeroPocketLMI"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        p = Path(tempfile.gettempdir()) / "ZeroPocketLMI"
        p.mkdir(parents=True, exist_ok=True)
    return p


def resource_path(rel: str) -> Path:
    base = getattr(sys, "_MEIPASS", None)
    if base:
        return Path(base) / rel
    return Path(__file__).resolve().parent.parent / rel


VERIFIED = "Verified"
NEEDS_REVIEW = "Needs Review"
REJECTED = "Failed/Rejected"

COMPANY_FIELDS = [
    "company_name", "input_name", "industry", "industry_basis", "website", "description",
    "location", "public_email", "public_phone", "social_links", "careers_page",
    "source_type", "source_url", "evidence", "collected_at",
    "verification_status", "verification_notes", "jobs_found",
]
JOB_FIELDS = [
    "company", "designation", "industry", "department", "location", "description",
    "qualifications", "experience", "employment_type", "salary", "posting_date", "deadline",
    "application_url", "source_type", "source_url", "evidence", "collected_at",
    "verification_status", "verification_notes", "expiry_status",
]

BD_LOCATIONS = [
    "All Bangladesh", "Dhaka", "Chattogram", "Gazipur", "Narayanganj", "Savar", "Sylhet",
    "Khulna", "Rajshahi", "Barishal", "Rangpur", "Mymensingh", "Cumilla", "Bogura",
    "Cox's Bazar", "Jashore", "Narsingdi", "Tongi", "Ashulia", "Mirpur", "Gulshan",
    "Motijheel", "Banani", "Uttara",
]

# Industry -> search phrases used to DISCOVER companies on the live internet (this is not a company database).
INDUSTRIES = {
    "Fintech": {
        "terms": ["fintech company Bangladesh", "mobile financial services Bangladesh",
                  "digital payment company Bangladesh", "digital wallet Bangladesh"],
        "keywords": ["fintech", "mobile financial", "digital payment", "wallet", "payment", "mfs", "remittance"],
    },
    "Banking": {
        "terms": ["bank in Bangladesh", "commercial bank Bangladesh", "private bank Bangladesh head office"],
        "keywords": ["bank", "banking", "financial institution", "non-bank financial"],
    },
    "Garments and textile": {
        "terms": ["garments manufacturer Bangladesh", "textile mill Bangladesh",
                  "readymade garments company Bangladesh", "knitwear exporter Bangladesh"],
        "keywords": ["garment", "textile", "knit", "apparel", "denim", "fabric", "rmg", "spinning", "weaving"],
    },
    "Pharmaceuticals": {
        "terms": ["pharmaceutical company Bangladesh", "pharma manufacturer Bangladesh",
                  "medicine manufacturer Bangladesh"],
        "keywords": ["pharma", "pharmaceutical", "medicine", "drug", "formulation"],
    },
    "IT and software": {
        "terms": ["software company Bangladesh", "IT company Dhaka Bangladesh",
                  "software development firm Bangladesh", "IT outsourcing Bangladesh"],
        "keywords": ["software", "it solutions", "information technology", "web development",
                     "app development", "outsourcing"],
    },
    "Telecom": {
        "terms": ["telecommunications company Bangladesh", "mobile operator Bangladesh",
                  "internet service provider Bangladesh"],
        "keywords": ["telecom", "mobile operator", "internet service", "broadband", "network", "isp"],
    },
    "FMCG": {
        "terms": ["FMCG company Bangladesh", "consumer goods manufacturer Bangladesh",
                  "food and beverage company Bangladesh"],
        "keywords": ["fmcg", "consumer goods", "food", "beverage", "personal care", "snacks", "biscuit"],
    },
    "NGOs": {
        "terms": ["NGO in Bangladesh", "non-profit organization Bangladesh", "development organization Bangladesh"],
        "keywords": ["ngo", "non-profit", "nonprofit", "development", "microfinance", "foundation", "charity"],
    },
    "Manufacturing": {
        "terms": ["manufacturing company Bangladesh", "industrial group Bangladesh", "factory Bangladesh manufacturer"],
        "keywords": ["manufactur", "industries", "factory", "steel", "cement", "ceramic", "plastic", "electronics"],
    },
    "Logistics": {
        "terms": ["logistics company Bangladesh", "courier service Bangladesh", "freight forwarding Bangladesh",
                  "supply chain company Bangladesh"],
        "keywords": ["logistic", "courier", "freight", "shipping", "supply chain", "delivery", "cargo"],
    },
    "Education": {
        "terms": ["university in Bangladesh", "private school Bangladesh", "edtech Bangladesh",
                  "coaching center Bangladesh"],
        "keywords": ["university", "school", "college", "education", "edtech", "academy", "institute"],
    },
    "Healthcare": {
        "terms": ["hospital in Bangladesh", "healthcare company Bangladesh", "diagnostic center Bangladesh",
                  "healthtech Bangladesh"],
        "keywords": ["hospital", "healthcare", "clinic", "diagnostic", "medical", "health"],
    },
    "Real estate": {
        "terms": ["real estate developer Bangladesh", "property developer Dhaka", "construction company Bangladesh"],
        "keywords": ["real estate", "developer", "property", "apartment", "construction", "housing", "land"],
    },
}

# Registrable-domain second-level suffixes used in Bangladesh and a few common ones elsewhere
SECOND_LEVEL = {
    "com.bd", "org.bd", "net.bd", "edu.bd", "gov.bd", "ac.bd", "co.bd", "info.bd", "ngo.bd",
    "co.uk", "org.uk", "com.au", "co.in", "com.sg", "co.jp",
}

JOB_BOARD_DOMAINS = {
    "bdjobs.com", "careerjet.com.bd", "careerjet.com", "jobsbd.com", "indeed.com", "linkedin.com", "glassdoor.com",
    "simplyhired.com", "ziprecruiter.com", "monster.com", "jooble.org", "jobrapido.com", "talent.com",
    "naukri.com", "dailyjobs.com.bd", "bdjobstoday.com", "chakri.com", "jobsbd.org", "bdjobsalert.com",
    "jobsbangladesh.com", "jobs.com.bd", "skill.jobs", "shomvob.co",
}

# Domains that are never a company's own official site
NON_OFFICIAL_DOMAINS = JOB_BOARD_DOMAINS | {
    "facebook.com", "twitter.com", "x.com", "instagram.com", "youtube.com", "tiktok.com",
    "wikipedia.org", "wikidata.org", "wikimedia.org", "bing.com", "duckduckgo.com", "google.com", "yahoo.com",
    "mojeek.com", "reddit.com", "quora.com", "medium.com", "pinterest.com", "crunchbase.com",
    "prothomalo.com", "thedailystar.net", "tbsnews.net", "dhakatribune.com", "bdnews24.com",
    "financialexpress.com.bd", "newagebd.net", "daily-sun.com", "kalerkantho.com", "jugantor.com",
    "yellowpages.com", "yellowpages.com.bd", "zoominfo.com", "dnb.com", "rocketreach.co", "apollo.io",
    "lusha.com", "owler.com", "tripadvisor.com", "amazon.com", "daraz.com.bd", "wordpress.com", "blogspot.com",
    "github.com", "scribd.com", "slideshare.net", "issuu.com", "bb.org.bd", "dse.com.bd", "cse.com.bd",
    "archive.org", "britannica.com", "microsoft.com", "apple.com", "play.google.com",
}

ATS_DOMAINS = (
    "greenhouse.io", "lever.co", "workable.com", "smartrecruiters.com", "bamboohr.com", "recruitee.com",
    "zohorecruit.com", "jobvite.com", "myworkdayjobs.com", "breezy.hr", "teamtailor.com", "ashbyhq.com",
    "applytojob.com", "freshteam.com", "darwinbox.in", "pinpointhq.com",
)

SOCIAL_HOSTS = {
    "facebook.com": "Facebook", "linkedin.com": "LinkedIn", "twitter.com": "X/Twitter", "x.com": "X/Twitter",
    "instagram.com": "Instagram", "youtube.com": "YouTube", "tiktok.com": "TikTok",
}

CAREER_WORDS = re.compile(
    r"career|\bjobs?\b|vacanc|recruit|join[-_ ]?us|work[-_ ]?with[-_ ]?us|opportunit|circular|openings?|hiring", re.I)
GENERIC_JOB_TITLES = re.compile(
    r"^(careers?|jobs?|job (openings?|listings?|opportunities)|current (openings?|vacancies)|vacancies|"
    r"join (us|our team)|work with us|open positions?|opportunities|career opportunities|home|apply( now)?)$", re.I)

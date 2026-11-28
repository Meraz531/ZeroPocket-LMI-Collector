"""Prints which free search sources answer from this network. Informational only."""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from lmi.http import Fetcher
from lmi.search import SourceError, WikiDirectory, default_adapters

f = Fetcher(min_interval_search=1.0)
for a in default_adapters():
    try:
        hits = a.run(f, "bKash Bangladesh", 10)
        print(f"{a.name:18} OK     {len(hits)} result(s)" + (f"  first: {hits[0].url}" if hits else ""))
    except SourceError as e:
        print(f"{a.name:18} FAILED {e}")
try:
    c = WikiDirectory(f).discover("pharmaceutical company Bangladesh", 10)
    print(f"{'Wikipedia/Wikidata':18} OK     {len(c)} candidate(s)")
except Exception as e:
    print(f"{'Wikipedia/Wikidata':18} FAILED {e}")

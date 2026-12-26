"""What the user wants researched. Every later step reads its requirements from here."""
import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

GENERAL = 'General Business'
TERMS = json.loads(Path(__file__).with_name('query_terms.json').read_text(encoding='utf-8'))
PRICES = ('any', 'free', 'paid')
STOP = set('and the for with your our from company companies business businesses services service products product '
           'solutions limited ltd llc inc best top quality'.split())


@dataclass
class Brief:
    regions: list
    submission_type: str = 'Business Listing'
    category: str = 'general'
    industries: list = field(default_factory=lambda: [GENERAL])
    business_name: str = ''
    sub_industry: str = ''
    products: list = field(default_factory=list)
    keywords: list = field(default_factory=list)
    competitors: list = field(default_factory=list)  # {'name': ..., 'domain': ...}
    audience: str = ''
    pricing: str = 'any'
    languages: list = field(default_factory=list)

    @property
    def industry(self):
        return self.industries[0]

    def specific(self):
        """Words the user gave beyond a broad industry."""
        return [value for value in (self.sub_industry, *self.products, *self.keywords) if value]

    def topics(self):
        """Search topics, most specific first, without near repeats."""
        found = []
        specific = self.specific()
        found.extend(specific)
        text = ' '.join(specific).casefold()
        for stem, related in TERMS['related'].items():
            if re.search(r'\b' + stem, text):
                found.extend(related)
        for industry in self.industries:
            found.extend(TERMS['industries'].get(industry, {}).get('terms', ()))
        unique = {}
        for topic in found:
            unique.setdefault(' '.join(sorted(words(topic))) or topic.casefold(), topic)
        return list(unique.values())

    def bodies(self):
        return [body for industry in self.industries for body in TERMS['industries'].get(industry, {}).get('bodies', ())]

    def vocabulary(self):
        """Text that a specialised directory must relate to."""
        return ' '.join((*self.specific(), *(topic for topic in self.topics()))).casefold()

    def as_dict(self):
        return asdict(self)


def words(text):
    return {re.sub(r'(?:ies|es|s)$', '', word) for word in re.findall(r'[^\W_]+', text.casefold())
            if len(word) > 2 and word not in STOP}


def phrases(value, limit=20, length=80):
    """Read a list, or text separated by commas or lines, as short phrases."""
    if isinstance(value, str):
        value = re.split(r'[,;\n]', value)
    if not isinstance(value, list):
        return []
    clean = (' '.join(re.sub(r'["<>{}\\]', ' ', item).split())[:length] for item in value if isinstance(item, str))
    return list(dict.fromkeys(item for item in clean if item))[:limit]

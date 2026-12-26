"""Research categories: what each one searches for, accepts and rejects."""
import re
from dataclasses import dataclass, field

GENERAL, CITATIONS, MANUFACTURING, SUPPLIERS, B2B, INDUSTRY, GUEST, ASSOCIATIONS, CHAMBERS, MARKETPLACES, TRADE, PROFESSIONAL, COMPETITORS, BACKLINKS = (
    'general', 'citations', 'manufacturing', 'suppliers', 'b2b', 'industry', 'guest', 'associations', 'chambers',
    'marketplaces', 'trade', 'professional', 'competitors', 'backlinks')


def pattern(text):
    return re.compile(rf'(?<!\w)(?:{text})(?!\w)', re.I)


@dataclass(frozen=True)
class Category:
    label: str
    templates: tuple
    submission_type: str = 'Business Listing'
    # The site's own title, headings or address must match this before it counts for the category.
    accepts: object = None
    needs: str = ''
    routes: tuple = ()          # extra submission routes: 'membership', 'supplier'
    procurement: bool = False   # vendor registration portals are relevant here
    industry: str = ''          # industry to assume when the user chose none
    note: str = ''


BASE = (
    ('directory', '{place} business directory add your company'),
    ('free listing', '{place} business directory free listing submit company'),
    ('roundup', 'business listing sites list {place}'),
    ('profile', '{place} company directory create business profile'),
    ('yellow pages', '{place} yellow pages add your business'),
    ('industry', '{place} {topic} directory add listing'),
    ('b2b', '{place} B2B marketplace supplier registration'),
    ('association', '{place} chamber of commerce member business directory'),
    ('startup', '{place} startup small business directory submit your company'),
    ('wording', '"add your business" {place}'),
    ('wording', '"list your business" {place} directory'),
    ('wording', '"claim your listing" {place}'),
    ('wording', '"submit your business" {place} online directory'),
    ('roundup', '{place} local citation sites list'),
    ('industry', '{topic} business listing sites {place}'),
    ('roundup', 'top business directories {place} submission'),
    ('community', '{place} local business portal register company'),
    ('review', '{place} business reviews website add company profile'),
    ('classified', '{place} business classifieds post company services'),
)
INDUSTRIAL = pattern(r'manufactur\w*|industrial|industry|industries|industr\w+|suppliers?|b2b|factor(?:y|ies)|machinery|engineering|exporters?|wholesale\w*|sourcing')

CATEGORIES = {
    GENERAL: Category('General business listings', BASE),
    CITATIONS: Category('Local citations', (
        ('citation', '{place} local business directory add listing'),
        ('roundup', '{place} local citation sites list'),
        ('directory', '{place} city directory local businesses add your business'),
        ('yellow pages', '{place} yellow pages free business listing'),
        ('wording', '"add your business" {place} local'),
        ('community', '{place} community business portal register shop'),
        ('industry', '{place} {topic} near me directory list your business'),
        ('chamber', '{place} chamber of commerce local business directory'),
        ('review', '{place} local reviews site claim business'),
        ('news', '{place} local guide businesses submit listing'),
        ('wording', '"list your business" {place}'),
        ('classified', '{place} local classifieds services post free'),
        ('roundup', 'best local business listing websites {place}')),
        note='Business directories that publish name, address and phone details for the selected place.'),
    MANUFACTURING: Category('Manufacturing directories', (
        ('manufacturing', '{place} manufacturers directory add company'),
        ('industry', '{topic} manufacturer directory {place} add company listing'),
        ('manufacturing', '{place} manufacturing company directory register'),
        ('roundup', 'manufacturing directories list {place}'),
        ('industry', '{topic} manufacturers and suppliers directory'),
        ('sourcing', '{place} industrial sourcing platform list your factory'),
        ('association', '{place} manufacturers association member directory'),
        ('wording', '"add your company" manufacturers directory {place}'),
        ('free listing', 'free manufacturer listing website {place}'),
        ('b2b', '{place} industrial B2B marketplace manufacturer registration'),
        ('trade', '{place} exporters manufacturers directory register'),
        ('state', '{place} made in directory manufacturers submit'),
        ('contract', '{place} contract manufacturers machine shops directory join')),
        accepts=INDUSTRIAL, needs='a directory for manufacturers or industry', routes=('supplier', 'membership'),
        industry='Manufacturing'),
    SUPPLIERS: Category('Industrial supplier directories', (
        ('supplier', '{place} industrial supplier directory add company'),
        ('industry', '{topic} supplier registration {place}'),
        ('industry', '{topic} supplier directory {place}'),
        ('procurement', '{place} industrial procurement vendor registration'),
        ('roundup', 'industrial supplier directories list {place}'),
        ('b2b', '{place} industrial equipment B2B marketplace become a supplier'),
        ('energy', '{place} oil and gas supplier business directory'),
        ('association', '{place} industrial trade association supplier directory'),
        ('wording', '"become a supplier" industrial {place}'),
        ('manufacturing', '{place} manufacturers and suppliers directory list your company'),
        ('distributor', '{place} industrial distributors directory register'),
        ('chamber', '{place} industrial manufacturing chamber of commerce directory'),
        ('buyers guide', '{topic} buyers guide supplier listing')),
        accepts=INDUSTRIAL, needs='a directory for industrial suppliers', routes=('supplier', 'membership'), procurement=True,
        industry='Manufacturing'),
    B2B: Category('B2B supplier directories', (
        ('b2b', '{place} B2B directory register company'),
        ('b2b', '{place} B2B supplier directory add company free'),
        ('industry', '{topic} B2B suppliers directory {place}'),
        ('roundup', 'B2B directories list {place}'),
        ('marketplace', '{place} wholesale suppliers marketplace register seller'),
        ('trade', '{place} trade leads supplier registration'),
        ('wording', '"list your company" B2B {place}'),
        ('industry', '{topic} vendors directory submit company'),
        ('buyers guide', 'B2B buyers guide {topic} add listing'),
        ('services', '{place} business services providers directory create profile')),
        accepts=pattern(r'b2b|suppliers?|wholesal\w+|trade|vendors?|exporters?|manufactur\w+|business to business|sourcing|industrial|compan(?:y|ies)'),
        needs='a directory for business buyers', routes=('supplier',)),
    INDUSTRY: Category('Industry-specific directories', (
        ('industry', '{topic} directory {place} add listing'),
        ('industry', '{topic} business directory submit company'),
        ('roundup', '{topic} directories list {place}'),
        ('wording', '"add your business" {topic} directory'),
        ('association', '{body} {place} member directory join'),
        ('niche', 'find {topic} {place} list your business'),
        ('niche', '{topic} listing sites {place}'),
        ('profile', '{topic} create profile directory {place}'),
        ('buyers guide', '{topic} buyers guide submit listing'),
        ('free listing', 'free {topic} listing website {place}')),
        routes=('membership', 'supplier'), note='Only sites that focus on, or clearly list, the chosen industry.'),
    GUEST: Category('Guest posting opportunities', (), 'Guest Posting',
                    note='Publisher pages that invite outside contributors. Articles about guest posting are rejected.'),
    ASSOCIATIONS: Category('Trade associations', (
        ('association', '{body} {place} membership application'),
        ('association', '{topic} trade association {place} member directory'),
        ('association', '{place} {topic} association become a member company'),
        ('roundup', 'list of {topic} trade associations {place}'),
        ('council', '{place} industry council corporate membership join'),
        ('wording', '"become a member" {topic} association {place}'),
        ('federation', '{topic} federation {place} members directory'),
        ('network', '{place} business association member companies join')),
        accepts=pattern(r'associations?|federation|society|council|institute|guild|union|alliance|chamber|confederation|forum'),
        needs='an association or similar body', routes=('membership',)),
    CHAMBERS: Category('Chambers of commerce', (
        ('chamber', '{place} chamber of commerce member directory'),
        ('chamber', '{place} chamber of commerce join membership application'),
        ('chamber', '{place} chamber of commerce and industry become a member'),
        ('bilateral', 'international chamber of commerce {place} business council membership'),
        ('roundup', 'list of chambers of commerce {place}'),
        ('industry', '{topic} chamber of commerce {place}'),
        ('regional', '{place} regional chamber of commerce business listing'),
        ('wording', '"join the chamber" {place}')),
        accepts=pattern(r'chambers?|business council'), needs='a chamber of commerce', routes=('membership',)),
    MARKETPLACES: Category('Business marketplaces', (
        ('marketplace', '{place} online marketplace register as a seller'),
        ('marketplace', '{place} B2B marketplace become a supplier'),
        ('industry', '{topic} marketplace vendor registration {place}'),
        ('wording', '"become a seller" {topic} marketplace {place}'),
        ('roundup', 'online marketplaces list for {topic} sellers {place}'),
        ('services', '{place} services marketplace join as a provider'),
        ('industry', 'sell {topic} online marketplace open a store')),
        accepts=pattern(r'marketplaces?|sellers?|vendors?|suppliers?|stores?|shop|b2b|buy(?:ers?)?|sell|providers?|wholesale'),
        needs='a marketplace', routes=('supplier',)),
    TRADE: Category('Exporter and importer directories', (
        ('trade', '{place} exporters directory register company'),
        ('trade', '{place} importers exporters directory add company'),
        ('industry', '{topic} exporters directory {place}'),
        ('council', '{place} export promotion council member directory'),
        ('roundup', 'export import directories list {place}'),
        ('b2b', '{place} global trade portal supplier registration'),
        ('wording', '"register your company" exporters {place}'),
        ('leads', '{place} trade leads buyers sellers portal join')),
        accepts=pattern(r'export\w*|import\w*|trade|trading|traders?|global sources|b2b|suppliers?'), needs='an exporter or importer directory',
        routes=('supplier', 'membership')),
    PROFESSIONAL: Category('Professional directories', (
        ('professional', '{topic} professionals directory create profile {place}'),
        ('professional', '{place} professional services directory join'),
        ('industry', 'find {topic} {place} create your profile'),
        ('association', '{body} find a professional directory {place}'),
        ('roundup', '{topic} professional directories list'),
        ('wording', '"join our directory" {topic}'),
        ('review', '{topic} reviews platform claim profile')),
        accepts=pattern(r'professionals?|experts?|consultants?|advis[eo]rs?|directory|find an?|lawyers?|attorneys?|doctors?|therapists?|accountants?|agenc(?:y|ies)|freelancers?|providers?|tutors?|agents?|architects?|coaches'),
        needs='a directory of professionals or service providers', routes=('membership',)),
    COMPETITORS: Category('Competitor listing discovery', (
        ('industry', '{topic} directory {place} add listing'),
        ('directory', '{place} business directory add your company')),
        note='Directories where a competitor has a public profile. Needs at least one competitor.'),
    BACKLINKS: Category('Public competitor mentions', (),
        note='Public pages the search engine can find that mention or link to a competitor. This is not a full backlink index.'),
}

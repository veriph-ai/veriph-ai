"""Case-name word abbreviations, as data.

Every entry is sourced to The Indigo Book: A Manual of Legal Citation, Second Edition,
Tables T11 (common words) and T12 (geography), which its authors dedicate to the public
domain under CC0 1.0. A key keeps only the meanings Indigo gives for that abbreviation or
their singular or plural (T11: "words can be pluralized by adding 's' to the abbreviation");
a few keys are entity forms that are not abbreviations (`llc`, `ex rel`).

An abbreviation absent here is not expanded and not treated as an abbreviation.
Keys lowercase, periods and apostrophes stripped.

Narrowed to Indigo 2026-10-13. Before that, this table was shared verbatim with the
evaluation labeler's copy; the two now differ, so a labeler judgement that rests on a
dropped meaning can disagree with the checker for that reason alone.
"""
ABBREVIATIONS = {k: v.split("|") for k, v in {
 "acad":"academy","admin":"administration|administrative","admr":"administrator","admx":"administratrix","agric":"agriculture|agricultural",
 "am":"america|american","assn":"association","assoc":"associate|associates","atl":"atlantic","auth":"authority","auto":"automobile|automotive","ave":"avenue",
 "bankr":"bankruptcy","bd":"board","bhd":"brotherhood","bldg":"building","bros":"brothers","bus":"business","cas":"casualty","cent":"central","chem":"chemical",
 "cir":"circuit","co":"company","cos":"companies","coll":"college","comm":"committee","commn":"commission","commr":"commissioner","cmty":"community",
 "condo":"condominium","cong":"congress","consol":"consolidated","constr":"construction","coop":"cooperative","corp":"corporation",
 "corr":"correction|corrections|correctional","cnty":"county","ctr":"center|centre","def":"defense","dept":"department","det":"detention","dev":"development",
 "dir":"director","dist":"district","distrib":"distributing|distributor","div":"division","e":"east|eastern","econ":"economic|economics|economy",
 "educ":"education|educational","elec":"electric|electrical|electricity|electronic","emp":"employee|employer|employment","engg":"engineering","engr":"engineer",
 "enter":"enterprise","enters":"enterprises","equip":"equipment","exch":"exchange","exec":"executive","expl":"exploration","exp":"exporter","fed":"federal",
 "fedn":"federation","fid":"fidelity","fin":"finance|financial|financing","found":"foundation","gen":"general","govt":"government","grp":"group",
 "guar":"guaranty","hosp":"hospital","hous":"housing","imp":"import|importer","inc":"incorporated","indem":"indemnity","indep":"independent",
 "indus":"industrial|industries|industry","info":"information","ins":"insurance","inst":"institute|institution","intl":"international",
 "inv":"investment|investors","lab":"labor","liab":"liability","litig":"litigation","mach":"machine|machinery","maint":"maintenance","mfg":"manufacturing",
 "mfr":"manufacturer","mfrs":"manufacturers","mgmt":"management","mkt":"market","mktg":"marketing","mech":"mechanic|mechanical","med":"medical|medicine",
 "merch":"merchandise|merchandising","metro":"metropolitan","mortg":"mortgage","mun":"municipal","mut":"mutual","natl":"national","nat":"natural",
 "n":"north|northern","ne":"northeast|northeastern","nw":"northwest|northwestern","org":"organization|organizing","pac":"pacific","pharm":"pharmaceutical",
 "prod":"product|production","prods":"products","prop":"property|properties","prot":"protection","pub":"public","publg":"publishing","ry":"railway",
 "rr":"railroad","refin":"refining","rehab":"rehabilitation","rsch":"research","res":"resource|resources","ret":"retirement","rest":"restaurant",
 "s":"south|southern","sav":"savings","sch":"school","sci":"science|scientific","sec":"securities|security","secy":"secretary","serv":"service",
 "servs":"services","socy":"society","sw":"southwest|southwestern","se":"southeast|southeastern","sur":"surety","sys":"system|systems",
 "tech":"technology|technical","tel":"telephone|telegraph","telecomm":"telecommunication|telecommunications","temp":"temporary","tr":"trust|trustee",
 "transp":"transport|transportation","trib":"tribune","turnpike":"turnpike","twp":"township","univ":"university","util":"utility|utilities","vill":"village",
 "w":"west|western","wholesale":"wholesale","st":"street","atty":"attorney","comp":"compensation","contl":"continental","ex rel":"ex rel","priv":"private",
 "ltd":"limited","llc":"llc","lp":"lp","plc":"plc",
}.items()}

def abbreviation_stem(tok: str) -> str:
    """Lowercase, apostrophes and periods stripped — the key form of the table."""
    return tok.lower().replace("’", "'").replace("‘", "'").replace("'", "").replace(".", "").strip("-–—,")


def abbreviation_known(stem: str) -> bool:
    """Is the stem in the table, directly or as a plural the table lists in the
    singular (`Telecomms.` -> telecomm, `Devs.` -> dev, `Machs.` -> mach)?"""
    return stem in ABBREVIATIONS or (stem.endswith("s") and stem[:-1] in ABBREVIATIONS)


def is_abbreviation(tok: str) -> bool:
    """Is this token an abbreviation (by the table) or an apostrophe contraction?"""
    raw = tok.rstrip(",")
    if "'" in raw or "’" in raw:
        return True
    return raw.endswith(".") and abbreviation_known(abbreviation_stem(raw))

"""Countries you can search, how to recognise them in a location string, and which engines cover them."""
import re

# code: (English name, europe?, names and spellings, major cities)
C = {
    "DE": ("Germany", True, "germany,deutschland,allemagne,germania,alemania",
           "berlin,munich,münchen,muenchen,hamburg,frankfurt,cologne,köln,koeln,stuttgart,düsseldorf,dusseldorf,"
           "duesseldorf,leipzig,dresden,hannover,hanover,nuremberg,nürnberg,nuernberg,bremen,dortmund,essen,bonn,"
           "karlsruhe,mannheim,freiburg,münster,muenster,aachen,heidelberg,potsdam,darmstadt,augsburg,kiel,mainz,"
           "wiesbaden,bielefeld,regensburg,ulm,bochum,duisburg,wuppertal,erfurt,rostock,kassel,saarbrücken,magdeburg,"
           "braunschweig,würzburg,wolfsburg,ingolstadt,paderborn,göttingen,jena,lübeck,oldenburg,osnabrück,chemnitz"),
    "NL": ("Netherlands", True, "netherlands,the netherlands,nederland,holland,pays-bas,paesi bassi",
           "amsterdam,rotterdam,the hague,den haag,utrecht,eindhoven,groningen,tilburg,almere,breda,nijmegen,haarlem,"
           "arnhem,enschede,leiden,delft,maastricht,zwolle,amersfoort,hilversum,den bosch,'s-hertogenbosch,"
           "hertogenbosch,apeldoorn,zaandam,hoofddorp,schiphol,amstelveen,leeuwarden,deventer,diemen"),
    "AT": ("Austria", True, "austria,österreich,oesterreich,autriche",
           "vienna,wien,graz,linz,salzburg,innsbruck,klagenfurt,villach,wels,st. pölten,dornbirn"),
    "CH": ("Switzerland", True, "switzerland,schweiz,suisse,svizzera,swiss",
           "zurich,zürich,zuerich,geneva,genève,geneve,basel,bern,lausanne,lucerne,luzern,lugano,winterthur,zug,st. gallen"),
    "BE": ("Belgium", True, "belgium,belgië,belgie,belgique,belgien",
           "brussels,bruxelles,brussel,antwerp,antwerpen,anvers,ghent,gent,gand,leuven,louvain,liège,liege,bruges,"
           "brugge,mechelen,namur,charleroi,hasselt,kortrijk"),
    "LU": ("Luxembourg", True, "luxembourg,luxemburg", "esch-sur-alzette,differdange"),
    "FR": ("France", True, "france,frankreich,francia",
           "paris,lyon,marseille,toulouse,nice,nantes,strasbourg,montpellier,bordeaux,lille,rennes,reims,grenoble,"
           "sophia antipolis,aix-en-provence,la défense,la defense,boulogne-billancourt,nanterre,levallois"),
    "IT": ("Italy", True, "italy,italia,italien,italie",
           "rome,roma,milan,milano,naples,napoli,turin,torino,palermo,genoa,genova,bologna,florence,firenze,bari,"
           "catania,venice,venezia,verona,padua,padova,trieste,brescia,bergamo,parma,modena,pisa,cagliari,trento,"
           "monza,reggio emilia,perugia,ancona,lecce,salerno"),
    "ES": ("Spain", True, "spain,españa,espana,spanien,espagne,spagna",
           "madrid,barcelona,valencia,seville,sevilla,zaragoza,málaga,malaga,murcia,palma,bilbao,alicante,córdoba,"
           "valladolid,vigo,gijón,granada,a coruña,las palmas,santa cruz de tenerife,san sebastián,donostia"),
    "PT": ("Portugal", True, "portugal", "lisbon,lisboa,porto,oporto,braga,coimbra,faro,aveiro,funchal,setúbal"),
    "IE": ("Ireland", True, "ireland,éire,eire,irland,irlande", "dublin,cork,galway,limerick,waterford,athlone,kilkenny"),
    "GB": ("United Kingdom", True, "united kingdom,uk,u.k.,great britain,britain,england,scotland,wales,northern ireland,"
                                   "vereinigtes königreich,royaume-uni,regno unito",
           "london,manchester,birmingham,leeds,glasgow,edinburgh,liverpool,bristol,sheffield,newcastle,nottingham,"
           "cambridge,oxford,cardiff,belfast,leicester,brighton,reading,southampton,milton keynes,aberdeen,york"),
    "DK": ("Denmark", True, "denmark,danmark,dänemark,danemark", "copenhagen,københavn,kobenhavn,aarhus,odense,aalborg"),
    "SE": ("Sweden", True, "sweden,sverige,schweden,suède", "stockholm,gothenburg,göteborg,goteborg,malmö,malmo,uppsala,"
                                                          "linköping,västerås,örebro,lund,umeå,helsingborg"),
    "NO": ("Norway", True, "norway,norge,norwegen,norvège", "oslo,bergen,trondheim,stavanger,drammen,tromsø,kristiansand"),
    "FI": ("Finland", True, "finland,suomi,finnland,finlande", "helsinki,espoo,tampere,vantaa,oulu,turku,jyväskylä,lahti"),
    "IS": ("Iceland", True, "iceland,ísland,island", "reykjavik,reykjavík"),
    "PL": ("Poland", True, "poland,polska,polen,pologne", "warsaw,warszawa,kraków,krakow,cracow,wrocław,wroclaw,poznań,"
                                                       "poznan,gdańsk,gdansk,łódź,lodz,katowice,lublin,szczecin,gdynia"),
    "CZ": ("Czechia", True, "czechia,czech republic,česko,cesko,tschechien,république tchèque",
           "prague,praha,brno,ostrava,plzeň,plzen,olomouc"),
    "SK": ("Slovakia", True, "slovakia,slovensko,slowakei", "bratislava,košice,kosice,žilina"),
    "HU": ("Hungary", True, "hungary,magyarország,magyarorszag,ungarn,hongrie", "budapest,debrecen,szeged,pécs,győr"),
    "RO": ("Romania", True, "romania,românia,rumänien,roumanie", "bucharest,bucurești,bucuresti,cluj-napoca,cluj,iași,iasi,"
                                                               "timișoara,timisoara,brașov,brasov,constanța"),
    "BG": ("Bulgaria", True, "bulgaria,българия,bulgarien", "sofia,plovdiv,varna,burgas"),
    "GR": ("Greece", True, "greece,ελλάδα,hellas,griechenland,grèce", "athens,athína,thessaloniki,patras,heraklion"),
    "HR": ("Croatia", True, "croatia,hrvatska,kroatien", "zagreb,split,rijeka,osijek"),
    "SI": ("Slovenia", True, "slovenia,slovenija,slowenien", "ljubljana,maribor"),
    "EE": ("Estonia", True, "estonia,eesti,estland", "tallinn,tartu"),
    "LV": ("Latvia", True, "latvia,latvija,lettland", "riga,rīga"),
    "LT": ("Lithuania", True, "lithuania,lietuva,litauen", "vilnius,kaunas,klaipėda"),
    "MT": ("Malta", True, "malta", "valletta,sliema,st julian's,birkirkara"),
    "CY": ("Cyprus", True, "cyprus,κύπρος,zypern", "nicosia,limassol,larnaca,paphos"),
    "RS": ("Serbia", True, "serbia,srbija,serbien", "belgrade,beograd,novi sad"),
    "TR": ("Türkiye", False, "turkey,türkiye,turkiye,türkei", "istanbul,ankara,izmir,bursa,antalya"),
    "US": ("United States", False, "united states,usa,u.s.,u.s.a.,united states of america,vereinigte staaten",
           "new york,san francisco,los angeles,seattle,boston,chicago,austin,denver,atlanta,miami,washington dc,"
           "san diego,san jose,palo alto,mountain view,dallas,houston,philadelphia,portland,phoenix,pittsburgh"),
    "CA": ("Canada", False, "canada,kanada", "toronto,vancouver,montreal,montréal,ottawa,calgary,edmonton,waterloo,quebec"),
    "AU": ("Australia", False, "australia,australien", "sydney,melbourne,brisbane,perth,adelaide,canberra"),
    "NZ": ("New Zealand", False, "new zealand,aotearoa,neuseeland", "auckland,wellington,christchurch"),
    "AE": ("United Arab Emirates", False, "united arab emirates,uae,emirates", "dubai,abu dhabi,sharjah"),
    "SA": ("Saudi Arabia", False, "saudi arabia,ksa", "riyadh,jeddah,dammam"),
    "QA": ("Qatar", False, "qatar", "doha"),
    "IL": ("Israel", False, "israel", "tel aviv,jerusalem,haifa,herzliya"),
    "SG": ("Singapore", False, "singapore", ""),
    "IN": ("India", False, "india", "bangalore,bengaluru,mumbai,delhi,new delhi,hyderabad,pune,chennai,gurgaon,gurugram,noida"),
    "JP": ("Japan", False, "japan", "tokyo,osaka,kyoto,yokohama,fukuoka"),
    "BR": ("Brazil", False, "brazil,brasil", "são paulo,sao paulo,rio de janeiro,belo horizonte,curitiba,porto alegre"),
    "MX": ("Mexico", False, "mexico,méxico", "mexico city,ciudad de méxico,guadalajara,monterrey"),
    "ZA": ("South Africa", False, "south africa", "cape town,johannesburg,durban,pretoria"),
}

NAMES = {k: v[0] for k, v in C.items()}
EUROPE = {k for k, v in C.items() if v[1]}

ADZUNA = {"AT", "AU", "BE", "BR", "CA", "CH", "DE", "ES", "FR", "GB", "IN", "IT", "MX", "NL", "NZ", "PL", "SG", "US", "ZA"}
CAREERJET_LOCALE = {"DE": "de_DE", "NL": "nl_NL", "AT": "de_AT", "CH": "de_CH", "BE": "nl_BE", "FR": "fr_FR",
                    "IT": "it_IT", "ES": "es_ES", "PT": "pt_PT", "IE": "en_IE", "GB": "en_GB", "DK": "da_DK",
                    "SE": "sv_SE", "NO": "no_NO", "FI": "fi_FI", "PL": "pl_PL", "CZ": "cs_CZ", "SK": "sk_SK",
                    "HU": "hu_HU", "RO": "ro_RO", "GR": "el_GR", "TR": "tr_TR", "US": "en_US", "CA": "en_CA",
                    "AU": "en_AU", "NZ": "en_NZ", "AE": "en_AE", "SG": "en_SG", "IN": "en_IN", "ZA": "en_ZA",
                    "LU": "fr_LU", "BR": "pt_BR", "MX": "es_MX", "JP": "ja_JP"}


def _rx(words):
    ws = sorted({w.strip() for w in words.split(",") if w.strip()}, key=len, reverse=True)
    if not ws:
        return None
    return re.compile(r"(?<![\w])(" + "|".join(re.escape(w) for w in ws) + r")(?![\w])", re.I)


_NAME_RX = {k: _rx(v[2]) for k, v in C.items()}
_CITY_RX = {k: _rx(v[3]) for k, v in C.items()}
_ISO = re.compile(r"(?:^|[,(/|\-–]\s*)([A-Z]{2})\s*(?:\)|$|,)")
_ISO_ALIAS = {"UK": "GB"}

REMOTE_WORDS = re.compile(r"(?i)\b(remote|remotely|work from home|wfh|home ?office|homeoffice|anywhere|telecommute|"
                          r"fully distributed|distributed team)\b")
WORLD = re.compile(r"(?i)\b(worldwide|anywhere|global|globally|international|any location|all countries)\b")
EU_REGION = re.compile(r"(?i)\b(europe|european|emea|eu|eea|cet|cest|gmt\+[0-3]|utc\+[0-3]|dach|benelux|nordics?|"
                       r"schengen|uk/eu|eu/uk)\b")
OTHER_REGION = re.compile(r"(?i)\b(us only|usa only|u\.s\. only|americas|north america|latam|latin america|apac|asia|"
                          r"anz|canada only|us timezones?|est|pst|cst)\b")


def detect(location, text=""):
    """Country code found in a location string, else None. Names win over cities, cities over ISO codes."""
    loc = location or ""
    hits = []
    for k, rx in _NAME_RX.items():
        m = rx and rx.search(loc)
        if m:
            hits.append((m.start(), k))
    if hits:
        return sorted(hits)[0][1]
    for k, rx in _CITY_RX.items():
        m = rx and rx.search(loc)
        if m:
            hits.append((m.start(), k))
    if hits:
        return sorted(hits)[0][1]
    m = _ISO.search(loc.strip())
    if m:
        code = _ISO_ALIAS.get(m.group(1), m.group(1))
        if code in C:
            return code
    return None


def remote_region(location):
    """'world' | 'europe' | 'other' | None (nothing stated)."""
    loc = location or ""
    if EU_REGION.search(loc):
        return "europe"
    if OTHER_REGION.search(loc):
        return "other"
    if WORLD.search(loc):
        return "world"
    return None


def resolve(location, remote, hint, selected, scope):
    """Decide the country tag for a posting and whether to keep it.
    Returns (country, keep, reason). country is an ISO code or 'REMOTE'."""
    selected = {c.upper() for c in selected or []}
    if hint:
        hint = hint.upper()
        if hint == "REMOTE":
            remote = True
        elif hint in C:
            if hint in selected:
                return hint, True, ""
            # a remote posting from a national board can still be open to you
            if not (remote and scope in ("europe", "worldwide") and hint in EUROPE):
                return hint, False, "country not selected"
            return "REMOTE", True, ""
    country = detect(location)
    if country and country in selected:
        return country, True, ""
    if remote:
        if scope == "off":
            return country or "REMOTE", False, "remote jobs are switched off"
        region = remote_region(location)
        if country and country not in selected:
            if scope == "worldwide" or (scope == "europe" and country in EUROPE and region in ("europe", "world")):
                return "REMOTE", True, ""
            return country, False, "remote, but tied to a country you did not select"
        if scope == "countries":
            return "REMOTE", False, "remote without one of your countries"
        if region == "other" and scope != "worldwide":
            return "REMOTE", False, "remote, restricted to another region"
        return "REMOTE", True, ""
    if country:
        return country, False, "country not selected"
    return "", False, "country not recognised"

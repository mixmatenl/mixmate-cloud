"""Lesinhoud van de MIXMATE Academy.

Opbouw per cursus: introductie, onderdelen (elk met eigen vragen), samenvatting, eindtoets.
De antwoorden van de eindtoets staan alleen op de server.
Regels die nog niet vaststaan zijn gemarkeerd met "NOG IN TE VULLEN".

Bloktypen: text, list, callout (tip|warn|todo), anim, cards (omdraaien), steps (doorklikken),
order (op volgorde zetten), choice (praktijksituatie), calc (kalibratierekenaar).
"""

import random

def T(text): return {"t": "text", "text": text}
def H(text): return {"t": "heading", "text": text}
def L(*items): return {"t": "list", "items": list(items)}
def TIP(text): return {"t": "callout", "kind": "tip", "text": text}
def WARN(text): return {"t": "callout", "kind": "warn", "text": text}
def TODO(text): return {"t": "callout", "kind": "todo", "text": "NOG IN TE VULLEN: " + text}
def ANIM(name, caption): return {"t": "anim", "name": name, "caption": caption}
def CARDS(*items): return {"t": "cards", "items": [list(i) for i in items]}
def STEPS(*items): return {"t": "steps", "items": [list(i) for i in items]}
def ORDER(prompt, *items): return {"t": "order", "prompt": prompt, "items": list(items)}
def CHOICE(q, *options): return {"t": "choice", "q": q, "options": [list(o) for o in options]}
def CALC(): return {"t": "calc"}
def Q(q, options, answer, explain):
    # Vaste husseling per vraag, zodat het goede antwoord niet op een voorspelbare plek staat
    order = list(range(len(options)))
    random.Random(q).shuffle(order)
    return {"q": q, "options": [options[i] for i in order], "answer": order.index(answer), "explain": explain}

# ── Onderdelen die voor de MATE.1-familie gelijk zijn ────────────────────────

def _part_cocktail():
    return {"title": "Zo maakt de machine een cocktail", "blocks": [
        T("Een MIXMATE-machine is in de kern een verzameling pompen die heel precies worden aangestuurd. De machine staat achter de bar en wordt bediend door de bartender, niet door de gast. De gast bestelt aan de bar, de bartender kiest de cocktail op het scherm, de machine zoekt op welke ingrediënten daarbij horen en laat per ingrediënt de juiste pomp draaien. Wie dat begrijpt, kan bijna elke vraag en storing zelf beredeneren."),
        ANIM("pour", "Elk reservoir heeft een eigen pomp. De machine doseert de ingrediënten na elkaar in het glas."),
        H("Drie bouwstenen"),
        CARDS(("Ingrediënt", "Wat er in het reservoir zit, bijvoorbeeld wodka of limoensap. Een ingrediënt kan een afbeelding en een categorie hebben en kan als koolzuurhoudend gemarkeerd zijn."),
              ("Pomp", "De motor met leiding die één ingrediënt verplaatst. Elke pomp heeft een nummer (slot) en een eigen snelheid in ml per seconde."),
              ("Recept", "De cocktail: welke ingrediënten, hoeveel ml van elk, in welke volgorde en in welk glas.")),
        H("Van tik op het scherm tot vol glas"),
        STEPS(("Kiezen", "De bartender kiest het recept dat de gast heeft besteld. De machine zoekt de ingrediënten op in de volgorde die in het recept staat."),
              ("Koppelen", "Per ingrediënt zoekt de machine de pomp waaraan dat ingrediënt gekoppeld is."),
              ("Doseren", "De pompen doseren één voor één. Heeft de machine een weegcel, dan stopt elke stap bij het juiste gewicht. Zonder weegcel rekent de machine met tijd: hoeveelheid gedeeld door de snelheid van de pomp."),
              ("Klaar", "De voortgang loopt op het scherm mee. Een bestelling kan tussendoor worden geannuleerd, de pompen stoppen dan.")),
        H("Gewicht of tijd?"),
        ANIM("weigh", "Met een weegcel meet de machine wat er echt in het glas komt."),
        T("Doseren op gewicht is het meest betrouwbaar: een bijna leeg reservoir of een iets stroperige siroop maakt dan weinig uit. Doseren op tijd is alleen zo goed als de kalibratie. Daarom is kalibreren geen bijzaak."),
        H("Ingrediënten die de bartender zelf toevoegt"),
        T("Staat in een recept een ingrediënt dat aan geen enkele pomp hangt, dan slaat de machine die stap over bij het pompen. Het scherm behandelt het als handmatige stap. Denk aan iets wat je los in of op het glas doet."),
        TIP("Mist er iets in het glas en is er geen foutmelding? Controleer of het ingrediënt wel aan een pomp gekoppeld is."),
        ORDER("Zet de stappen van een bestelling in de juiste volgorde.",
              "De bartender kiest de cocktail", "De machine zoekt per ingrediënt de gekoppelde pomp", "De pompen doseren één voor één", "De cocktail is klaar"),
    ], "questions": [
        Q('Wat bepaalt hoe lang een pomp draait op een machine zonder weegcel?', ['De inhoud van het glas, verdeeld over het aantal ingrediënten', 'De hoeveelheid in het recept en de gekalibreerde snelheid van de pomp', 'De hoeveelheid in het recept en het gewicht dat er al in het glas zit'], 1, 'Tijd is hoeveelheid gedeeld door ml per seconde. Wegen kan alleen met een weegcel.'),
        Q('Waar leg je vast dat een Gin Tonic uit 50 ml gin en 150 ml tonic bestaat?', ['In het recept, per ingrediënt', 'Bij de pompen van gin en tonic, als vaste dosering', 'Bij het glas, als verhouding van de inhoud'], 0, 'Een pomp kent alleen haar snelheid en ingrediënt; het glas alleen zijn inhoud.'),
        Q('Een ingrediënt is aan geen pomp gekoppeld. Wat doet de machine bij het pompen?', ['Ze breekt de bestelling af en meldt welke pomp ontbreekt', 'Ze slaat die stap over en pompt de rest gewoon', 'Ze verdeelt de hoeveelheid over de andere ingrediënten'], 1, 'Er komt geen pomp aan te pas, dus jij moet dat ingrediënt zelf toevoegen of de koppeling herstellen.'),
    ]}

def _part_setup(extra_blocks=(), extra_questions=()):
    return {"title": "Instellen: ingrediënten, pompen, glazen en recepten", "blocks": [
        T("Een nieuwe machine, of een machine op een nieuwe locatie, richt je in een vaste volgorde in. Sla je een stap over, dan merk je dat pas bij de eerste bestelling en dat wil je niet met een volle bar voor je."),
        ORDER("In welke volgorde richt je een lege machine in?", "Ingrediënten aanmaken", "Ingrediënten aan pompen koppelen", "Pompen kalibreren", "Recepten en glazen controleren", "Een proefcocktail maken"),
        H("Pompen en ingrediënten"),
        L("Elk reservoir hoort bij precies één pomp. Loop na het aankoppelen elke leiding na: reservoir, leiding, pompnummer.",
          "Wissel je een reservoir voor een ander ingrediënt, reinig dan eerst de leiding en pas de koppeling in de software aan.",
          "Een pomp die je niet gebruikt kun je beter uitzetten dan op een oud ingrediënt laten staan."),
        WARN("Een verkeerde koppeling geeft geen foutmelding. De machine pompt dan vol vertrouwen het verkeerde ingrediënt."),
        H("Kalibreren"),
        ANIM("calibrate", "Pomp een vaste tijd in een maatbeker en leg vast hoeveel eruit kwam."),
        STEPS(("Klaarzetten", "Zet een lege maatbeker onder de slang van de pomp en zorg dat er genoeg vloeistof in het reservoir zit."),
              ("Looptijd kiezen", "Kies tussen 3 en 15 seconden. Langer is nauwkeuriger: een afleesfout van een paar ml telt dan minder zwaar."),
              ("Draaien", "Start de kalibratie en blijf erbij tot de pomp stopt."),
              ("Meten", "Lees de maatbeker op ooghoogte af, of gebruik de gemeten waarde als de weegschaal actief is."),
              ("Opslaan", "Vul het aantal ml in en sla op. De machine berekent de nieuwe snelheid.")),
        CALC(),
        H("Glazen en recepten"),
        T("Aan een recept hangt een glas met een vaste inhoud. Past de totale hoeveelheid niet in het gekozen glas, dan vraagt de machine je een groter glas te kiezen of de hoeveelheden te verkleinen. Glazen uit de MIXMATE-webshop kun je ook kiezen."),
        H("Van ingrediënt wisselen"),
        T("Achter de machine staan reservoirs. Ga je op een leiding van het ene ingrediënt naar het andere, bijvoorbeeld van vodka naar gin, dan reinig je de leiding altijd eerst. Het reinigingsmiddel is blauw. Zo zie je precies wanneer er drank uit de leiding komt en geen reinigingsmiddel meer."),
        ANIM("flush", "Eerst blauw reinigingsmiddel, daarna doorspoelen met de nieuwe drank tot al het blauw weg is."),
        ORDER("Je wisselt van vodka naar gin. Zet de stappen in de juiste volgorde.",
              "Vodkareservoir afkoppelen", "Water met reinigingsmiddel aankoppelen", "Leiding spoelen", "Gin aankoppelen", "Leiding doorspoelen tot er geen blauw meer uit komt"),
        TIP("Pas in de software ook aan dat er nu gin aan deze pomp hangt."),
        CHOICE("Je spoelt door met gin en de vloeistof is nog lichtblauw. Wat doe je?",
               ("Stoppen, dat laatste restje verdwijnt in de mixer", "Nooit. Zolang je blauw ziet, zit er reinigingsmiddel in de leiding.", False),
               ("Doorgaan met doorspoelen tot er geen blauw meer te zien is", "Goed. Pas dan is de leiding klaar om uit te schenken.", True),
               ("Nog een keer met water en reinigingsmiddel spoelen", "Dan begin je opnieuw met blauw. Doorspoelen met gin is wat nodig is.", False)),
        *extra_blocks,
    ], "questions": [
        Q('Welke looptijd geeft de nauwkeurigste kalibratie?', ['3 seconden, omdat het reservoir dan nauwelijks leger wordt', '15 seconden, omdat een afleesfout dan minder meetelt', 'Elke looptijd even nauwkeurig, de machine rekent het om'], 1, 'Dezelfde afleesfout is bij een grote hoeveelheid procentueel kleiner.'),
        Q('Wat gebeurt er als een ingrediënt aan de verkeerde pomp gekoppeld is?', ['De weegcel merkt het verschil en stopt de pomp', 'Er komt zonder waarschuwing iets verkeerds in het glas', 'De machine slaat het ingrediënt over tot je het herstelt'], 1, 'Een weegcel meet gewicht, niet wat het is.'),
        Q('Een recept past niet in het gekozen glas. Wat doe je?', ['Een groter glas kiezen of de hoeveelheden verkleinen', 'De pompen van dat recept opnieuw kalibreren op het kleinere glas', 'Het recept zo laten, de machine schaalt zelf tot de rand'], 0, 'Glasinhoud en recept moeten bij elkaar passen.'),
        *extra_questions,
    ]}

def _part_service():
    return {"title": "Dagelijks gebruik en storingen", "blocks": [
        T("Tijdens een dienst draait het om rust: de machine moet doorwerken en jij moet snel weten waar je kijkt. Werk altijd van simpel naar ingewikkeld: eerst het reservoir, dan de leiding, dan de instellingen, dan de software."),
        H("Meldingen die je tegenkomt"),
        CARDS(("Machine is geblokkeerd", "Er loopt een spoelroutine die de machine op slot zet. Wacht tot die klaar is."),
              ("Bezig met spoelen", "Tijdens het spoelen kun je niet bestellen. Probeer het daarna opnieuw."),
              ("Leiding geblokkeerd", "Na het spoelen zijn de gespoelde leidingen een paar minuten niet te gebruiken."),
              ("Recept niet gevonden", "Het recept is verwijderd of het scherm is niet bijgewerkt. Ga terug naar het overzicht.")),
        ANIM("flush", "Spoelen met blauw reinigingsmiddel, daarna doorspoelen met het ingrediënt tot het blauw weg is."),
        H("Zoeken naar de oorzaak"),
        STEPS(("Reservoir", "Zit er nog genoeg in en is het goed aangekoppeld?"),
              ("Leiding", "Zitten er knikken, lekkages of luchtbellen in?"),
              ("Koppeling", "Hangt het juiste ingrediënt aan de juiste pomp en staat de pomp aan?"),
              ("Kalibratie", "Klopt de hoeveelheid in een maatbeker met het recept?"),
              ("Software", "Start de app opnieuw via de instellingen (dit herstart alleen de software en duurt enkele seconden). Kijk daarna of er een update klaarstaat."),
              ("Doorschakelen", "Lukt het niet, meld het probleem dan met machine, tijdstip, wat je zag en wat je al hebt geprobeerd.")),
        CHOICE("Vrijdagavond, rij aan de bar. Een gast zegt dat de cocktail alleen naar tonic smaakt. Wat doe je eerst?",
               ('De pompen uit dat recept opnieuw kalibreren', 'Dat kost tijd. Kijk eerst of er wel iets door de leiding komt.', False),
               ('Reservoir en leiding van de sterke drank controleren', 'Goed. Een leeg reservoir of lucht in de leiding zie en verhelp je snel.', True),
               ('De app herstarten en de cocktail opnieuw maken', 'Een herstart vult geen leeg reservoir of lege leiding.', False)),
        CHOICE("Een gast bedenkt zich terwijl de machine al schenkt. Wat doe je als bartender?",
               ('Het glas wegnemen, de weegcel stopt de pompen dan vanzelf', 'Daar kun je niet op rekenen en je knoeit. Annuleer op het scherm.', False),
               ('De bestelling op het scherm annuleren, de pompen stoppen', 'Goed.', True),
               ('De bestelling laten aflopen, onderbreken kan niet', 'Annuleren kan wel.', False)),
        H("Updates, back-up en portaal"),
        L("Machines krijgen updates op afstand; in de instellingen kun je controleren of er een nieuwe versie is.",
          "Een machine koppel je aan het portaal met de koppelcode of de QR-code op het scherm.",
          "Via het portaal kun je van een gekoppelde machine een back-up maken van recepten, ingrediënten, glazen en categorieën."),
        WARN("De knoppen om demodata te laden of te wissen zijn bedoeld voor demonstraties. Wissen laat een lege machine achter. Gebruik dit nooit op een machine van een klant."),
    ], "questions": [
        Q('Waar begin je met zoeken bij een smaakklacht?', ['Bij reservoir en leiding van de ingrediënten in die cocktail', 'Bij de kalibratie van alle pompen, voor de zekerheid', 'Bij een herstart van de app, dat lost meestal veel op'], 0, 'Van simpel naar ingewikkeld.'),
        Q('Waarom kan een leiding vlak na het spoelen niet gebruikt worden?', ['De leiding is na het spoelen een paar minuten geblokkeerd', 'De pomp moet na water eerst opnieuw gekalibreerd worden', 'De machine wacht tot de weegcel weer op nul staat'], 0, 'Gebruik die tijd om de ingrediënten aan te sluiten.'),
        Q('Wat vermeld je als je een storing doorgeeft?', ['De foutmelding en het serienummer, de rest zoekt een collega zelf uit', 'Machine, tijdstip, wat je zag en wat je al hebt geprobeerd', 'Welke cocktail besteld werd en of de gast tevreden was'], 1, 'Zonder wat je al probeerde doet je collega hetzelfde werk opnieuw.'),
    ]}

def _machine(mid, title, summary, models_text, pumps_text, extra_setup=(), extra_q=(), final_extra=()):
    return {
        "id": mid, "title": title, "minutes": 25, "summary": summary, "pass_ratio": 0.8,
        "intro": {"text": "In deze cursus leer je de " + title + " kennen: hoe de machine een cocktail maakt, hoe je haar inricht en wat je doet als het tijdens een dienst misgaat. Na elk onderdeel beantwoord je een paar vragen en aan het eind volgt een toets over alles.",
                  "goals": ["Uitleggen hoe de machine een cocktail maakt", "Ingrediënten koppelen en pompen kalibreren", "Een storing stap voor stap onderzoeken", "Een klant het verschil met de andere modellen uitleggen"]},
        "parts": [
            {**_part_cocktail(), "blocks": [H("Dit is de " + title), T(models_text), ANIM("models:" + mid, pumps_text), *_part_cocktail()["blocks"]]},
            _part_setup(extra_setup, extra_q),
            _part_service(),
        ],
        "recap": ["Een cocktail is een recept; elk ingrediënt hangt aan een eigen pomp.",
                    "Met weegcel doseert de machine op gewicht, zonder weegcel op tijd.",
                    "Inrichten doe je in vaste volgorde: ingrediënten, koppelen, kalibreren, recepten, proefcocktail.",
                    "Storingen zoek je van simpel naar ingewikkeld: reservoir, leiding, koppeling, kalibratie, software.",
                    pumps_text],
        "questions": [
            Q('Een nieuwe collega vraagt waarom kalibreren nodig is. Wat is het beste antwoord?', ['Zodat de machine weet hoeveel ml een pomp per seconde geeft', 'Zodat de machine weet welk ingrediënt aan welke pomp hangt', 'Zodat de leiding gevuld is voordat de eerste bestelling komt'], 0, 'Koppelen en doorspoelen zijn andere stappen.'),
            Q('Welke volgorde is juist?', ['Koppelen aan pompen, kalibreren, daarna ingrediënten aanmaken', 'Ingrediënten aanmaken, koppelen aan pompen, kalibreren', 'Ingrediënten aanmaken, proefcocktail, daarna koppelen en kalibreren'], 1, 'Eerst wat, dan waaraan, dan hoeveel, dan proeven.'),
            Q('Wat doet een weegcel?', ['Ze meet hoeveel er in het glas komt, zodat de pomp op tijd stopt', 'Ze meet hoeveel er nog in het reservoir zit, zodat je op tijd wisselt', 'Ze controleert of het juiste ingrediënt in het glas komt'], 0, 'Ze weegt het glas; de voorraad in het reservoir en soort drank ziet ze niet.'),
            Q('Er zit niets van een bepaald ingrediënt in de cocktail en er is geen foutmelding. Wat controleer je?', ['De koppeling aan een pomp, het reservoir en de leiding', 'De glasinhoud in het recept en de weegcel', 'De snelheid van de pomp bij de kalibratie'], 0, 'Niets in het glas wijst op koppeling of aanvoer, niet op een kleine afwijking.'),
            Q('Wat mag nooit op een machine van een klant?', ['Een pomp opnieuw kalibreren zonder de maker te bellen', 'Zomaar demodata laden of wissen', 'Een back-up maken via het portaal'], 1, 'Wissen laat een lege machine achter. Kalibreren en een back-up zijn gewoon werk.'),
            Q('Hoe koppel je een machine aan het portaal?', ['Met de koppelcode of QR-code die de machine toont', 'Met het serienummer, de machine verschijnt dan vanzelf', 'Met je wachtwoord van het portaal in te voeren op de machine'], 0, 'De koppelcode of QR-code bewijst dat je bij de machine staat.'),
            *final_extra,
        ],
        "practical": "Heeft op een " + title + " een ingrediënt gekoppeld, een pomp gekalibreerd en een proefcocktail gemaakt.",
    }

def _soon(mid, title):
    return {
        "id": mid, "title": title, "minutes": 25, "summary": "Cursus in voorbereiding.", "pass_ratio": 0.8,
        "intro": {"text": "Deze cursus over de " + title + " wordt nog gevuld.", "goals": ["Het model herkennen en uitleggen", "De machine inrichten", "Storingen onderzoeken"]},
        "parts": [{"title": t, "blocks": [TODO(x)], "questions": []} for t, x in (
            ("Het model", "specificaties, aantal pompen, afmetingen, aansluitingen en verschillen met de MATE.1-serie."),
            ("Inrichten", "hoe je deze machine aansluit, vult en kalibreert."),
            ("Gebruik en storingen", "bediening, onderhoud en bekende problemen."))],
        "recap": [], "questions": [], "practical": "",
    }

MACHINES = [
    _machine("mate1", "MATE 1", "Het basismodel met peristaltische pompen.",
             "De MATE.1 is het basismodel. Ze werkt met peristaltische pompen: een rol knijpt een slang dicht en duwt de vloeistof vooruit, zodat de drank alleen de slang raakt. De MATE.1 heeft geen koolzuur (CO2) en geen ventielen. Er zijn uitvoeringen tot 16 pompen.",
             "De MATE.1: peristaltische pompen, tot 16 stuks, zonder CO2.",
             final_extra=(Q('Heeft de standaard MATE.1 een CO2-aansluiting met ventielen?', ['Ja, voor de koolzuurhoudende mixers', 'Nee, die zit op de CO2-uitvoering en de PRO', 'Ja, maar die staat standaard uit in de software'], 1, 'De standaard MATE.1 heeft alleen peristaltische pompen.'),)),
    _machine("mate1-co2", "MATE 1 + CO2", "De MATE.1 met koolzuur en ventielen voor bruisende mixers.",
             "De MATE.1 CO2 is de MATE.1 met koolzuur erbij. Naast de gewone peristaltische pompen heeft ze ventielen: die gaan open en dicht en laten de druk het werk doen. In de software markeer je een ingrediënt als koolzuurhoudend.",
             "De MATE.1 + CO2: pompen voor gewone ingrediënten, ventielen voor koolzuurhoudende.",
             extra_setup=(H("Extra bij CO2"), ANIM("co2", "Bij een ventiel duwt de druk de drank door de leiding."),
                          L("Het spoelscherm toont alleen de peristaltische pompen. De ventielleidingen spoel je daar dus niet mee."),
                          WARN("Werk je aan leidingen met druk, zorg dan eerst dat de druk eraf is."),
                          TODO("hoe je de CO2-fles aansluit en wisselt, de juiste druk en hoe je de ventielleidingen schoonmaakt.")),
             extra_q=(Q('Welk onderdeel heeft de CO2-uitvoering extra?', ['Ventielen voor koolzuurhoudende ingrediënten', 'Snellere peristaltische pompen voor mixers', 'Een tweede weegcel voor bruisende dranken'], 0, 'Koolzuurhoudende dranken lopen via ventielen.'),),
             final_extra=(Q('Spoel je de ventielleidingen via het spoelscherm?', ['Ja, als je alle leidingen selecteert', 'Nee, dat scherm toont alleen de peristaltische pompen', 'Ja, mits je eerst de CO2-fles op water aansluit'], 1, 'Ventielleidingen vragen een aparte aanpak.'),)),
    _machine("mate1-pro", "MATE 1 PRO", "Het grote model voor veel ingrediënten en drukke locaties.",
             "De MATE.1 PRO is het grootste model van de MATE.1-serie. Ze is bedoeld voor 16 tot 32 pompen en ondersteunt koolzuur en ventielen. Meer pompen betekent meer keuze op de kaart, maar ook meer leidingen om bij te houden.",
             "De MATE.1 PRO: 16 tot 32 pompen, met CO2 en ventielen.",
             extra_setup=(H("Extra bij de PRO"), ANIM("co2", "Bij een ventiel duwt de druk de drank door de leiding."),
                          L("Label reservoirs en leidingen met het pompnummer. Bij 32 leidingen is gokken geen optie.",
                            "Kalibreer in vaste volgorde, van pomp 1 omhoog, en houd bij waar je bent.",
                            "Het spoelscherm toont alleen de peristaltische pompen; ventielleidingen spoel je daar niet mee."),
                          TODO("CO2 aansluiten, druk, en het schoonmaken van ventielleidingen.")),
             extra_q=(Q('Hoe houd je overzicht bij veel leidingen?', ['Reservoirs en leidingen labelen met het pompnummer', 'De reservoirs op alfabet zetten achter de machine', 'De koppelingen op het scherm uit je hoofd leren'], 0, 'Een label bij de leiding klopt ook als iemand anders invalt.'),),
             final_extra=(Q('Voor hoeveel pompen is de MATE.1 PRO bedoeld?', ['8 tot 16', '16 tot 32', '24 tot 48'], 1, '16 tot 32.'),)),
    _soon("mate2", "MATE 2"),
    _soon("mate2-pro", "MATE 2 PRO"),
]

# ── Overige cursussen ────────────────────────────────────────────────────────

OTHER = [{'id': 'schoonmaken',
  'title': 'Spoelen en hygiëne',
  'minutes': 7,
  'summary': 'Leidingen reinigen en weer doorspoelen. Deze cursus moet je foutloos halen.',
  'pass_ratio': 1.0,
  'lessons': [{'title': 'Van ingrediënt wisselen',
               'points': ['Achter de machine staan reservoirs.',
                          '1. Koppel het reservoir met de oude drank af, bijvoorbeeld vodka.',
                          '2. Koppel water met reinigingsmiddel aan.',
                          '3. Spoel de leiding. Selecteer op het spoelscherm precies de leidingen die op het reinigingswater zitten.',
                          '4. Koppel de nieuwe drank aan, bijvoorbeeld gin.',
                          '5. Spoel de leiding door tot er geen reinigingsmiddel meer uit komt.']},
              {'title': 'Blauw betekent: nog niet klaar',
               'points': ['Het reinigingsmiddel is blauw gekleurd, zodat je het duidelijk van de drank kunt onderscheiden.',
                          'Zie je nog blauw, ook lichtblauw, dan ga je door met doorspoelen. Schenk niets uit die leiding.',
                          'Na het spoelen is een leiding een paar minuten geblokkeerd. Koppel in die tijd de drank aan.',
                          'Dreigt de lekbak vol te raken? Druk op Pauze, leeg hem en hervat.']},
              {'title': 'Werkafspraken MIXMATE',
               'points': ['NOG IN TE VULLEN: hoe vaak er gereinigd wordt (per dag, per evenement, per week).',
                          'NOG IN TE VULLEN: welk reinigingsmiddel wordt gebruikt en in welke dosering.',
                          'NOG IN TE VULLEN: hoe reservoirs en siropen na openen worden bewaard en hoe lang.']}],
  'questions': [{'q': 'Je wisselt op een leiding van vodka naar gin. Wat koppel je direct na het afkoppelen van de vodka aan?',
                 'options': ['Het ginreservoir, zodat de gin de vodka wegduwt', 'Water met reinigingsmiddel', 'Een reservoir met alleen schoon water'],
                 'answer': 1,
                 'explain': 'Eerst reinigen, en dat doe je met water met reinigingsmiddel.'},
                {'q': 'De lekbak raakt tijdens het doorspoelen bijna vol. Wat doe je?',
                 'options': ['Op Stop drukken, legen en de volgende leiding doen', 'De lekbak onder het doorspoelen voorzichtig wisselen', 'Op Pauze drukken, legen en daarna hervatten'],
                 'answer': 2,
                 'explain': 'Met Pauze kun je legen en daarna gewoon hervatten.'},
                {'q': 'Wanneer is het doorspoelen met de nieuwe drank klaar?',
                 'options': ['Als er geen blauw reinigingsmiddel meer uit de leiding komt',
                             'Als het blauw lichter is geworden en de drank goed ruikt',
                             'Na dezelfde tijd als waarmee je de leiding hebt gespoeld'],
                 'answer': 0,
                 'explain': 'Elk spoor blauw betekent dat er nog reinigingsmiddel in zit.'}],
  'practical': 'Heeft onder toezicht een volledige spoeling en het doorspoelen uitgevoerd.'},
 {'id': 'verkoopmethodes',
  'title': 'Verkoopmethodes',
  'minutes': 3,
  'summary': 'Hoe een klant bij ons koopt.',
  'lessons': [{'title': 'Offerte via het portaal',
               'points': ['Een offerteaanvraag doorloopt deze stappen: Open, In behandeling, Adviesgesprek gepland, Prijsvoorstel verstuurd, Afgesloten.',
                          'Zet de status steeds goed, zodat een collega ziet waar de klant staat.',
                          'Een prijsvoorstel verstuur je vanuit de offerte; de klant krijgt het per e-mail.']},
              {'title': 'Andere manieren van verkopen',
               'points': ['NOG IN TE VULLEN: welke vormen jullie aanbieden (koop, huur, lease, evenementen) en wanneer je welke voorstelt.',
                          'NOG IN TE VULLEN: betaal- en levervoorwaarden en wie korting mag geven.']}],
  'questions': [],
  'practical': ''},
 {'id': 'sales',
  'title': 'Salesinstructies',
  'minutes': 3,
  'summary': 'Zo voer je een verkoopgesprek namens MIXMATE.',
  'lessons': [{'title': 'Het gesprek',
               'points': ['NOG IN TE VULLEN: openingsvragen (soort zaak of evenement, drukte, personeel, gewenste cocktails).',
                          'NOG IN TE VULLEN: de drie sterkste argumenten voor MIXMATE.',
                          'NOG IN TE VULLEN: veelgehoorde bezwaren en het antwoord daarop.']},
              {'title': 'Na het gesprek',
               'points': ['Leg afspraken vast bij de offerte in het portaal.',
                          'NOG IN TE VULLEN: binnen hoeveel dagen je opvolgt en wie dat doet.',
                          'Beloof niets over prijs, levertijd of functies wat je niet zeker weet.']}],
  'questions': [],
  'practical': ''},
 {'id': 'pilot',
  'title': 'Pilotprogramma',
  'minutes': 4,
  'summary': 'Wat er gebeurt met een pilotaanvraag.',
  'pass_ratio': 0.75,
  'lessons': [{'title': 'Van aanvraag tot besluit',
               'points': ['Een aanvraag komt binnen via mixmate.nl; info@mixmate.nl krijgt daarvan een e-mail.',
                          'De beheerder vindt de aanvragen in het portaal bij het onderdeel Pilot.',
                          'Een aanvraag heeft een status: nieuw, in behandeling, goedgekeurd of afgewezen.',
                          'NOG IN TE VULLEN: welke klanten in aanmerking komen en hoe lang een pilot duurt.']}],
  'questions': [{'q': 'Een horecazaak heeft een pilot aangevraagd en je gaat ermee aan de slag. Welke status zet je?',
                 'options': ['Nieuw', 'In behandeling', 'Goedgekeurd'],
                 'answer': 1,
                 'explain': 'Zo ziet iedereen dat de aanvraag is opgepakt; goedkeuren komt pas na het besluit.'},
                {'q': 'Waar komt de melding van een nieuwe pilotaanvraag binnen?',
                 'options': ['Per e-mail op info@mixmate.nl', 'Per e-mail bij alle medewerkers', 'Als melding op de machine van de aanvrager'],
                 'answer': 0,
                 'explain': 'Het portaal mailt info@mixmate.nl met de gegevens van de aanvrager.'}],
  'practical': ''},
 {'id': 'bijverkoop',
  'title': 'Bijverkoop',
  'minutes': 4,
  'summary': 'Wat je naast de machine kunt aanbieden.',
  'pass_ratio': 0.75,
  'lessons': [{'title': 'Ons aanbod naast de machine',
               'points': ['Glazen en servies, verbruiksartikelen, ingrediënten en siropen, en onderhoudssets: de klant bestelt ze in het portaal.',
                          'MIXCARE is verlengde garantie van 3, 4 of 5 jaar. De prijs hangt af van model, aantal pompen en looptijd.',
                          'De klant vraagt MIXCARE aan bij Garantie & MIXCARE in het portaal; wij bevestigen de aanvraag.',
                          'NOG IN TE VULLEN: op welk moment in het gesprek je wat aanbiedt.']}],
  'questions': [{'q': 'Een klant wil langer zeker zijn dat reparaties gedekt zijn. Wat bied je aan?',
                 'options': ['Een onderhoudsset', 'MIXCARE', 'Een pilot'],
                 'answer': 1,
                 'explain': 'MIXCARE is de verlengde garantie.'},
                {'q': 'Waar bestelt een klant nieuwe siropen?',
                 'options': ['In het portaal, bij Ingrediënten & siropen', 'In het portaal, bij Verbruiksartikelen', 'Via een melding bij Problemen melden'],
                 'answer': 0,
                 'explain': 'De winkel in het portaal heeft daar een eigen onderdeel voor.'}],
  'practical': ''},
 {'id': 'cijfers',
  'title': 'Verkoopcijfers',
  'minutes': 2,
  'summary': 'Waar we op sturen.',
  'lessons': [{'title': 'Cijfers en doelen',
               'points': ['NOG IN TE VULLEN: welke cijfers medewerkers mogen zien (aantallen machines, omzet, bijverkoop).',
                          'NOG IN TE VULLEN: de doelen voor dit jaar en hoe vaak we ze bespreken.',
                          'Verkoopcijfers zijn vertrouwelijk: deel ze niet buiten MIXMATE.']}],
  'questions': [],
  'practical': ''}]

WELCOME = [{
    "id": "welkom", "title": "Welkom bij MIXMATE", "minutes": 10, "summary": "Je eerste dag: wie we zijn en hoe je op weg komt.", "practical": "", "questions": [],
    "lessons": [
        {"title": "Wat we doen", "points": ["MIXMATE maakt cocktailmachines die achter de bar staan en door de bartender worden bediend.",
                                            "NOG IN TE VULLEN: het verhaal van MIXMATE, wat we belangrijk vinden en hoe we met klanten omgaan."]},
        {"title": "Je eerste week", "points": ["Je logt in met tweestapsverificatie: een authenticator-app of een code per e-mail.",
                                              "Volg je onboarding in deze volgorde en vraag een collega om de praktijk af te tekenen.",
                                              "NOG IN TE VULLEN: wie je aanspreekpunt is, werktijden, kleding en huisregels."]}],
}]

MODULES = WELCOME + MACHINES + OTHER

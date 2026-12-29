"""Lesinhoud van de MIXMATE Academy (proefversie).

De antwoorden staan alleen hier op de server; de browser krijgt ze pas na het inleveren.
Regels die nog niet vaststaan zijn gemarkeerd met "NOG IN TE VULLEN".
"""

MODULES = [
    {
        "id": "machine",
        "title": "De cocktailmachines",
        "minutes": 8,
        "summary": "De modellen, hoe de machine werkt, wat pompen en recepten met elkaar te maken hebben en hoe je kalibreert.",
        "pass_ratio": 0.75,
        "lessons": [
            {"title": "De modellen", "points": [
                "Er zijn twee modellen: de MATE.1 en de MATE.1 PRO.",
                "De MATE.1 gaat tot 16 pompen, de MATE.1 PRO is er voor 16 tot 32 pompen.",
                "NOG IN TE VULLEN: voor welke klant welk model het beste past, met afmetingen, aansluitingen en prijzen.",
            ]},
            {"title": "Zo maakt de machine een cocktail", "points": [
                "Elke leiding heeft een eigen pomp. Aan een pomp koppel je één ingrediënt.",
                "Een recept zegt hoeveel ml van elk ingrediënt nodig is. De machine laat de juiste pompen lang genoeg draaien.",
                "Zonder gekoppeld ingrediënt weet de machine niet dat iets beschikbaar is. Controleer dus altijd de koppeling als een cocktail ontbreekt.",
            ]},
            {"title": "Een pomp kalibreren", "points": [
                "Kalibreren is vastleggen hoeveel ml een pomp per seconde geeft. Klopt dat niet, dan klopt de smaak niet.",
                "Zet een lege maatbeker onder de slang en zorg dat er genoeg vloeistof in de fles zit.",
                "Kies de pomp en de looptijd (3 tot 15 seconden; langer is nauwkeuriger) en start de kalibratie.",
                "Meet hoeveel ml er uitkwam, of gebruik de weegschaal als die actief is, vul het in en sla op.",
            ]},
            {"title": "Eerste controle bij een klacht over de smaak", "points": [
                "Zit het juiste ingrediënt aan de juiste pomp?",
                "Is de fles niet leeg en komt er zuiver ingrediënt uit de leiding, geen water of lucht?",
                "Klopt de kalibratie van de pompen uit dat recept?",
            ]},
        ],
        "questions": [
            {"q": "Een klant zegt dat de Mojito waterig smaakt. Wat controleer je eerst?",
             "options": ["De kleur van het scherm", "Of de leidingen zuiver ingrediënt geven en goed gekalibreerd zijn", "Of de wifi aan staat"],
             "answer": 1, "explain": "Water in de leiding of een verkeerde kalibratie verandert de verhouding."},
            {"q": "Een cocktail staat niet op de kaart, terwijl de fles wel is aangesloten. Wat is het meest waarschijnlijk?",
             "options": ["Het ingrediënt is niet aan de pomp gekoppeld", "De machine is te warm", "Het glas ontbreekt op tafel"],
             "answer": 0, "explain": "De machine kent alleen ingrediënten die aan een pomp gekoppeld zijn."},
            {"q": "Je kalibreert een pomp en wilt zo nauwkeurig mogelijk meten. Wat kies je?",
             "options": ["3 seconden", "15 seconden", "De looptijd maakt niets uit"],
             "answer": 1, "explain": "Bij een langere looptijd weegt een kleine meetfout minder zwaar."},
            {"q": "Wat leg je vast bij het kalibreren?",
             "options": ["De prijs per cocktail", "Hoeveel ml de pomp per seconde geeft", "De temperatuur van de fles"],
             "answer": 1, "explain": "Daarmee rekent de machine de hoeveelheden uit."},
        ],
        "practical": "Heeft zelf een ingrediënt aan een pomp gekoppeld en die pomp gekalibreerd.",
    },
    {
        "id": "schoonmaken",
        "title": "Spoelen en hygiëne",
        "minutes": 7,
        "summary": "Leidingen spoelen en weer doorspoelen. Deze module moet je foutloos halen.",
        "pass_ratio": 1.0,
        "lessons": [
            {"title": "Leidingen spoelen", "points": [
                "Sluit de leidingen die je wilt spoelen aan op water.",
                "Open Spoelen en selecteer precies de leidingen die op water zitten.",
                "Start het spoelen. Daarna zijn die leidingen een paar minuten geblokkeerd; sluit ze in die tijd aan op de ingrediënten.",
            ]},
            {"title": "Doorspoelen met ingrediënt", "points": [
                "Sluit de leiding aan op het ingrediënt en druk op Start.",
                "Dreigt de lekbak vol te raken? Druk op Pauze en leeg hem.",
                "Druk op Stop zodra er puur ingrediënt uitkomt. Schenk niets uit een leiding die nog niet is doorgespoeld.",
            ]},
            {"title": "Werkafspraken MIXMATE", "points": [
                "NOG IN TE VULLEN: hoe vaak er gespoeld wordt (per dag, per evenement, per week).",
                "NOG IN TE VULLEN: welk schoonmaakmiddel wordt gebruikt en in welke dosering.",
                "NOG IN TE VULLEN: hoe geopende flessen en siropen worden bewaard en hoe lang.",
            ]},
        ],
        "questions": [
            {"q": "Welke leidingen selecteer je bij Spoelen?",
             "options": ["Altijd allemaal", "Alleen de leidingen die op water zitten", "Alleen de leidingen met sterke drank"],
             "answer": 1, "explain": "Een geselecteerde leiding die niet op water zit, pompt ingrediënt weg."},
            {"q": "De lekbak raakt tijdens het doorspoelen bijna vol. Wat doe je?",
             "options": ["Doorgaan en later dweilen", "De stekker eruit trekken", "Op Pauze drukken en de lekbak legen"],
             "answer": 2, "explain": "Met Pauze kun je legen en daarna gewoon hervatten."},
            {"q": "Wanneer druk je bij het doorspoelen op Stop?",
             "options": ["Zodra er puur ingrediënt uitkomt", "Na precies één minuut", "Zodra de pomp geluid maakt"],
             "answer": 0, "explain": "Pas dan zit er geen water meer in de leiding."},
        ],
        "practical": "Heeft onder toezicht een volledige spoeling en het doorspoelen uitgevoerd.",
    },
    {
        "id": "verkoopmethodes",
        "title": "Verkoopmethodes",
        "minutes": 3,
        "summary": "Hoe een klant bij ons koopt.",
        "lessons": [
            {"title": "Offerte via het portaal", "points": [
                "Een offerteaanvraag doorloopt deze stappen: Open, In behandeling, Adviesgesprek gepland, Prijsvoorstel verstuurd, Afgesloten.",
                "Zet de status steeds goed, zodat een collega ziet waar de klant staat.",
                "Een prijsvoorstel verstuur je vanuit de offerte; de klant krijgt het per e-mail.",
            ]},
            {"title": "Andere manieren van verkopen", "points": [
                "NOG IN TE VULLEN: welke vormen jullie aanbieden (koop, huur, lease, evenementen) en wanneer je welke voorstelt.",
                "NOG IN TE VULLEN: betaal- en levervoorwaarden en wie korting mag geven.",
            ]},
        ],
        "questions": [],
        "practical": "",
    },
    {
        "id": "sales",
        "title": "Salesinstructies",
        "minutes": 3,
        "summary": "Zo voer je een verkoopgesprek namens MIXMATE.",
        "lessons": [
            {"title": "Het gesprek", "points": [
                "NOG IN TE VULLEN: openingsvragen (soort zaak of evenement, drukte, personeel, gewenste cocktails).",
                "NOG IN TE VULLEN: de drie sterkste argumenten voor MIXMATE.",
                "NOG IN TE VULLEN: veelgehoorde bezwaren en het antwoord daarop.",
            ]},
            {"title": "Na het gesprek", "points": [
                "Leg afspraken vast bij de offerte in het portaal.",
                "NOG IN TE VULLEN: binnen hoeveel dagen je opvolgt en wie dat doet.",
                "Beloof niets over prijs, levertijd of functies wat je niet zeker weet.",
            ]},
        ],
        "questions": [],
        "practical": "",
    },
    {
        "id": "pilot",
        "title": "Pilotprogramma",
        "minutes": 4,
        "summary": "Wat er gebeurt met een pilotaanvraag.",
        "pass_ratio": 0.75,
        "lessons": [
            {"title": "Van aanvraag tot besluit", "points": [
                "Een aanvraag komt binnen via mixmate.nl; info@mixmate.nl krijgt daarvan een e-mail.",
                "De beheerder vindt de aanvragen in het portaal bij het onderdeel Pilot.",
                "Een aanvraag heeft een status: nieuw, in behandeling, goedgekeurd of afgewezen.",
                "NOG IN TE VULLEN: welke klanten in aanmerking komen en hoe lang een pilot duurt.",
            ]},
        ],
        "questions": [
            {"q": "Een horecazaak heeft een pilot aangevraagd en je gaat ermee aan de slag. Welke status zet je?",
             "options": ["Nieuw", "In behandeling", "Goedgekeurd"],
             "answer": 1, "explain": "Zo ziet iedereen dat de aanvraag is opgepakt; goedkeuren komt pas na het besluit."},
            {"q": "Waar komt de melding van een nieuwe pilotaanvraag binnen?",
             "options": ["Bij info@mixmate.nl", "Alleen op de machine", "Bij de klant zelf, verder nergens"],
             "answer": 0, "explain": "Het portaal mailt info@mixmate.nl met de gegevens van de aanvrager."},
        ],
        "practical": "",
    },
    {
        "id": "bijverkoop",
        "title": "Bijverkoop",
        "minutes": 4,
        "summary": "Wat je naast de machine kunt aanbieden.",
        "pass_ratio": 0.75,
        "lessons": [
            {"title": "Ons aanbod naast de machine", "points": [
                "Glazen en servies, verbruiksartikelen, ingrediënten en siropen, en onderhoudssets: de klant bestelt ze in het portaal.",
                "MIXCARE is verlengde garantie van 3, 4 of 5 jaar. De prijs hangt af van model, aantal pompen en looptijd.",
                "De klant vraagt MIXCARE aan bij Garantie & MIXCARE in het portaal; wij bevestigen de aanvraag.",
                "NOG IN TE VULLEN: op welk moment in het gesprek je wat aanbiedt.",
            ]},
        ],
        "questions": [
            {"q": "Een klant wil langer zeker zijn dat reparaties gedekt zijn. Wat bied je aan?",
             "options": ["Een onderhoudsset", "MIXCARE", "Extra glazen"],
             "answer": 1, "explain": "MIXCARE is de verlengde garantie."},
            {"q": "Waar bestelt een klant nieuwe siropen?",
             "options": ["In het portaal, bij Ingrediënten & siropen", "Op het scherm van de machine", "Dat kan niet bij MIXMATE"],
             "answer": 0, "explain": "De winkel in het portaal heeft daar een eigen onderdeel voor."},
        ],
        "practical": "",
    },
    {
        "id": "cijfers",
        "title": "Verkoopcijfers",
        "minutes": 2,
        "summary": "Waar we op sturen.",
        "lessons": [
            {"title": "Cijfers en doelen", "points": [
                "NOG IN TE VULLEN: welke cijfers medewerkers mogen zien (aantallen machines, omzet, bijverkoop).",
                "NOG IN TE VULLEN: de doelen voor dit jaar en hoe vaak we ze bespreken.",
                "Verkoopcijfers zijn vertrouwelijk: deel ze niet buiten MIXMATE.",
            ]},
        ],
        "questions": [],
        "practical": "",
    },
]
